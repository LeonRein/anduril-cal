'use strict';

// anduril-cal recorder v5: guided passes with automatic camera setup and our own
// exposure control; mean brightness of a region per frame.

const APP_VERSION = 7;
const $ = (id) => document.getElementById(id);
const video = $('video');
const overlay = $('overlay');
const graph = $('graph');

// camera properties we care about, in display order
const PROPS = [
  'exposureMode', 'exposureTime', 'exposureCompensation', 'iso',
  'focusMode', 'focusDistance', 'whiteBalanceMode', 'colorTemperature', 'frameRate',
];
const LABELS = {
  exposureMode: 'Exposure mode',
  exposureTime: 'Exposure time',
  exposureCompensation: 'Exposure comp.',
  iso: 'ISO',
  focusMode: 'Focus mode',
  focusDistance: 'Focus distance',
  whiteBalanceMode: 'White balance',
  colorTemperature: 'Color temp. (K)',
  frameRate: 'Frame rate',
};
// readable value next to a slider
function formatValue(p, v) {
  if (p === 'exposureTime') return (v / 10).toFixed(v < 100 ? 2 : 1) + ' ms';  // unit: 100 µs
  if (p === 'focusDistance') return v ? (1 / v).toFixed(2) + ' m' : '∞';  // diopters
  if (p === 'iso') return String(Math.round(v));
  return String(v);
}
// manual value properties and the mode they need
const NEEDS_MODE = {
  exposureTime: ['exposureMode', 'manual'],
  iso: ['exposureMode', 'manual'],
  focusDistance: ['focusMode', 'manual'],
  colorTemperature: ['whiteBalanceMode', 'manual'],
};

const ISO_SANE_MAX = 3200;

// ---------- sequences ----------

// fallback if sequences/<name>.json can't be fetched (copied from sequences/*.json;
// the fetched file wins, so a stale number here only matters offline)
const BUILTIN_SEQUENCES = {
  aux: { total_ticks: 13350, tick_hz_nominal: 64, preview_ticks: 640 },
  main: { total_ticks: 15694, tick_hz_nominal: 64, preview_ticks: 640 },
};
const SEQ_INFO = {
  aux: { title: 'Aux', long: 'Aux LEDs', button: '1C', channel: 'g', pwm: true },
  main: { title: 'Main', long: 'Main LED', button: '2C', channel: 'max', pwm: false },
};
// both passes play the same sequence; only the camera exposure differs
const KINDS = ['1x', '8x'];
const PASS_TITLE = { '1x': '1× exposure', '8x': '8× exposure' };
const FACTOR_8X = 8;
const STOP_DRIFT = 1.07;     // MCU clock may be up to 5 % slow
const STOP_EXTRA_MS = 5000;

async function loadSequence(name) {
  const fb = BUILTIN_SEQUENCES[name];
  try {
    const res = await fetch(`sequences/${name}.json`, { cache: 'no-cache' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const d = await res.json();
    if (!(d.total_ticks > 0)) throw new Error('no total_ticks');
    let preview = 0;
    for (const s of d.steps || []) {
      if (s.block !== 'preview') break;
      preview += s.ticks;
    }
    return {
      name, source: 'fetched', total_ticks: d.total_ticks,
      tick_hz_nominal: d.tick_hz_nominal || 64, preview_ticks: preview || fb.preview_ticks,
    };
  } catch (e) {
    console.warn('sequence fetch failed, using built-in numbers', e);
    return { name, source: 'builtin', ...fb };
  }
}

// ---------- state ----------

const WORK = 128;  // region is scaled to WORK x WORK pixels before averaging
const work = document.createElement('canvas');
work.width = work.height = WORK;
const workCtx = work.getContext('2d', { willReadFrequently: true });

let stream = null;
let track = null;
let caps = {};
let wakeLock = null;
let recording = null;    // { samples, events, ... } while recording (pass or manual)
let pass = null;         // running pass
let job = null;          // running button: a pair of passes or a single pass
const live = [];         // recent samples for graph and readout
const LIVE_SECONDS = 20;
const results = [];      // finished recordings
const pass1Exposure = {};  // seq -> converged 1× exposure in this session
const lockedFocusWb = {};  // seq -> focus / white balance lock of its last pass
const doneKeys = new Set();
let frameWaiters = [];
let lastFrameWall = 0;

function setStatus(text, kind = '') {
  $('status').textContent = text;
  $('status').className = kind;
}
function setDetail(text) { $('statusDetail').textContent = text || ''; }

function fail(err) {
  console.error(err);
  setStatus('Error: ' + (err && err.message ? err.message : err), 'error');
}

class PassError extends Error {}
class Cancelled extends Error {}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- camera ----------

async function listCameras() {
  const devices = await navigator.mediaDevices.enumerateDevices();
  const sel = $('camSelect');
  const current = sel.value;
  sel.innerHTML = '';
  const auto = document.createElement('option');
  auto.value = '';
  auto.textContent = 'rear camera (default)';
  sel.appendChild(auto);
  for (const d of devices.filter((d) => d.kind === 'videoinput')) {
    const o = document.createElement('option');
    o.value = d.deviceId;
    o.textContent = d.label || ('camera ' + sel.length);
    sel.appendChild(o);
  }
  sel.value = current;
}

function cameraErrorText(e) {
  switch (e && e.name) {
    case 'NotAllowedError':
    case 'SecurityError':
      return 'Camera permission denied. Allow camera access for this site (tap the icon left of the address → Permissions → Camera) and try again.';
    case 'NotFoundError':
      return 'No camera found.';
    case 'NotReadableError':
    case 'AbortError':
      return 'The camera is busy or failed to start. Close other apps that use the camera and try again.';
    case 'OverconstrainedError':
      return 'The selected camera does not support the requested mode. Pick "rear camera (default)" under Advanced.';
    default:
      return 'Could not start the camera: ' + (e && e.message ? e.message : e);
  }
}

async function startCamera() {
  stopCamera();
  const deviceId = $('camSelect').value;
  const video_c = {
    width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 },
  };
  if (deviceId) video_c.deviceId = { exact: deviceId };
  else video_c.facingMode = { ideal: 'environment' };

  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: video_c, audio: false });
  } catch (e) {
    stream = null;
    throw new PassError(cameraErrorText(e));
  }
  track = stream.getVideoTracks()[0];
  track.addEventListener('ended', onTrackEnded);
  video.srcObject = stream;
  await video.play();
  await listCameras();

  caps = track.getCapabilities ? track.getCapabilities() : {};
  buildSettingRows();
  showCaps();
  for (const id of ['camSettings', 'roiSettings', 'recSettings']) $(id).disabled = false;
  $('btnStart').textContent = 'Restart camera';
  if (!job) setStatus('Camera on. Point it at the white card, then tap Aux LEDs or Main LED.');
  requestWakeLock();
  startFrameLoop();
}

function stopCamera() {
  if (stream) for (const t of stream.getTracks()) { t.removeEventListener('ended', onTrackEnded); t.stop(); }
  stream = null;
  track = null;
}

function onTrackEnded() {
  if (pass) pass.error = new PassError('The camera stopped unexpectedly (another app took it, or the page was in the background).');
  else setStatus('The camera stopped. Tap a button to start it again.', 'warn');
  stream = null;
  track = null;
}

async function requestWakeLock() {
  try {
    if ('wakeLock' in navigator && !wakeLock) {
      wakeLock = await navigator.wakeLock.request('screen');
      wakeLock.addEventListener('release', () => { wakeLock = null; });
    }
  } catch (e) { /* not critical */ }
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') {
    if (stream) requestWakeLock();
    if (pass && pass.wasHidden) setDetail('This page was in the background: the recording may have a gap. Keep it in front.');
  } else if (pass) {
    pass.wasHidden = true;
    pass.notes.push(`page hidden at ${performance.now().toFixed(0)} ms`);
  }
});

function framePeriodUnits() {
  // one frame period in exposureTime units (100 µs)
  const fps = (track && track.getSettings().frameRate) || 30;
  return Math.floor(10000 / Math.max(fps, 1));
}

// ---------- settings UI ----------

// slider mapping: exposureTime and ISO are logarithmic over useful ranges
function sliderSpec(p) {
  const cap = caps[p];
  const id = (v) => v;
  if (p === 'exposureTime') {
    const lo = Math.max(cap.min, 1);                                          // 0.1 ms
    const hi = Math.max(Math.min(cap.max, framePeriodUnits()), lo * 1.01);   // one frame (~33 ms)
    return { log: true, lo, hi, toDisp: (v) => v / 10, fromDisp: (d) => d * 10, dispStep: 0.01, step: cap.step || 0 };
  }
  if (p === 'iso') {
    const lo = Math.max(cap.min, 1);
    const hi = Math.max(Math.min(cap.max, ISO_SANE_MAX), lo * 1.01);
    return { log: true, lo, hi, toDisp: id, fromDisp: id, dispStep: cap.step || 1, step: cap.step || 1 };
  }
  return { log: false, lo: cap.min, hi: cap.max, toDisp: id, fromDisp: id, dispStep: cap.step || 'any', step: cap.step || 0 };
}
const LOG_STEPS = 1000;
function posOf(spec, v) {
  if (!spec.log) return v;
  const x = Math.log(Math.max(v, spec.lo) / spec.lo) / Math.log(spec.hi / spec.lo);
  return Math.round(Math.min(1, Math.max(0, x)) * LOG_STEPS);
}
function valOf(spec, pos) {
  let v = spec.log ? spec.lo * Math.pow(spec.hi / spec.lo, pos / LOG_STEPS) : pos;
  if (spec.step > 0) v = Math.round(v / spec.step) * spec.step;
  return Math.round(v * 100) / 100;
}
const sliders = {};

function buildSettingRows() {
  const box = $('settingRows');
  box.innerHTML = '';
  for (const k of Object.keys(sliders)) delete sliders[k];
  const settings = track.getSettings();
  for (const p of PROPS) {
    const cap = caps[p];
    if (cap === undefined) continue;
    const row = document.createElement('div');
    row.className = 'setting';
    const name = document.createElement('label');
    name.textContent = LABELS[p] || p;
    name.title = p;
    row.appendChild(name);
    if (Array.isArray(cap)) {
      const sel = document.createElement('select');
      sel.id = 'set_' + p;
      for (const v of cap) {
        const o = document.createElement('option');
        o.value = o.textContent = v;
        sel.appendChild(o);
      }
      if (settings[p] !== undefined) sel.value = settings[p];
      // changes apply right away
      sel.addEventListener('change', () => applyOne(p, sel.value));
      row.appendChild(sel);
      row.appendChild(document.createElement('span'));
      row.appendChild(document.createElement('span'));
    } else if (typeof cap === 'object' && 'min' in cap) {
      const spec = sliderSpec(p);
      const range = document.createElement('input');
      range.type = 'range';
      const num = document.createElement('input');
      num.type = 'number';
      num.id = 'set_' + p;
      const out = document.createElement('span');
      out.className = 'out';
      if (spec.log) {
        range.min = 0; range.max = LOG_STEPS; range.step = 1;
      } else {
        range.min = spec.lo; range.max = spec.hi; range.step = spec.dispStep;
      }
      num.min = spec.toDisp(spec.lo);
      num.max = spec.toDisp(spec.hi);
      num.step = spec.dispStep;
      sliders[p] = { spec, range, num, out };
      setRowValue(p, settings[p] !== undefined ? settings[p] : spec.lo);
      // changes apply right away (debounced while dragging)
      range.addEventListener('input', () => {
        const v = valOf(spec, Number(range.value));
        num.value = Math.round(spec.toDisp(v) * 100) / 100;
        out.textContent = formatValue(p, v);
        applyOneSoon(p, v);
      });
      num.addEventListener('change', () => {
        const v = spec.fromDisp(Number(num.value));
        range.value = posOf(spec, v);
        out.textContent = formatValue(p, v);
        applyOneSoon(p, v);
      });
      row.appendChild(range);
      row.appendChild(num);
      row.appendChild(out);
    } else {
      continue;
    }
    box.appendChild(row);
  }
  if (!box.children.length) {
    box.textContent = 'This camera reports no adjustable exposure settings.';
  }
}

function setRowValue(p, v) {
  const s = sliders[p];
  if (s) {
    s.range.value = posOf(s.spec, v);
    s.num.value = Math.round(s.spec.toDisp(v) * 100) / 100;
    s.out.textContent = formatValue(p, v);
  } else if ($('set_' + p)) {
    $('set_' + p).value = v;
  }
}

function readSettingRows() {
  const c = {};
  for (const p of PROPS) {
    const el = $('set_' + p);
    if (!el) continue;
    if (Array.isArray(caps[p])) c[p] = el.value;
    else c[p] = sliders[p] ? sliders[p].spec.fromDisp(Number(el.value)) : Number(el.value);
  }
  return c;
}

// returns a list of what was not applied
async function applySettings(c) {
  if (!track) throw new PassError('Camera is off.');
  for (const [p, [mode, val]] of Object.entries(NEEDS_MODE)) {
    if (!(p in c)) continue;
    if (c[mode] === undefined) {
      // a manual value without a mode: switch that mode to manual
      if (Array.isArray(caps[mode]) && caps[mode].includes(val)) c[mode] = val;
    } else if (c[mode] !== val) {
      // the mode is automatic: drop the manual value (it would be rejected)
      delete c[p];
    }
  }
  // Chrome drops a whole "advanced" constraint set silently if any value in
  // it can't be met, so apply each group separately and report the result
  const GROUPS = [
    ['exposureMode', 'exposureTime', 'iso', 'exposureCompensation'],
    ['focusMode', 'focusDistance'],
    ['whiteBalanceMode', 'colorTemperature'],
    ['frameRate'],
  ];
  const report = [];
  for (const g of GROUPS) {
    const set = {};
    for (const p of g) if (p in c) set[p] = c[p];
    if (!Object.keys(set).length) continue;
    try {
      await track.applyConstraints({ advanced: [set] });
    } catch (e) {
      report.push(`${g[0]}: ${e.name || e}`);
      continue;
    }
    const now = track.getSettings();
    for (const [p, v] of Object.entries(set)) {
      const got = now[p];
      const same = typeof v === 'number' ? Math.abs(got - v) <= Math.max(1, Math.abs(v) * 0.02) : got === v;
      if (!same) report.push(`${LABELS[p] || p}: asked ${formatValue(p, v)}, camera has ${got === undefined ? '–' : formatValue(p, got)}`);
    }
  }
  $('applyInfo').textContent = report.length ? 'Not applied: ' + report.join('; ') : 'Applied.';
  $('applyInfo').style.color = report.length ? 'var(--warn)' : '';
  const s = track.getSettings();
  for (const p of PROPS) if (s[p] !== undefined) setRowValue(p, s[p]);
  showCaps();
  if (recording) recording.events.push({ t: performance.now(), settings: pickSettings(s) });
  return report;
}

// apply a single property (its mode is switched to manual if needed)
function applyOne(p, v) {
  applySettings({ [p]: v }).catch(fail);
}
const pending = {};
function applyOneSoon(p, v) {
  clearTimeout(pending[p]);
  pending[p] = setTimeout(() => applyOne(p, v), 150);
}

function pickSettings(s) {
  const out = {};
  for (const p of PROPS.concat(['width', 'height', 'deviceId'])) if (s[p] !== undefined) out[p] = s[p];
  return out;
}

async function onPreset() {
  const ms = Number($('preset').value);
  if (!ms || !caps.exposureTime) return;
  // exposureTime is in units of 100 microseconds
  let v = ms * 10;
  v = Math.min(caps.exposureTime.max, Math.max(caps.exposureTime.min, v));
  setRowValue('exposureTime', v);
  const mode = $('set_exposureMode');
  if (mode && caps.exposureMode.includes('manual')) mode.value = 'manual';
  await applySettings(readSettingRows());
}

async function lockCurrent() {
  // take whatever the automatic modes settled on, and fix it
  const s = track.getSettings();
  const c = {};
  for (const p of ['exposureTime', 'iso', 'focusDistance', 'colorTemperature']) {
    if (caps[p] && s[p] !== undefined) c[p] = s[p];
  }
  await applySettings(c);
}

function showCaps() {
  const info = {
    userAgent: navigator.userAgent,
    requestVideoFrameCallback: 'requestVideoFrameCallback' in HTMLVideoElement.prototype,
    capabilities: caps,
    settings: track ? pickSettings(track.getSettings()) : {},
  };
  $('caps').textContent = JSON.stringify(info, null, 2);
}

// ---------- frame processing ----------

function roiRect() {
  const w = video.videoWidth, h = video.videoHeight;
  const size = Math.round(Math.min(w, h) * Number($('roiSize').value) / 100);
  return { x: Math.round((w - size) / 2), y: Math.round((h - size) / 2), w: size, h: size };
}

function measure() {
  const r = roiRect();
  workCtx.drawImage(video, r.x, r.y, r.w, r.h, 0, 0, WORK, WORK);
  const d = workCtx.getImageData(0, 0, WORK, WORK).data;
  let sr = 0, sg = 0, sb = 0, sat = 0;
  for (let i = 0; i < d.length; i += 4) {
    const R = d[i], G = d[i + 1], B = d[i + 2];
    sr += R; sg += G; sb += B;
    if (R >= 250 || G >= 250 || B >= 250) sat++;
  }
  const n = d.length / 4;
  return { r: sr / n, g: sg / n, b: sb / n, sat: sat / n, roi: r };
}

function onFrame(now, meta) {
  if (!stream) return;
  if (video.videoWidth) {
    const m = measure();
    // prefer the camera's capture time; fall back to presentation time
    const t = (meta && meta.captureTime) || (meta && meta.expectedDisplayTime) || now;
    const s = { t, frame: meta ? meta.presentedFrames : null, r: m.r, g: m.g, b: m.b, sat: m.sat };
    lastFrameWall = performance.now();
    live.push(s);
    while (live.length && t - live[0].t > LIVE_SECONDS * 1000) live.shift();
    if (recording) recording.samples.push(s);
    if (frameWaiters.length) {
      const still = [];
      for (const w of frameWaiters) {
        w.got.push(s);
        if (w.got.length >= w.n) { clearTimeout(w.timer); w.resolve(w.got); } else still.push(w);
      }
      frameWaiters = still;
    }
    drawOverlay(m.roi);
    drawGraph();
    updateReadout();
  }
  scheduleFrame();
}

function scheduleFrame() {
  if (!stream) return;
  if ('requestVideoFrameCallback' in video) video.requestVideoFrameCallback(onFrame);
  else requestAnimationFrame((now) => onFrame(now, null));
}

function startFrameLoop() { scheduleFrame(); }

// resolves with the next n samples (or fewer after a timeout)
function waitFrames(n, timeoutMs) {
  return new Promise((resolve) => {
    const w = { n, got: [], resolve };
    w.timer = setTimeout(() => {
      frameWaiters = frameWaiters.filter((x) => x !== w);
      resolve(w.got);
    }, timeoutMs || 2000 + n * 100);
    frameWaiters.push(w);
  });
}

// ---------- display ----------

function drawOverlay(r) {
  const cw = overlay.clientWidth, ch = overlay.clientHeight;
  if (overlay.width !== cw) overlay.width = cw;
  if (overlay.height !== ch) overlay.height = ch;
  const ctx = overlay.getContext('2d');
  ctx.clearRect(0, 0, cw, ch);
  const sx = cw / video.videoWidth, sy = ch / video.videoHeight;
  ctx.strokeStyle = recording ? '#ff6b5a' : '#4fa3ff';
  ctx.lineWidth = 2;
  ctx.strokeRect(r.x * sx, r.y * sy, r.w * sx, r.h * sy);
}

function drawGraph() {
  const w = graph.clientWidth, h = graph.height;
  if (graph.width !== w) graph.width = w;
  const ctx = graph.getContext('2d');
  ctx.clearRect(0, 0, w, h);
  if (live.length < 2) return;
  let lo = Infinity, hi = -Infinity;
  if (pass) {
    // fixed scale during a pass, with the exposure target
    lo = 0; hi = 255;
  } else {
    for (const s of live) for (const v of [s.r, s.g, s.b]) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    const pad = Math.max(1, (hi - lo) * 0.1);
    lo -= pad; hi += pad;
  }
  const t0 = live[live.length - 1].t - LIVE_SECONDS * 1000;
  const X = (t) => (t - t0) / (LIVE_SECONDS * 1000) * w;
  const Y = (v) => h - (v - lo) / (hi - lo) * h;
  if (pass) {
    ctx.strokeStyle = '#555';
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(0, Y(AE_TARGET));
    ctx.lineTo(w, Y(AE_TARGET));
    ctx.stroke();
    ctx.setLineDash([]);
    if (pass.previewStartT !== undefined && pass.previewStartT > t0) {
      ctx.strokeStyle = '#e0c040';
      ctx.beginPath();
      ctx.moveTo(X(pass.previewStartT), 0);
      ctx.lineTo(X(pass.previewStartT), h);
      ctx.stroke();
    }
  }
  for (const [key, color] of [['r', '#ff6b5a'], ['g', '#5ad17a'], ['b', '#4fa3ff']]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = key === 'g' ? 2 : 1;
    ctx.beginPath();
    live.forEach((s, i) => (i ? ctx.lineTo(X(s.t), Y(s[key])) : ctx.moveTo(X(s.t), Y(s[key]))));
    ctx.stroke();
  }
  ctx.fillStyle = '#9a9a9a';
  ctx.font = '11px system-ui';
  ctx.fillText(hi.toFixed(1), 4, 12);
  ctx.fillText(lo.toFixed(1), 4, h - 4);
}

function updateReadout() {
  const s = live[live.length - 1];
  $('vR').textContent = s.r.toFixed(1);
  $('vG').textContent = s.g.toFixed(1);
  $('vB').textContent = s.b.toFixed(1);
  $('vSat').textContent = (s.sat * 100).toFixed(1) + ' %';
  $('vSat').style.color = s.sat > 0.001 ? 'var(--warn)' : '';
  const recent = live.slice(-30);
  if (recent.length > 2) {
    const dt = (recent[recent.length - 1].t - recent[0].t) / (recent.length - 1);
    $('vFps').textContent = dt > 0 ? (1000 / dt).toFixed(1) : '–';
    const mean = recent.reduce((a, s) => a + s.g, 0) / recent.length;
    const sd = Math.sqrt(recent.reduce((a, s) => a + (s.g - mean) ** 2, 0) / recent.length);
    $('vNoise').textContent = mean > 0 ? (sd / mean * 100).toFixed(2) + ' %' : '–';
  }
  if (recording && !pass) {
    const secs = ((s.t - recording.samples[0].t) / 1000) || 0;
    $('recInfo').textContent = `${recording.samples.length} frames, ${secs.toFixed(0)} s`;
  }
  if (pass) updateExposureLine(s);
}

// current exposure time / ISO / level, shown under the status during a pass
function updateExposureLine(s) {
  const st = track ? track.getSettings() : {};
  const parts = [];
  if (st.exposureTime !== undefined) parts.push(`Exposure ${formatValue('exposureTime', st.exposureTime)}${st.exposureMode === 'manual' ? '' : ' (auto)'}`);
  if (st.iso !== undefined) parts.push(`ISO ${Math.round(st.iso)}`);
  const ch = pass.channel === 'max' ? 'max' : pass.channel.toUpperCase();
  parts.push(`${ch} ${chanValue(s, pass.channel).toFixed(0)}/255`);
  parts.push(`sat ${(s.sat * 100).toFixed(2)} %`);
  if (pass.exposureFactor && pass.exposureFactor !== 1) parts.push(`×${pass.exposureFactor.toFixed(2)}`);
  $('expLine').textContent = parts.join(' · ');
}

// ---------- exposure model ----------

const AE_TARGET = 200;           // sRGB mean of the measured channel
const AE_TOL = 10;
const SAT_LIMIT = 0.001;         // share of saturated pixels
const SETTLE_FRAMES = 4;         // frames skipped after a change
const MEASURE_FRAMES = 3;
const AE_TIME_MS = 6000;

function srgbToLinear(v) {
  const c = Math.min(Math.max(v / 255, 0), 1);
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

function chanValue(s, ch) {
  return ch === 'max' ? Math.max(s.r, s.g, s.b) : s[ch];
}

function isoControllable() {
  return !!(caps.iso && typeof caps.iso.min === 'number' && caps.iso.max > caps.iso.min);
}

function manualExposureSupported() {
  return Array.isArray(caps.exposureMode) && caps.exposureMode.includes('manual') &&
    !!caps.exposureTime && typeof caps.exposureTime.max === 'number';
}

// exposure limits; X = exposureTime × ISO is the linear exposure product.
// exposureTime never exceeds one frame period; beyond that, ISO.
function exposureLimits(pwm) {
  const ct = caps.exposureTime;
  const frame = framePeriodUnits();
  let tMin = Math.max(ct.min, 0.01), tMax = Math.min(ct.max, frame), tQ = ct.step > 0 ? ct.step : 0.1;
  if (pwm) {
    // 250 Hz PWM: whole periods of 4 ms only (exposureTime unit is 100 µs)
    tQ = 40;
    tMin = Math.max(40, Math.ceil(ct.min / 40) * 40);
    tMax = Math.max(tMin, Math.floor(tMax / 40) * 40);
  }
  const L = { tMin, tMax, tQ, isoCtl: isoControllable() };
  if (L.isoCtl) {
    L.isoMin = Math.max(caps.iso.min, 1);
    L.isoMax = Math.max(L.isoMin, Math.min(caps.iso.max, ISO_SANE_MAX));
    L.isoQ = caps.iso.step > 0 ? caps.iso.step : 1;
  }
  return L;
}

function quant(v, q, round) {
  if (round === 'down') return Math.floor(v / q + 1e-9) * q;
  if (round === 'up') return Math.ceil(v / q - 1e-9) * q;
  return Math.round(v / q) * q;
}
const round2 = (v) => Math.round(v * 100) / 100;

// achievable {exposureTime, iso, X} for a wanted X: lowest ISO and exposureTime up to
// one frame period first, then ISO up
function planExposure(X, pwm, round = 'nearest') {
  const L = exposureLimits(pwm);
  const qt = (t) => Math.min(Math.max(quant(t, L.tQ, round), quant(L.tMin, L.tQ, 'up')), L.tMax);
  if (!L.isoCtl) {
    const t = round2(qt(X));
    return { exposureTime: t, iso: undefined, X: t };
  }
  let iso = L.isoMin;
  let t = X / iso;
  if (t > L.tMax) {
    t = L.tMax;
    iso = Math.min(L.isoMax, Math.max(L.isoMin, quant(X / L.tMax, L.isoQ, round)));
  }
  t = round2(qt(t));
  return { exposureTime: t, iso, X: t * iso };
}

function currentExposure(req, trustReported = true) {
  // some browsers (e.g. Brave) don't report the real camera settings
  if (!trustReported) return { exposureTime: req.exposureTime, iso: isoControllable() ? req.iso : undefined,
    X: req.exposureTime * ((isoControllable() && req.iso) || 1) };
  const s = track.getSettings();
  const t = s.exposureTime !== undefined ? s.exposureTime : req.exposureTime;
  const iso = isoControllable() ? (s.iso !== undefined ? s.iso : req.iso) : undefined;
  return { exposureTime: t, iso, X: t * (iso || 1) };
}

async function applyExposure(p, pl) {
  const c = { exposureMode: 'manual', exposureTime: pl.exposureTime };
  if (pl.iso !== undefined) c.iso = pl.iso;
  const rep = await applySettings(c);
  const s = track.getSettings();
  if (s.exposureMode !== undefined && s.exposureMode !== 'manual') {
    // Some browsers (Brave reports "none") don't report the camera settings
    // truthfully. Don't give up: whether the exposure really follows is
    // checked by the image brightness during the auto exposure.
    if (!p.modeUnconfirmed) {
      p.modeUnconfirmed = true;
      p.notes.push(`camera reports exposureMode "${s.exposureMode}" after asking for manual; ` +
        'checking by image brightness instead (use Chrome if this fails)');
    }
  }
  p.exp = currentExposure(pl, !p.modeUnconfirmed);
  if (rep.length && !p.modeUnconfirmed) p.notes.push('exposure: ' + rep.join('; '));
  return p.exp;
}

// mean of the next frames after a change; measures again if the frames still move
async function measureStable(p, settle = SETTLE_FRAMES) {
  if (settle) await waitFrames(settle);
  let fr = [];
  for (let tries = 0; tries < 3; tries++) {
    check(p);
    fr = await waitFrames(MEASURE_FRAMES);
    if (!fr.length) throw new PassError('No camera frames. Keep this page in front and the screen on.');
    const vals = fr.map((s) => chanValue(s, p.channel));
    const spread = Math.max(...vals) - Math.min(...vals);
    if (spread <= Math.max(4, 0.03 * Math.max(...vals))) break;
  }
  const n = fr.length;
  const avg = (k) => fr.reduce((a, s) => a + s[k], 0) / n;
  const m = { t: fr[n - 1].t, r: avg('r'), g: avg('g'), b: avg('b'), sat: avg('sat') };
  if (p.seq === 'main') {
    // white light: measure the brightest channel
    const ch = ['r', 'g', 'b'].reduce((a, k) => (m[k] > m[a] ? k : a), 'g');
    m.channel = ch;
    m.mean = m[ch];
  } else {
    m.channel = 'g';
    m.mean = m.g;
  }
  return m;
}

function logAe(p, phase, exp, m) {
  p.aeLog.push({
    t: Math.round(m.t * 1000) / 1000,
    phase,
    exposureTime: exp.exposureTime,
    iso: exp.iso === undefined ? null : exp.iso,
    mean: Math.round(m.mean * 100) / 100,
    sat: Math.round(m.sat * 100000) / 100000,
    channel: m.channel,
  });
}

// own exposure loop during the preview: channel mean ≈ 200/255 with < 0.1 % saturated
async function autoExpose(p, deadlineWall) {
  const pwm = SEQ_INFO[p.seq].pwm;
  const LT = srgbToLinear(AE_TARGET);
  let Xsat = Infinity;
  let best = null;
  let prev = null;
  for (;;) {
    check(p);
    const m = await measureStable(p);
    const cur = p.exp;
    logAe(p, 'ae', cur, m);
    // does the image follow the exposure at all? (catches browsers that accept
    // manual exposure but ignore it)
    if (prev && m.sat <= SAT_LIMIT && prev.m.sat <= SAT_LIMIT && m.mean > 8 && m.mean < 240 &&
        prev.m.mean > 8 && prev.m.mean < 240) {
      const kx = cur.X / prev.exp.X;
      const km = srgbToLinear(m.mean) / srgbToLinear(prev.m.mean);
      if (Math.abs(Math.log(kx)) > Math.log(1.5) && Math.abs(Math.log(km)) < Math.log(1.1)) {
        throw new PassError('The camera does not follow the manual exposure (the image stays as bright ' +
          'when the exposure changes ×' + kx.toFixed(1) + '). Please open the page in Chrome.');
      }
    }
    prev = { exp: cur, m };
    if (p.seq === 'main' && m.sat <= SAT_LIMIT) p.channel = m.channel;  // clipped channels say nothing
    setDetail(`Adjusting exposure: ${formatValue('exposureTime', cur.exposureTime)}` +
      `${cur.iso !== undefined ? ', ISO ' + Math.round(cur.iso) : ''} → mean ${m.mean.toFixed(0)}, sat ${(m.sat * 100).toFixed(2)} %`);
    const satBad = m.sat > SAT_LIMIT;
    if (!satBad) {
      const score = Math.abs(m.mean - AE_TARGET) + (m.mean > AE_TARGET ? 5 : 0);
      if (!best || score < best.score) best = { exp: cur, m, score };
    } else {
      Xsat = Math.min(Xsat, cur.X);
    }

    // converged?
    if (!satBad && Math.abs(m.mean - AE_TARGET) <= AE_TOL) return { exp: cur, m, ok: true };
    if (!satBad && m.mean < AE_TARGET && Xsat / cur.X < 1.15) {
      return { exp: cur, m, ok: true, note: 'brightest unsaturated exposure (bright spots in the region)' };
    }

    // next exposure, scaled in linear light (camera output treated as sRGB)
    let want;
    if (satBad) {
      // clipped: the mean understates the light
      want = cur.X * ((m.mean >= 245 || m.sat > 0.2) ? 1 / 8 : Math.min(LT / srgbToLinear(m.mean), 1) * 0.7);
    } else {
      want = cur.X * Math.min(32, Math.max(1 / 16, LT / srgbToLinear(Math.max(m.mean, 0.5))));
    }
    if (want >= Xsat) want = Math.sqrt(cur.X * Xsat);
    let next = planExposure(want, pwm, want < cur.X ? 'down' : 'nearest');
    if (next.X >= Xsat * 0.999) next = planExposure(Xsat * 0.999, pwm, 'down');
    if (satBad && next.X >= cur.X * 0.999) next = planExposure(cur.X * 0.999, pwm, 'down');

    if (Math.abs(next.X - cur.X) <= cur.X * 0.005) {
      // no further step possible
      if (!satBad) {
        const L = exposureLimits(pwm);
        if (m.mean < AE_TARGET && cur.exposureTime >= L.tMax) {
          return { exp: cur, m, ok: true, note: m.mean < 60 ? 'too dim even at the longest exposure / highest ISO' : 'at the longest exposure / highest ISO' };
        }
        return { exp: cur, m, ok: true, note: pwm ? 'closest 4 ms step' : undefined };
      }
      return { exp: cur, m, ok: false };
    }
    if (performance.now() > deadlineWall) {
      if (best) {
        if (best.exp !== cur) await applyExposure(p, best.exp);
        return { exp: p.exp, m: best.m, ok: true, note: 'not fully converged in time; using the best exposure found' };
      }
      return { exp: cur, m, ok: false };
    }
    await applyExposure(p, next);
  }
}

// ---------- guided pass ----------

function check(p) {
  if (p.error) throw p.error;
  if (p.cancelled) throw new Cancelled();
}

function startJob(seq, kinds) {
  if (job || pass || recording) return;  // one at a time
  runJob(seq, kinds);
}

function autoModeSet() {
  const c = {};
  for (const [k, v] of [['exposureMode', 'continuous'], ['focusMode', 'continuous'], ['whiteBalanceMode', 'continuous']]) {
    if (Array.isArray(caps[k]) && caps[k].includes(v)) c[k] = v;
  }
  return c;
}

// "Pass 1 of 2 (1× exposure)" in a pair, "Single pass (8× exposure)" otherwise
function passLabel(kind, n, of) {
  return of > 1 ? `Pass ${n} of ${of} (${PASS_TITLE[kind]})` : `Single pass (${PASS_TITLE[kind]})`;
}

// one button: both passes of a sequence (or a single pass from Advanced)
async function runJob(seq, kinds) {
  const j = job = { seq, kinds, cancelled: false };
  const info = SEQ_INFO[seq];
  try {
    for (let i = 0; i < kinds.length; i++) {
      if (j.cancelled) break;
      const res = await runPass(seq, kinds[i], { n: i + 1, of: kinds.length, keepLocks: i > 0 });
      if (!res.ok) {
        if (i < kinds.length - 1 && res.reason !== 'cancelled') {
          const why = res.reason === 'stopped' ? `pass ${i + 1} was stopped early` :
            res.reason === 'exposure' ? `the exposure of pass ${i + 1} could not be set` : `pass ${i + 1} failed`;
          $('status').textContent += ` Pass ${i + 2} of ${kinds.length} was not started because ${why}.`;
        }
        break;
      }
    }
    if (!j.cancelled && kinds.length > 1 && kinds.every((k) => doneKeys.has(seq + '-' + k))) {
      const next = nextSeq();
      setStatus(`${info.long}: both passes saved. Share or download them below.` +
        (next ? ` Next: ${SEQ_INFO[next].long}.` : ' All done.'), 'ok');
    }
  } finally {
    if (job === j) job = null;
    $('passLine').textContent = '';
    updatePassUI();
    // back to automatic camera modes for aiming
    if (track) applySettings(autoModeSet()).catch(() => {});
  }
}

// returns { ok, reason }; ok only if it ran to the end with a converged exposure
async function runPass(seq, kind, opts) {
  const info = SEQ_INFO[seq];
  const p = pass = {
    seq, kind, n: opts.n, of: opts.of, phase: 'starting', cancelled: !!(job && job.cancelled),
    stopRequested: false, error: null, notes: [], aeLog: [], channel: info.channel,
  };
  const lbl = passLabel(kind, opts.n, opts.of);
  $('passLine').textContent = `${info.long} · ${lbl}`;
  updatePassUI();
  let result = { ok: false, reason: 'error' };
  try {
    requestWakeLock();
    setStatus(`${lbl}: starting the camera…`);
    setDetail('');
    p.seqInfo = await loadSequence(seq);
    if (!stream) await startCamera();
    check(p);
    if (!manualExposureSupported()) {
      throw new PassError('This camera/browser does not offer manual exposure (exposureMode "manual" with exposureTime), ' +
        'so the app cannot fix the exposure. See Advanced → Capabilities.');
    }

    // recording starts right away; all samples from arming on are kept
    p.rec = recording = {
      label: `${seq}-${kind}`,
      startedAt: new Date().toISOString(),
      settingsStart: pickSettings(track.getSettings()),
      samples: [],
      events: [],
    };

    p.phase = 'settling';
    updatePassUI();
    if (opts.keepLocks && lockedFocusWb[seq]) {
      // second pass of a pair: focus and white balance stay as locked for pass 1
      setStatus(`${lbl}: getting ready. Keep the light OFF…`);
      p.lockNotes = lockedFocusWb[seq];
      p.notes.push('focus and white balance kept from pass 1');
    } else {
      // 1. let the automatic modes settle while the light is dark
      setStatus(`${lbl}: setting up. Keep the light OFF and the phone still…`);
      await applySettings(autoModeSet());
      await settleAuto(p);
      // 2. lock focus and white balance at what the camera chose
      p.lockNotes = lockedFocusWb[seq] = await lockFocusWb(p);
      check(p);
    }

    // 3. fixed exposure while waiting: the 1× exposure, or what auto exposure chose
    const s = track.getSettings();
    const prev = pass1Exposure[seq];
    let X0;
    if (kind === '8x' && prev) {
      X0 = prev.X;
      p.notes.push('started from the 1× pass exposure');
    } else if (isoControllable()) {
      const iso = s.iso || Math.min(caps.iso.max, Math.max(caps.iso.min, 400));
      X0 = (s.exposureTime || framePeriodUnits()) * iso;
    } else {
      X0 = s.exposureTime || framePeriodUnits();
    }
    await applyExposure(p, planExposure(X0, info.pwm));
    let base = await measureBaseline(p);
    // too bright while dark (lit room, or the light is already on): shorten
    for (let i = 0; i < 4 && base.mean > 120; i++) {
      const next = planExposure(p.exp.X / 4, info.pwm, 'down');
      if (next.X >= p.exp.X * 0.999) break;
      await applyExposure(p, next);
      base = await measureBaseline(p);
    }
    if (base.mean > 230 || base.sat > 0.05) {
      throw new PassError('The card is already very bright before the light is on. Make sure the light is off ' +
        '(wait until a running sequence has finished), dim the room, and try again.');
    }
    if (base.mean > 150) {
      p.notes.push(`bright before the light was on (mean ${base.mean.toFixed(0)})`);
      setDetail('The card is already bright. Make sure the light is off and dim the room if you can.');
    }

    // 4. wait for the preview: well above the dark baseline for ≥ 0.5 s
    p.phase = 'waiting';
    updatePassUI();
    const thr = base.mean + Math.max(20, 6 * base.sd, 0.2 * (255 - base.mean));
    p.baseline = { mean: base.mean, sd: base.sd, sat: base.sat, threshold: thr };
    setStatus(opts.n > 1
      ? `${lbl}: press ${info.button} on the light again.`
      : `${lbl}: point the camera at the white card, then press ${info.button} on the light.`, 'ready');
    const waitStart = performance.now();
    let warned = false;
    let aboveSince = null;
    for (;;) {
      const fr = await waitFrames(1, 2000);
      check(p);
      if (!warned && performance.now() - waitStart > 60000) {
        warned = true;
        setStatus(`${lbl}: no light seen for 60 s. Press ${info.button} on the light ` +
          'and make sure the lit card is inside the box.', 'warn');
      }
      if (!fr.length) continue;
      const smp = fr[0];
      if (chanValue(smp, p.channel) > thr || smp.sat > base.sat + 0.01) {
        if (aboveSince === null) aboveSince = smp.t;
        if (smp.t - aboveSince >= 500) break;
      } else {
        aboveSince = null;
      }
    }
    p.previewStartT = aboveSince;
    updatePassUI();
    const detectWall = performance.now();
    const seqMs = p.seqInfo.total_ticks / p.seqInfo.tick_hz_nominal * 1000;
    const previewMs = p.seqInfo.preview_ticks / p.seqInfo.tick_hz_nominal * 1000;
    // sample times share the performance.now() time base; guard against a different one
    let lagMs = detectWall - aboveSince;
    if (!(lagMs >= 0 && lagMs < 3000)) lagMs = 600;
    const previewWall = detectWall - lagMs;
    p.stopWall = previewWall + seqMs * STOP_DRIFT + STOP_EXTRA_MS;
    p.stopT = aboveSince + seqMs * STOP_DRIFT + STOP_EXTRA_MS;

    // 5. own auto exposure during the preview, then fixed
    p.phase = 'exposing';
    updatePassUI();
    setStatus(`${lbl}: light detected. Adjusting exposure — keep everything still.`, 'rec');
    const aeDeadline = Math.min(detectWall + AE_TIME_MS, previewWall + previewMs * 0.95 - 1500);
    const ae = await autoExpose(p, aeDeadline);
    p.aeResult = ae;
    if (ae.note) p.notes.push(ae.note);
    const L = exposureLimits(info.pwm);
    let warn = '';
    if (!ae.ok) {
      warn = 'Still saturated at the shortest exposure' + (L.isoCtl ? ' and lowest ISO' : '') +
        '. Move the light further from the card (or the phone further away), then run it again.';
      p.notes.push('saturation could not be fixed');
    } else if (ae.note && /too dim/.test(ae.note)) {
      warn = 'The light is very dim even at the longest exposure. Move it closer to the card and run it again.';
    }
    if (info.pwm && ae.exp.exposureTime <= L.tMin && (!L.isoCtl || ae.exp.iso <= L.isoMin) &&
        (ae.m.mean > AE_TARGET + AE_TOL || ae.m.sat > SAT_LIMIT)) {
      p.notes.push('needed less than 4 ms; using 4 ms at the lowest ISO');
    }
    p.convergedExp = ae.exp;
    if (kind === '1x' && ae.ok) pass1Exposure[seq] = ae.exp;

    // 6. 8× pass: 8 × the converged exposure (exposureTime first, then ISO)
    p.exposureFactor = 1;
    if (kind === '8x') {
      const exp = await applyExposure(p, planExposure(ae.exp.X * FACTOR_8X, info.pwm, 'nearest'));
      p.exposureFactor = exp.X / ae.exp.X;
      const m = await measureStable(p);
      logAe(p, '8x', exp, m);
      if (p.exposureFactor < FACTOR_8X * 0.95) {
        p.notes.push(`exposure factor only ×${p.exposureFactor.toFixed(2)} instead of ×8 (camera limits)`);
        if (!warn) warn = `Only ×${p.exposureFactor.toFixed(1)} exposure was possible instead of ×8 (camera limits).`;
      }
    } else {
      logAe(p, 'final', ae.exp, ae.m);
    }
    p.lockedSettings = pickSettings(track.getSettings());

    // 7. record with everything fixed until the sequence is over
    p.phase = 'recording';
    updatePassUI();
    setDetail(warn);
    while (!p.stopRequested && performance.now() < p.stopWall) {
      check(p);
      const left = Math.max(0, (p.stopWall - performance.now()) / 1000);
      const since = performance.now() - previewWall;
      const what = since < previewMs + 1000 ? 'preview' : 'measuring';
      setStatus(`${lbl}: recording (${what}). Keep the phone and light still. ${fmtTime(left)} left.`, 'rec');
      $('progress').value = Math.min(1, since / (p.stopWall - previewWall));
      if (performance.now() - lastFrameWall > 3000) setDetail('No camera frames! Keep this page in front and the screen on.');
      else setDetail(warn);
      await sleep(250);
    }
    const stopped = p.stopRequested;
    finishPass(p, stopped ? 'stopped by user' : 'complete', warn);
    if (!ae.ok) {
      setStatus(`${lbl} was saved, but the exposure could not be set: ${warn}`, 'error');
      result = { ok: false, reason: 'exposure' };
    } else {
      result = { ok: !stopped, reason: stopped ? 'stopped' : 'complete' };
    }
  } catch (e) {
    if (e instanceof Cancelled) {
      recording = null;
      setStatus('Cancelled. Tap a button to start again.');
      setDetail('');
      result = { ok: false, reason: 'cancelled' };
    } else {
      console.error(e);
      const msg = e instanceof PassError ? e.message : 'Unexpected error: ' + (e && e.message ? e.message : e);
      if (p.previewStartT !== undefined && p.rec && p.rec.samples.length) {
        finishPass(p, 'error: ' + msg, msg);
        setStatus(`${lbl}: ${msg} The partial recording was kept below.`, 'error');
      } else {
        recording = null;
        setStatus(msg, 'error');
        setDetail('');
      }
      result = { ok: false, reason: 'error' };
    }
  } finally {
    if (pass === p) pass = null;
    if (recording === p.rec) recording = null;
    $('progress').value = 0;
    $('expLine').textContent = '';
    updatePassUI();
  }
  return result;
}

function fmtTime(s) {
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// wait until auto exposure/focus/white balance have settled (2..5 s)
async function settleAuto(p) {
  const t0 = performance.now();
  let prev = null;
  for (;;) {
    const fr = await waitFrames(10, 3000);
    check(p);
    if (!fr.length) throw new PassError('No camera frames. Keep this page in front and the screen on.');
    const m = fr.reduce((a, s) => a + Math.max(s.r, s.g, s.b), 0) / fr.length;
    const el = performance.now() - t0;
    if (el > 5000) break;
    if (el > 2000 && prev !== null && Math.abs(m - prev) <= Math.max(1.5, prev * 0.03)) break;
    prev = m;
  }
}

async function lockFocusWb(p) {
  const s = track.getSettings();
  const c = {};
  const notes = [];
  const has = (k, v) => Array.isArray(caps[k]) && caps[k].includes(v);
  if (has('focusMode', 'manual') && caps.focusDistance && s.focusDistance !== undefined) {
    c.focusMode = 'manual';
    c.focusDistance = s.focusDistance;
  } else if (has('focusMode', 'single-shot')) {
    c.focusMode = 'single-shot';
    notes.push('focus: single-shot (no manual focus distance)');
  } else {
    notes.push('focus not locked (not supported)');
  }
  // White balance: a fixed 5000 K, not what auto white balance guessed in the
  // dark (which can mean large red/blue gains and more noise). Focus: a white,
  // featureless card can't be focused on anyway; the measurement averages a
  // uniform area, so only a focus that doesn't change matters.
  if (has('whiteBalanceMode', 'manual') && caps.colorTemperature) {
    c.whiteBalanceMode = 'manual';
    c.colorTemperature = Math.min(caps.colorTemperature.max, Math.max(caps.colorTemperature.min, 5000));
  } else {
    notes.push('white balance not locked (not supported)');
  }
  const rep = await applySettings(c);
  for (const r of rep) notes.push('lock: ' + r);
  p.notes.push(...notes);
  const after = track.getSettings();
  return {
    focusMode: after.focusMode, focusDistance: after.focusDistance,
    whiteBalanceMode: after.whiteBalanceMode, colorTemperature: after.colorTemperature,
    notes,
  };
}

async function measureBaseline(p) {
  await waitFrames(SETTLE_FRAMES + 2);
  const fr = await waitFrames(20, 4000);
  check(p);
  if (!fr.length) throw new PassError('No camera frames. Keep this page in front and the screen on.');
  const vals = fr.map((s) => chanValue(s, p.channel));
  const mean = vals.reduce((a, v) => a + v, 0) / vals.length;
  const sd = Math.sqrt(vals.reduce((a, v) => a + (v - mean) ** 2, 0) / vals.length);
  const sat = fr.reduce((a, s) => a + s.sat, 0) / fr.length;
  return { mean, sd, sat };
}

function finishPass(p, reason, warn) {
  const r = p.rec;
  r.settingsEnd = track ? pickSettings(track.getSettings()) : null;
  recording = null;
  r.meta = {
    sequence: p.seq,
    pass: p.kind,
    passOf: p.of > 1 ? `${p.n}/${p.of}` : null,
    channel: p.channel,
    exposureFactor: p.exposureFactor || 1,
    previewStartT: p.previewStartT === undefined ? null : Math.round(p.previewStartT * 1000) / 1000,
    expectedStopT: p.stopT === undefined ? null : Math.round(p.stopT),
    aeLog: p.aeLog,
    aeConverged: !!(p.aeResult && p.aeResult.ok),
    convergedExposure: p.convergedExp || null,
    lockedSettings: Object.assign({}, p.lockedSettings || {}, { focusWbLock: p.lockNotes || null }),
    baseline: p.baseline || null,
    sequenceInfo: p.seqInfo,
    stopReason: reason,
    notes: p.notes,
  };
  addResult(r, `${SEQ_INFO[p.seq].long} – ${PASS_TITLE[p.kind]}`, warn);
  if (reason === 'complete' || reason === 'stopped by user') {
    if (p.aeResult && p.aeResult.ok) doneKeys.add(p.seq + '-' + p.kind);
    setStatus(`${passLabel(p.kind, p.n, p.of)} saved. Share or download it below.`, 'ok');
    setDetail(warn || '');
  }
}

// first sequence that does not have both passes yet
function nextSeq() {
  for (const seq of ['aux', 'main']) {
    if (!KINDS.every((k) => doneKeys.has(seq + '-' + k))) return seq;
  }
  return null;
}

function onStop() {
  if (!job) return;
  if (pass && pass.previewStartT !== undefined) {
    pass.stopRequested = true;   // keep what was recorded; the pair ends after this pass
    job.stopAfter = true;
  } else {
    job.cancelled = true;        // nothing useful yet: discard, and no further pass
    if (pass) pass.cancelled = true;
    for (const w of frameWaiters) { clearTimeout(w.timer); w.resolve(w.got); }
    frameWaiters = [];
  }
}

function updatePassUI() {
  const busy = !!job || !!pass || !!recording;
  for (const b of document.querySelectorAll('.seqBtn')) {
    b.disabled = busy;
    b.classList.toggle('running', !!job && job.seq === b.dataset.seq);
    b.classList.toggle('done', KINDS.every((k) => doneKeys.has(b.dataset.seq + '-' + k)));
  }
  for (const b of document.querySelectorAll('.pass')) {
    b.disabled = busy;
    b.classList.toggle('running', !!pass && pass.seq === b.dataset.seq && pass.kind === b.dataset.kind);
    b.classList.toggle('done', doneKeys.has(b.dataset.seq + '-' + b.dataset.kind));
  }
  $('btnStop').hidden = !job;
  $('btnStop').textContent = pass && pass.previewStartT !== undefined ? 'Stop and save' : 'Cancel';
  $('passLine').hidden = !job;
  $('progress').hidden = !pass || pass.phase !== 'recording';
  // manual controls stay away from a running pass
  $('camRow').disabled = !!job;
  for (const id of ['camSettings', 'roiSettings']) $(id).disabled = !!job || !stream;
  $('recSettings').disabled = !!job || !stream;
}

// ---------- manual recording (Advanced) ----------

function toggleRecording() {
  if (job) return;
  if (!recording) {
    recording = {
      label: $('label').value.trim(),
      startedAt: new Date().toISOString(),
      settingsStart: pickSettings(track.getSettings()),
      samples: [],
      events: [],
    };
    $('btnRec').textContent = 'Stop recording';
    $('btnRec').classList.add('on');
    setStatus('Manual recording…', 'rec');
  } else {
    const r = recording;
    recording = null;
    r.settingsEnd = pickSettings(track.getSettings());
    $('btnRec').textContent = 'Start recording';
    $('btnRec').classList.remove('on');
    const secs = r.samples.length ? (r.samples[r.samples.length - 1].t - r.samples[0].t) / 1000 : 0;
    $('recInfo').textContent = `Recorded ${r.samples.length} frames, ${secs.toFixed(1)} s.`;
    if (r.samples.length) addResult(r, 'Manual: ' + (r.label || 'recording'));
    setStatus('Camera on.');
  }
  updatePassUI();
}

// ---------- export ----------

function buildExport(r) {
  // column arrays keep the file small
  const cols = { t: [], frame: [], r: [], g: [], b: [], sat: [] };
  for (const s of r.samples) {
    cols.t.push(Math.round(s.t * 1000) / 1000);
    cols.frame.push(s.frame);
    cols.r.push(Math.round(s.r * 1000) / 1000);
    cols.g.push(Math.round(s.g * 1000) / 1000);
    cols.b.push(Math.round(s.b * 1000) / 1000);
    cols.sat.push(Math.round(s.sat * 10000) / 10000);
  }
  const m = r.meta || {};
  const nul = (v) => (v === undefined ? null : v);
  return {
    format: 'anduril-cal-recording',
    version: 1,
    appVersion: APP_VERSION,
    label: r.label,
    startedAt: r.startedAt,
    userAgent: navigator.userAgent,
    sequence: nul(m.sequence),
    pass: nul(m.pass),
    passOf: nul(m.passOf),
    channel: nul(m.channel),
    exposureFactor: m.exposureFactor || 1,
    previewStartT: nul(m.previewStartT),
    expectedStopT: nul(m.expectedStopT),
    aeConverged: nul(m.aeConverged),
    convergedExposure: nul(m.convergedExposure),
    aeLog: m.aeLog || [],
    lockedSettings: nul(m.lockedSettings),
    baseline: nul(m.baseline),
    sequenceInfo: nul(m.sequenceInfo),
    stopReason: nul(m.stopReason),
    notes: m.notes || [],
    video: { width: video.videoWidth, height: video.videoHeight },
    roi: roiRect(),
    workSize: WORK,
    timeUnit: 'ms',
    capabilities: caps,
    settingsStart: r.settingsStart,
    settingsEnd: r.settingsEnd,
    settingChanges: r.events,
    samples: cols,
  };
}

function addResult(r, title, warn) {
  const data = JSON.stringify(buildExport(r));
  const stamp = r.startedAt.replace(/[:.]/g, '-');
  const name = `${r.label || 'recording'}_${stamp}.json`;
  const n = r.samples.length;
  const secs = n ? (r.samples[n - 1].t - r.samples[0].t) / 1000 : 0;
  const m = r.meta || {};
  const bits = [fmtTime(secs), `${n} frames`];
  if (m.convergedExposure) {
    const e = m.convergedExposure;
    bits.push(formatValue('exposureTime', e.exposureTime) + (e.iso !== undefined && e.iso !== null ? ` ISO ${Math.round(e.iso)}` : ''));
  }
  if (m.exposureFactor && m.exposureFactor !== 1) bits.push(`×${m.exposureFactor.toFixed(2)}`);
  if (m.stopReason && m.stopReason !== 'complete') bits.push(m.stopReason);
  results.push({ name, title, data, summary: bits.join(' · '), warn: warn || '', saved: false });
  renderResults();
}

function renderResults() {
  const ul = $('recList');
  ul.innerHTML = '';
  for (const item of results) {
    const li = document.createElement('li');
    const head = document.createElement('div');
    head.className = 'recTitle';
    head.textContent = item.title + (item.saved ? ' (saved)' : '');
    const sub = document.createElement('div');
    sub.className = 'hint';
    sub.textContent = item.summary;
    li.appendChild(head);
    li.appendChild(sub);
    if (item.warn) {
      const w = document.createElement('div');
      w.className = 'hint warnText';
      w.textContent = item.warn;
      li.appendChild(w);
    }
    const row = document.createElement('div');
    row.className = 'row';
    const bs = document.createElement('button');
    bs.textContent = 'Share';
    bs.addEventListener('click', () => shareItems([item]).catch(fail));
    const bd = document.createElement('button');
    bd.textContent = 'Download';
    bd.addEventListener('click', () => downloadItem(item));
    row.appendChild(bs);
    row.appendChild(bd);
    li.appendChild(row);
    ul.appendChild(li);
  }
  $('btnShareAll').disabled = results.length === 0;
  $('noRecs').hidden = results.length > 0;
}

// Chrome shares only some file types; if JSON is refused, share it as .json.txt
function shareFiles(items) {
  if (!navigator.canShare) return null;
  const json = items.map((it) => new File([it.data], it.name, { type: 'application/json' }));
  if (navigator.canShare({ files: json })) return json;
  const txt = items.map((it) => new File([it.data], it.name + '.txt', { type: 'text/plain' }));
  if (navigator.canShare({ files: txt })) return txt;
  return null;
}

async function shareItems(items) {
  if (!items.length) return;
  const files = shareFiles(items);
  if (files) {
    try {
      await navigator.share({ files, title: items.length === 1 ? items[0].name : 'anduril-cal recordings' });
      for (const it of items) it.saved = true;
      renderResults();
      return;
    } catch (e) {
      if (e.name === 'AbortError') return;
      console.warn('share failed, downloading instead', e);
    }
  }
  for (const it of items) downloadItem(it);
}

function downloadItem(item) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([item.data], { type: 'application/json' }));
  a.download = item.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  item.saved = true;
  renderResults();
}

window.addEventListener('beforeunload', (e) => {
  if (pass || recording || results.some((it) => !it.saved)) {
    e.preventDefault();
    e.returnValue = '';
  }
});

// ---------- wiring ----------

for (const b of document.querySelectorAll('.seqBtn')) {
  b.addEventListener('click', () => startJob(b.dataset.seq, KINDS));
}
for (const b of document.querySelectorAll('.pass')) {
  b.addEventListener('click', () => startJob(b.dataset.seq, [b.dataset.kind]));
}
$('btnStop').addEventListener('click', onStop);
$('btnShareAll').addEventListener('click', () => shareItems(results).catch(fail));
$('btnStart').addEventListener('click', () => startCamera().catch(fail));
$('camSelect').addEventListener('change', () => { if (stream && !job) startCamera().catch(fail); });
$('btnApply').addEventListener('click', () => applySettings(readSettingRows()).catch(fail));
$('btnLock').addEventListener('click', () => lockCurrent().catch(fail));
$('preset').addEventListener('change', () => onPreset().catch(fail));
$('roiSize').addEventListener('input', () => { $('roiSizeV').textContent = $('roiSize').value + ' %'; });
$('btnRec').addEventListener('click', toggleRecording);
$('btnCopyCaps').addEventListener('click', () => navigator.clipboard.writeText($('caps').textContent).catch(fail));

updatePassUI();
renderResults();
if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
  setStatus('No camera access: open this page over HTTPS in a recent Chrome.', 'error');
  $('btnStart').disabled = true;
  for (const b of document.querySelectorAll('.seqBtn, .pass')) b.disabled = true;
} else {
  setStatus('Point the camera at the white card, then tap Aux LEDs or Main LED. The app sets up the camera by itself and records both passes.');
}
