'use strict';

// anduril-cal recorder v8: guided passes with automatic camera setup and our own
// exposure control; mean brightness of a region per frame. Every run starts with a
// probe section (bright and dim test steps) that the app checks live in pass 1.

const APP_VERSION = 13;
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
// the fetched file wins, so a stale number here only matters offline). The start of
// every sequence is the same: 10 s preview, start sync, then the probe steps
// (250 ticks each, 128 ticks dark after each): [bright?, label, camera channel].
const BUILTIN_SEQUENCES = {
  aux: { total_ticks: 17417, probe: [
    [true, 'green 8 mA (preview level)', 'g'],
    [true, 'red 30 mA (exp-low-red ruler top)', 'r'],
    [true, 'blue 10 mA (exp-check-blue ruler top)', 'b'],
    [false, 'red dim ruler q=1 (10 mA, CUR 1)', 'r'],
    [false, 'green ruler q=1 (5 mA, CUR 15)', 'g'],
    [false, 'blue ruler q=1 (10 mA, CUR 15)', 'b'],
  ] },
  main: { total_ticks: 9577, probe: [
    [true, 'ramp level 53 (brightest)', 'max'],
    [false, 'ramp level 6 (dimmest in this run)', 'max'],
  ] },
  mainlow: { total_ticks: 9505, probe: [
    [true, 'ramp level 12 (brightest)', 'max'],
    [false, 'ramp level 1 (dimmest)', 'max'],
    [false, 'path 2 DAC 4 (path12 reference)', 'max'],
  ] },
};
const NEED_8X_DEFAULT = 4;

// the standard start of a sequence as timeline steps (for the built-in fallback)
function builtinSteps(probe) {
  const steps = [];
  let t = 0;
  const add = (kind, ticks, block, tag, extra) => {
    steps.push(Object.assign({ kind, ticks, block, tag, start_tick: t }, extra || {}));
    t += ticks;
  };
  add(2, 640, 'preview', 'preview');
  add(1, 62, 'sync-start', 'sync-dark');
  for (let i = 0; i < 3; i++) {
    add(2, 16, 'sync-start', 'sync-on');
    add(1, 16, 'sync-start', 'sync-off');
  }
  add(1, 62, 'sync-start', 'sync-dark');
  for (const [bright, label, ch] of probe) {
    add(2, 250, 'probe', bright ? 'probe-bright' : 'probe-dim', bright
      ? { probe_label: label, camera_channel: ch }
      : { probe_label: label, camera_channel: ch, need_counts_8x: NEED_8X_DEFAULT });
    add(1, 128, 'probe', 'dark');
  }
  return steps;
}

const SEQ_INFO = {
  aux: { title: 'Aux', long: 'Aux LEDs', button: '1C', channel: 'g', pwm: true,
    setup: 'the light head a few cm from the card' },
  main: { title: 'Main', long: 'Main LED (bright)', button: '2C', channel: 'max', pwm: false,
    setup: 'the light 10–30 cm from the card' },
  // the dim run needs more than ×8: the phone crushes everything below about
  // 1/1000 of the preview to black, so its second pass uses ×24 (ISO limit)
  mainlow: { title: 'Main dim', long: 'Main LED (dim)', button: '3C', channel: 'max', pwm: false,
    hiFactor: 24, setup: 'paper directly on the light head, the lit paper filling the box' },
};
const SEQ_ORDER = ['aux', 'main', 'mainlow'];
// both passes play the same sequence; only the camera exposure differs
const KINDS = ['1x', '8x'];
// pass '8x' is the long-exposure pass: ×8, or the sequence's hiFactor
const FACTOR_8X = 8;
function hiFactor(seq) { return (SEQ_INFO[seq] && SEQ_INFO[seq].hiFactor) || FACTOR_8X; }
function passTitle(seq, kind) { return kind === '1x' ? '1× exposure' : `${hiFactor(seq)}× exposure`; }
const STOP_DRIFT = 1.07;     // MCU clock may be up to 5 % slow
const STOP_EXTRA_MS = 5000;
const DARK = 1;              // step kind: everything off

// what the app needs from a sequence timeline: preview length, the sync edges
// (tick, +1 rising / -1 falling) and the probe steps with their dark gaps
function parseSequence(name, d, source) {
  const steps = d.steps || [];
  let preview = 0;
  for (const s of steps) {
    if (s.block !== 'preview') break;
    preview += s.ticks;
  }
  const syncEdges = [{ tick: preview, dir: -1 }];   // preview end
  let darkBeforeProbe = null;
  for (const s of steps) {
    if (s.block !== 'sync-start') continue;
    if (s.tag === 'sync-on') {
      syncEdges.push({ tick: s.start_tick, dir: 1 });
      syncEdges.push({ tick: s.start_tick + s.ticks, dir: -1 });
    }
  }
  const probe = [];
  steps.forEach((s, i) => {
    if (s.tag !== 'probe-bright' && s.tag !== 'probe-dim') return;
    let a = i;
    while (a > 0 && steps[a - 1].kind === DARK) a--;
    let b = i;
    while (b + 1 < steps.length && steps[b + 1].kind === DARK) b++;
    const end = s.start_tick + s.ticks;
    probe.push({
      dim: s.tag === 'probe-dim', start_tick: s.start_tick, ticks: s.ticks,
      label: s.probe_label || `step ${i}`, channel: s.camera_channel || 'max',
      need: s.need_counts_8x !== undefined ? s.need_counts_8x : (s.tag === 'probe-dim' ? NEED_8X_DEFAULT : null),
      gap_before: a < i ? s.start_tick - steps[a].start_tick : 0,
      gap_after: b > i ? steps[b].start_tick + steps[b].ticks - end : 0,
    });
  });
  if (probe.length) {
    // the dark at 1x between the last sync flash and the first probe step
    const g = probe[0].gap_before;
    if (g > 20) darkBeforeProbe = [probe[0].start_tick - g, probe[0].start_tick];
  }
  const last = probe[probe.length - 1];
  return {
    name, source, total_ticks: d.total_ticks, tick_hz_nominal: d.tick_hz_nominal || 64,
    preview_ticks: preview || 640, sync_edges: syncEdges.length > 1 ? syncEdges : [],
    dark_before_probe: darkBeforeProbe, probe,
    probe_end_tick: last ? last.start_tick + last.ticks + last.gap_after : null,
  };
}

async function loadSequence(name) {
  try {
    const res = await fetch(`sequences/${name}.json`, { cache: 'no-cache' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const d = await res.json();
    if (!(d.total_ticks > 0)) throw new Error('no total_ticks');
    return parseSequence(name, d, 'fetched');
  } catch (e) {
    console.warn('sequence fetch failed, using built-in numbers', e);
    const fb = BUILTIN_SEQUENCES[name];
    return parseSequence(name, { total_ticks: fb.total_ticks, tick_hz_nominal: 64, steps: builtinSteps(fb.probe) }, 'builtin');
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
const aeScale = {};        // seq -> linear factor on the exposure target (lowered after a clipped probe step)
let frameWaiters = [];
let lastFrameWall = 0;

// ---------- browser, sound ----------

function isBrave() {
  return !!navigator.brave;
}

function showBrowserWarning(extra) {
  const msgs = [];
  if (extra) msgs.push(extra);
  $('browserWarn').textContent = msgs.join(' ');
  $('browserWarn').hidden = !msgs.length;
}

let audioCtx = null;
// call from a click: browsers only allow sound after a user gesture
function unlockAudio() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!audioCtx && AC) audioCtx = new AC();
    if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume();
  } catch (e) { /* no sound then */ }
}

// short signal: two high beeps for OK, three low ones for a problem
function signal(ok) {
  try {
    if (navigator.vibrate) navigator.vibrate(ok ? [120, 80, 120] : [400, 150, 400, 150, 400]);
  } catch (e) { /* ignore */ }
  if (!audioCtx) return;
  try {
    const t0 = audioCtx.currentTime + 0.02;
    const tones = ok ? [[1320, 0, 0.12], [1760, 0.18, 0.15]] : [[330, 0, 0.3], [330, 0.45, 0.3], [330, 0.9, 0.3]];
    for (const [f, at, dur] of tones) {
      const o = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      o.type = 'sine';
      o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t0 + at);
      g.gain.exponentialRampToValueAtTime(0.4, t0 + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + at + dur);
      o.connect(g).connect(audioCtx.destination);
      o.start(t0 + at);
      o.stop(t0 + at + dur + 0.05);
    }
  } catch (e) { /* ignore */ }
}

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
  if (!job) setStatus('Camera on. Point it at the white card, then tap the button of the run.');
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
    ctx.moveTo(0, Y(pass.aeTarget || AE_TARGET));
    ctx.lineTo(w, Y(pass.aeTarget || AE_TARGET));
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
  const f = pass.liveFactor || pass.exposureFactor;
  if (f && Math.abs(f - 1) > 0.005) parts.push(`×${f.toFixed(2)}${pass.liveFactor ? ' (setup check)' : ''}`);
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
function linearToSrgb(l) {
  l = Math.min(Math.max(l, 0), 1);
  return 255 * (l <= 0.0031308 ? l * 12.92 : 1.055 * Math.pow(l, 1 / 2.4) - 0.055);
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
  p.lastPlan = pl;
  const c = { exposureMode: 'manual', exposureTime: pl.exposureTime };
  if (pl.iso !== undefined) c.iso = pl.iso;
  const rep = await applySettings(c);
  const s = track.getSettings();
  if (s.exposureMode !== undefined && s.exposureMode !== 'manual') {
    // Some browsers (Brave reports "none") don't report the camera settings
    // truthfully. Don't give up: whether the exposure really follows is
    // checked by the image brightness during the auto exposure.
    p.reportedExposureMode = s.exposureMode;
    if (!p.modeUnconfirmed) {
      p.modeUnconfirmed = true;
      p.notes.push(`camera reports exposureMode "${s.exposureMode}" after asking for manual; ` +
        'checking by image brightness instead');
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
  if (SEQ_INFO[p.seq].channel === 'max') {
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
  const TARGET = p.aeTarget || AE_TARGET;
  const LT = srgbToLinear(TARGET);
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
          'when the exposure changes ×' + kx.toFixed(1) + '). Try another browser.');
      }
    }
    prev = { exp: cur, m };
    if (SEQ_INFO[p.seq].channel === 'max' && m.sat <= SAT_LIMIT) p.channel = m.channel;  // clipped channels say nothing
    setDetail(`Adjusting exposure: ${formatValue('exposureTime', cur.exposureTime)}` +
      `${cur.iso !== undefined ? ', ISO ' + Math.round(cur.iso) : ''} → mean ${m.mean.toFixed(0)}, sat ${(m.sat * 100).toFixed(2)} %`);
    const satBad = m.sat > SAT_LIMIT;
    if (!satBad) {
      const score = Math.abs(m.mean - TARGET) + (m.mean > TARGET ? 5 : 0);
      if (!best || score < best.score) best = { exp: cur, m, score };
    } else {
      Xsat = Math.min(Xsat, cur.X);
    }

    // converged?
    if (!satBad && Math.abs(m.mean - TARGET) <= AE_TOL) return { exp: cur, m, ok: true };
    if (!satBad && m.mean < TARGET && Xsat / cur.X < 1.15) {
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
        if (m.mean < TARGET && cur.exposureTime >= L.tMax) {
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
  unlockAudio();
  hideProbe();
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
function passLabel(seq, kind, n, of) {
  return of > 1 ? `Pass ${n} of ${of} (${passTitle(seq, kind)})` : `Single pass (${passTitle(seq, kind)})`;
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
            res.reason === 'probe' ? `the setup check of pass ${i + 1} failed` :
            res.reason === 'exposure' ? `the exposure of pass ${i + 1} could not be set` : `pass ${i + 1} failed`;
          $('status').textContent += ` Pass ${i + 2} of ${kinds.length} was not started because ${why}.`;
        }
        break;
      }
    }
    if (!j.cancelled && kinds.length > 1 && kinds.every((k) => doneKeys.has(seq + '-' + k))) {
      const next = nextSeq();
      setStatus(`${info.long}: both passes saved. Share or download them below.` +
        (next ? ` Next: ${SEQ_INFO[next].long} (light: ${SEQ_INFO[next].button}).` : ' All done.'), 'ok');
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
// and (pass 1) a passed setup check
async function runPass(seq, kind, opts) {
  const info = SEQ_INFO[seq];
  const scale = aeScale[seq] || 1;
  const p = pass = {
    seq, kind, n: opts.n, of: opts.of, phase: 'starting', cancelled: !!(job && job.cancelled),
    stopRequested: false, error: null, notes: [], aeLog: [], channel: info.channel,
    aeScale: scale, aeTarget: Math.round(linearToSrgb(srgbToLinear(AE_TARGET) * scale) * 10) / 10,
    wallOff: 0,
  };
  if (scale < 1) p.notes.push(`exposure target lowered to ${p.aeTarget} (×${scale.toFixed(2)} in linear light after a clipped probe step)`);
  const lbl = passLabel(seq, kind, opts.n, opts.of);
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
    if (isBrave()) p.notes.push('browser: Brave');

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
    // no browser warning before arming: Chrome and Brave on the Pixel both
    // report exposure mode "none" and reject the focus lock, and still work;
    // the setup check (probe) tests how the image really behaves
    showBrowserWarning('');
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
    const checkNote = kind === '1x' && p.seqInfo.probe.length
      ? ' The first ~40 s are a setup check: the app tells you right after it whether to continue.' : '';
    setStatus(opts.n > 1
      ? `${lbl}: press ${info.button} on the light again.`
      : `${lbl}: point the camera at the white card, then press ${info.button} on the light.` + checkNote, 'ready');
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
    const probeEndMs = (p.seqInfo.probe_end_tick || 0) / p.seqInfo.tick_hz_nominal * 1000;
    // sample times share the performance.now() time base; guard against a different one
    let lagMs = detectWall - aboveSince;
    if (!(lagMs >= 0 && lagMs < 3000)) lagMs = 600;
    const previewWall = detectWall - lagMs;
    p.wallOff = previewWall - aboveSince;   // sample time -> performance.now()
    p.stopWall = previewWall + seqMs * STOP_DRIFT + STOP_EXTRA_MS;
    p.stopT = aboveSince + seqMs * STOP_DRIFT + STOP_EXTRA_MS;

    // 5. own auto exposure during the preview, then fixed
    p.phase = 'exposing';
    updatePassUI();
    setStatus(`${lbl}: light detected. Adjusting exposure — keep everything still.`, 'rec');
    const aeDeadline = Math.min(detectWall + AE_TIME_MS, previewWall + previewMs * 0.95 - 1500);
    const ae = await autoExpose(p, aeDeadline);
    p.aeResult = ae;
    p.lockPlan = p.lastPlan;          // the exact 1× exposure (as requested from the camera)
    p.aeDoneT = lastT(p);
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
        (ae.m.mean > p.aeTarget + AE_TOL || ae.m.sat > SAT_LIMIT)) {
      p.notes.push('needed less than 4 ms; using 4 ms at the lowest ISO');
    }
    p.convergedExp = ae.exp;
    if (kind === '1x' && ae.ok) pass1Exposure[seq] = ae.exp;

    // 6. 8× pass: 8 × the converged exposure (exposureTime first, then ISO)
    p.exposureFactor = 1;
    if (kind === '8x') {
      const fHi = hiFactor(seq);
      const exp = await applyExposure(p, planExposure(ae.exp.X * fHi, info.pwm, 'nearest'));
      p.exposureFactor = exp.X / ae.exp.X;
      const m = await measureStable(p);
      logAe(p, '8x', exp, m);
      p.exposureLockedT = m.t;
      if (p.exposureFactor < fHi * 0.95) {
        p.notes.push(`exposure factor only ×${p.exposureFactor.toFixed(2)} instead of ×${fHi} (camera limits)`);
        if (!warn) warn = `Only ×${p.exposureFactor.toFixed(1)} exposure was possible instead of ×${fHi} (camera limits).`;
      }
    } else {
      logAe(p, 'final', ae.exp, ae.m);
      p.exposureLockedT = ae.m.t;     // moved to after the probe once it has switched back to 1×
    }
    p.lockedSettings = pickSettings(track.getSettings());

    // 7. record until the sequence is over; pass 1 checks the probe section meanwhile
    p.phase = 'recording';
    updatePassUI();
    setDetail(warn);
    if (p.seqInfo.probe.length && ae.ok) {
      p.probeTask = kind === '1x' ? runProbe(p) : runCameraChecks(p);
    }
    while (!p.stopRequested && performance.now() < p.stopWall) {
      check(p);
      const left = Math.max(0, (p.stopWall - performance.now()) / 1000);
      const since = performance.now() - previewWall;
      if (p.probeState === 'running') {
        setStatus(`${lbl}: setup check – keep the phone and light still. ${p.probeProgress || ''}`, 'rec');
      } else if (p.probeState === 'failed') {
        setStatus(`${lbl}: setup check FAILED (see above). Click the light once to stop it; ` +
          'the app then stops and saves by itself. Or tap "Stop and save".', 'error');
      } else {
        const what = since < previewMs + 1000 ? 'preview' : since < probeEndMs + 500 ? 'setup part' : 'measuring';
        setStatus(`${lbl}: recording (${what}). Keep the phone and light still. ${fmtTime(left)} left.`, 'rec');
      }
      $('progress').value = Math.min(1, since / (p.stopWall - previewWall));
      if (performance.now() - lastFrameWall > 3000) setDetail('No camera frames! Keep this page in front and the screen on.');
      else setDetail([warn, p.probeWarn].filter(Boolean).join(' '));
      // after a failed check the user switches the light off: stop when it stays dark
      if (p.probeState === 'failed' && lightOffMs(p) > 5000) {
        p.lightStopped = true;
        p.notes.push('stopped: the light went off after the failed setup check');
        break;
      }
      await sleep(250);
    }
    if (p.probeTask) await p.probeTask;
    const stopped = p.stopRequested || p.lightStopped;
    const probeFailed = p.probeState === 'failed';
    finishPass(p, p.lightStopped ? 'light off after failed setup check' : p.stopRequested ? 'stopped by user' : 'complete', warn);
    if (!ae.ok) {
      setStatus(`${lbl} was saved, but the exposure could not be set: ${warn}`, 'error');
      result = { ok: false, reason: 'exposure' };
    } else if (probeFailed) {
      setStatus(`${lbl}: the setup check failed (see above). The recording was saved. ` +
        `Fix the problem, then tap ${info.long} again.`, 'error');
      result = { ok: false, reason: 'probe' };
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
        p.stopRequested = true;   // ends a running probe
        if (p.probeTask) await p.probeTask.catch(() => {});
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

// how long the measured channel has been at the dark level (ms), after the probe
function lightOffMs(p) {
  const s = p.rec.samples;
  if (!s.length || p.darkThr === undefined) return 0;
  const tEnd = s[s.length - 1].t;
  let j = s.length;
  for (let k = 0; j > 0 && k < 600; k++) {
    const x = s[j - 1];
    if (x.t <= (p.probeEndT || 0) || chanValue(x, p.channel) >= p.darkThr) break;
    j--;
  }
  return j < s.length ? tEnd - s[j].t : 0;
}

// ---------- probe: setup check at the start of every run ----------
//
// After the start sync every sequence plays "probe-bright" steps (must not clip at
// the 1× exposure) and "probe-dim" steps (need a few counts above dark at 8×),
// ~3.9 s each with ~2 s dark between. In pass 1 the app predicts their timing from
// the preview and the start flashes, evaluates the middle of each step, switches to
// 8× for the dim steps (and back to the exact 1× exposure afterwards), checks the
// camera, and tells the user right away whether the run is usable.

const PROBE_WIN_MS = 1200;       // evaluated middle of each probe step
const PROBE_SAT_MAX = 0.001;     // share of clipped pixels on a bright step
const PROBE_MEAN_MAX = 245;      // channel mean on a bright step
const PROBE_DRIFT_MAX = 0.01;    // brightness change within a constant step (linear light)
const PROBE_FPS_MIN = 25;
const PROBE_RETURN_TOL = 0.01;   // same level at 1× before and after the 8× steps
const SWITCH_AFTER_MS = 250;     // exposure changes this long after a step has ended
const QUARTER = 0.25;            // exposure response test on the tail of a bright step

class ProbeAbort extends Error {}

const rnd = (v, d = 2) => (v === null || v === undefined || !isFinite(v) ? null : Math.round(v * 10 ** d) / 10 ** d);
const median = (a) => {
  const s = a.slice().sort((x, y) => x - y);
  return s.length ? (s.length % 2 ? s[(s.length - 1) / 2] : (s[s.length / 2 - 1] + s[s.length / 2]) / 2) : NaN;
};
const capFirst = (t) => t.charAt(0).toUpperCase() + t.slice(1);
const expOut = (e) => (e ? { exposureTime: e.exposureTime, iso: e.iso === undefined ? null : e.iso, X: rnd(e.X, 3) } : null);

function probeCheck(p) {
  check(p);
  if (p.stopRequested) throw new ProbeAbort('stopped');
}

function lastT(p) {
  const s = p.rec.samples;
  return s.length ? s[s.length - 1].t : -Infinity;
}

// recorded samples with t1 <= t <= t2
function samplesIn(p, t1, t2) {
  const s = p.rec.samples;
  let lo = 0, hi = s.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (s[m].t < t1) lo = m + 1; else hi = m;
  }
  const out = [];
  for (let i = lo; i < s.length && s[i].t <= t2; i++) out.push(s[i]);
  return out;
}

function frameStats(fr) {
  const n = fr.length;
  if (!n) return null;
  const st = { n, t1: fr[0].t, t2: fr[n - 1].t };
  for (const k of ['r', 'g', 'b', 'sat']) st[k] = fr.reduce((a, s) => a + s[k], 0) / n;
  for (const k of ['r', 'g', 'b']) st['sd_' + k] = Math.sqrt(fr.reduce((a, s) => a + (s[k] - st[k]) ** 2, 0) / n);
  st.satMax = Math.max(...fr.map((s) => s.sat));
  return st;
}
const brightestKey = (st) => ['r', 'g', 'b'].reduce((a, k) => (st[k] > st[a] ? k : a), 'g');
const statOut = (st) => (st ? { n: st.n, r: rnd(st.r), g: rnd(st.g), b: rnd(st.b), sat: rnd(st.sat, 5) } : null);

// wait until the camera has delivered frames up to sample time t
async function waitForSamples(p, t) {
  const wallLimit = t + p.wallOff + 4000;
  while (lastT(p) < t) {
    probeCheck(p);
    if (performance.now() > wallLimit) throw new ProbeAbort('no camera frames');
    await sleep(50);
  }
}

// wait until the wall clock reaches sample time t
async function waitForTime(p, t) {
  for (;;) {
    probeCheck(p);
    const d = t + p.wallOff - performance.now();
    if (d <= 0) return;
    await sleep(Math.min(d, 100));
  }
}

// change the exposure during the probe: '1x' (the exact locked one), '8x', 'q' (quarter);
// logged in aeLog with phase "probe"; returns the time of the first settled frame
async function probeSwitch(p, to) {
  const plan = to === '8x' ? p.plan8 : to === 'q' ? p.planQ : p.lockPlan;
  const reqT = lastT(p);
  await applyExposure(p, plan);
  p.probeExp = to;
  p.liveFactor = to === '1x' ? null : plan.X / p.lockPlan.X;
  await waitFrames(SETTLE_FRAMES);
  const fr = await waitFrames(MEASURE_FRAMES);
  if (!fr.length) throw new ProbeAbort('no camera frames');
  const st = frameStats(fr);
  p.aeLog.push({
    t: rnd(fr[0].t, 3),
    phase: 'probe',
    step: to,
    requestT: rnd(reqT, 3),
    exposureTime: plan.exposureTime,
    iso: plan.iso === undefined ? null : plan.iso,
    factor: rnd(plan.X / p.lockPlan.X, 4),
    mean: rnd(chanValue(st, p.channel)),
    sat: rnd(st.sat, 5),
    channel: p.channel === 'max' ? brightestKey(st) : p.channel,
  });
  return fr[0].t;
}

// threshold crossings with hysteresis; times interpolated at the middle level
function findEdges(fr, ch, lo, hi) {
  const mid = (lo + hi) / 2, hy = 0.2 * (hi - lo);
  const v = (s) => chanValue(s, ch);
  const out = [];
  let state = 0;
  for (let i = 0; i < fr.length; i++) {
    const x = v(fr[i]);
    if (!state) {
      if (x > mid + hy) state = 1; else if (x < mid - hy) state = -1;
      continue;
    }
    if ((state < 0 && x > mid + hy) || (state > 0 && x < mid - hy)) {
      const ns = -state;
      let j = i;
      while (j > 0 && (v(fr[j - 1]) - mid) * ns > 0) j--;
      let t = fr[j].t;
      if (j > 0) {
        const a = v(fr[j - 1]), b = v(fr[j]);
        if (b !== a) t = fr[j - 1].t + (mid - a) / (b - a) * (fr[j].t - fr[j - 1].t);
      }
      out.push({ t, dir: ns });
      state = ns;
    }
  }
  return out;
}

function fitLine(pts) {
  let sw = 0, sx = 0, sy = 0, sxx = 0, sxy = 0;
  for (const q of pts) {
    sw += q.w; sx += q.w * q.tick; sy += q.w * q.t; sxx += q.w * q.tick * q.tick; sxy += q.w * q.tick * q.t;
  }
  const den = sw * sxx - sx * sx;
  if (!(Math.abs(den) > 1e-9)) return null;
  const ms = (sw * sxy - sx * sy) / den;
  const t0 = (sy - ms * sx) / sw;
  const res = pts.map((q) => q.t - (t0 + ms * q.tick));
  return { t0, ms, res, rms: Math.sqrt(res.reduce((a, r) => a + r * r, 0) / res.length), maxRes: Math.max(...res.map(Math.abs)) };
}

// t = t0 + tick * ms, dropping outliers (> 60 ms)
function robustFit(points) {
  const pts = points.slice();
  for (;;) {
    const ticks = pts.map((q) => q.tick);
    if (pts.length < 2 || Math.max(...ticks) - Math.min(...ticks) < 100) return null;
    const f = fitLine(pts);
    if (!f) return null;
    if (f.maxRes <= 60 || pts.length <= 3) {
      if (f.maxRes > 120) return null;
      f.pts = pts;
      return f;
    }
    let k = 0;
    f.res.forEach((r, i) => { if (Math.abs(r) > Math.abs(f.res[k])) k = i; });
    pts.splice(k, 1);
  }
}

// the preview's rising edge, from the frames around the detection
function previewRiseT(p) {
  const fr = samplesIn(p, p.previewStartT - 500, p.previewStartT);
  const thr = p.baseline.threshold;
  const n = fr.length;
  if (n < 2 || fr[n - 1].t !== p.previewStartT) return null;
  const a = chanValue(fr[n - 2], p.channel), b = chanValue(fr[n - 1], p.channel);
  if (!(a < thr && b >= thr)) return null;
  return fr[n - 2].t + (thr - a) / (b - a) * (fr[n - 1].t - fr[n - 2].t);
}

// real tick rate and start from the preview end and the start flashes
function fitTiming(p) {
  const S = p.seqInfo, msNom = 1000 / S.tick_hz_nominal;
  const ch = p.channel;
  const want = S.sync_edges;
  if (!want.length) return { ok: false, why: 'the sequence has no start flashes' };
  const tLock = p.aeDoneT + 250;
  const hiFr = samplesIn(p, tLock, p.previewStartT + S.preview_ticks * msNom / 1.07 - 250);
  const all = samplesIn(p, p.previewStartT + 500, Infinity);
  const vals = all.map((s) => chanValue(s, ch)).sort((a, b) => a - b);
  if (vals.length < 20) return { ok: false, why: 'too few camera frames' };
  const lo = vals[Math.floor(vals.length * 0.05)];
  const hi = hiFr.length >= 3 ? median(hiFr.map((s) => chanValue(s, ch))) : vals[Math.floor(vals.length * 0.95)];
  const out = { lo: rnd(lo), hi: rnd(hi) };
  if (hi - lo < 15) return Object.assign(out, { ok: false, why: `the light is barely visible (preview ${hi.toFixed(0)}, dark ${lo.toFixed(0)})` });
  const edges = findEdges(all, ch, lo, hi);
  // the preview end is the falling edge that is followed by the flash pattern
  let best = [];
  edges.forEach((e0, k0) => {
    if (e0.dir !== want[0].dir) return;
    const dn0 = want[0].tick * msNom;
    if (Math.abs(e0.t - p.previewStartT - dn0) > 0.1 * dn0 + 500) return;
    const pts = [{ tick: want[0].tick, t: e0.t, w: 1 }];
    let k = k0 + 1;
    for (let w = 1; w < want.length && k < edges.length; w++, k++) {
      const e = edges[k], prev = pts[pts.length - 1];
      const dn = (want[w].tick - prev.tick) * msNom;
      if (e.dir !== want[w].dir || Math.abs(e.t - prev.t - dn) > 0.08 * dn + 60) break;
      pts.push({ tick: want[w].tick, t: e.t, w: 1 });
    }
    if (pts.length > best.length) best = pts;
  });
  out.syncEdges = best.length;
  out.syncEdgesExpected = want.length;
  const pts = best.slice();
  const rise = previewRiseT(p);
  if (rise !== null) pts.push({ tick: 0, t: rise, w: 0.3 });
  const f = robustFit(pts);
  if (!f || best.length < 2) {
    return Object.assign(out, { ok: false, why: `the start flashes were not found (${best.length} of ${want.length} edges)` });
  }
  if (f.ms < msNom / 1.07 || f.ms > msNom / 0.93) {
    return Object.assign(out, { ok: false, why: `implausible light clock (${(1000 / f.ms).toFixed(2)} Hz)` });
  }
  return Object.assign(out, { ok: true, t0: f.t0, ms: f.ms, pts: f.pts, rms: f.rms });
}

// refine the timing with the rising edge of a bright probe step
function refineRise(p, st, key, dark, level) {
  if (!(level - dark > 15)) return;
  const tp = p.tm.t0 + st.start_tick * p.tm.ms;
  const fr = samplesIn(p, tp - 800, tp + 800);
  const rises = findEdges(fr, key, dark, Math.min(level, 250)).filter((e) => e.dir > 0);
  if (!rises.length) return;
  const e = rises.reduce((a, b) => (Math.abs(b.t - tp) < Math.abs(a.t - tp) ? b : a));
  if (Math.abs(e.t - tp) > 500) return;
  const f = robustFit(p.tm.pts.concat([{ tick: st.start_tick, t: e.t, w: 1 }]));
  if (f && Math.abs(f.ms * p.seqInfo.tick_hz_nominal / 1000 - 1) < 0.07) Object.assign(p.tm, { t0: f.t0, ms: f.ms, pts: f.pts, rms: f.rms });
}

// relative change (linear light) from the first to the last third of the frames
function driftOf(fr, key, dark) {
  if (fr.length < 9) return null;
  const n3 = Math.floor(fr.length / 3);
  const m = (a) => a.reduce((x, s) => x + s[key], 0) / a.length;
  const d = srgbToLinear(dark);
  const a = srgbToLinear(m(fr.slice(0, n3))) - d, b = srgbToLinear(m(fr.slice(-n3))) - d;
  return a > 0 ? b / a - 1 : null;
}

// what the browser does not do as asked (warnings; the image behaviour decides)
function browserProblems(p) {
  const out = [];
  if (p.modeUnconfirmed) out.push(`reports exposure mode "${p.reportedExposureMode}" instead of "manual"`);
  const lk = p.lockNotes;
  if (lk && lk.asked) {
    if (lk.asked.focusMode && lk.focusMode !== lk.asked.focusMode) out.push('rejected the focus lock');
    if (lk.asked.whiteBalanceMode && lk.whiteBalanceMode !== lk.asked.whiteBalanceMode) out.push('rejected the white balance lock');
  }
  if (lk && lk.notes && lk.notes.some((n) => /not locked/.test(n))) out.push('cannot lock focus or white balance');
  return out;
}

function brightFail(p, st, key, mean, sat) {
  const lock = p.lockPlan;
  const L = exposureLimits(SEQ_INFO[p.seq].pwm);
  const atMin = lock.exposureTime <= L.tMin + 1e-6 && (!L.isoCtl || lock.iso <= L.isoMin + 1e-6);
  const what = `"${st.label}" is clipped at the 1× exposure (${key.toUpperCase()} ${mean.toFixed(0)}/255, ` +
    `${(sat * 100).toFixed(2)} % of the pixels clipped).`;
  if (atMin) {
    return { text: what + ' The exposure is already at its minimum: move the light further from the card ' +
      '(or the phone further away).', scale: null };
  }
  let f = mean < 254 && sat < 0.05 ? srgbToLinear(235) / srgbToLinear(mean) : 0.5;
  f = Math.min(0.9, Math.max(0.25, f));
  return { text: what + ' Only the brightest steps clip; the analysis does not need them.', scale: null };
}

function dimFail(p, st, counts, darkLevel, factor) {
  const info = SEQ_INFO[p.seq];
  const what = `"${st.label}" gives only ${counts.toFixed(1)} counts above dark at ×${factor.toFixed(1)} exposure (needs ${st.need}).`;
  const acts = [];
  if (darkLevel > 25) acts.push('make the room darker: lights off, no screens or windows shining on the card');
  const ae = p.aeResult;
  if (ae && ae.note && /longest exposure|too dim/.test(ae.note)) {
    acts.push(`move the light closer (the exposure is already at its maximum): ${info.setup}`);
  } else if ((ae && ae.note && /bright spots/.test(ae.note)) || (ae && ae.m && ae.m.mean < p.aeTarget - 25)) {
    acts.push('light the box more evenly (bright spots limit the exposure): move the light a little further away ' +
      'or use a diffuser, or make the measurement box smaller under Advanced');
  }
  if (p.aeScale < 1) acts.push('the exposure was lowered after a clipped bright step earlier, which costs signal here');
  if (factor < hiFactor(p.seq) * 0.95) acts.push(`the camera only allowed ×${factor.toFixed(1)} instead of ×${hiFactor(p.seq)}`);
  if (!acts.length) {
    acts.push('the setup looks fine, so this is a limit of the camera: moving the light does not help, because the ' +
      'app exposes for the brightest step and the ratio stays the same. This step cannot be measured with this ' +
      'phone; the sequence needs a brighter dim step');
  }
  return what + ' ' + capFirst(acts.join('; ')) + '.';
}

// exposure response: quarter exposure on the tail of a bright step
async function quarterTest(p, key, mean1, dark, s1) {
  const pr = p.probe;
  const kx = p.planQ.X / p.lockPlan.X;
  if (kx > 0.7) { pr.quarter = { skipped: 'no shorter exposure possible' }; return; }
  if (mean1 >= PROBE_MEAN_MAX || mean1 - dark < 30) { pr.quarter = { skipped: 'step clipped or too dim' }; return; }
  await waitForTime(p, s1() - 1250);
  const settled = await probeSwitch(p, 'q');
  await waitForSamples(p, s1() - 150);
  const fr = samplesIn(p, settled + 60, s1() - 150);
  if (fr.length < 4) { pr.quarter = { skipped: 'too few frames before the step ended' }; return; }
  const mq = frameStats(fr)[key];
  const d = srgbToLinear(dark);
  const km = (srgbToLinear(mq) - d) / (srgbToLinear(mean1) - d);
  pr.quarter = {
    exposureFactor: rnd(kx, 4), brightnessFactor: rnd(km, 4),
    follow: km > 0 ? rnd(Math.log(km) / Math.log(kx), 3) : null,
    mean1x: rnd(mean1), meanQuarter: rnd(mq), frames: fr.length, channel: key,
  };
}

// exposure response from the auto exposure steps during the preview (fallback)
function aeFollow(p) {
  const e = p.aeLog.filter((x) => x.phase === 'ae');
  const f = [];
  for (let i = 1; i < e.length; i++) {
    const a = e[i - 1], b = e[i];
    if (a.sat > SAT_LIMIT || b.sat > SAT_LIMIT || a.mean < 8 || b.mean < 8 || a.mean > 240 || b.mean > 240) continue;
    const kx = (b.exposureTime * (b.iso || 1)) / (a.exposureTime * (a.iso || 1));
    if (Math.abs(Math.log(kx)) < Math.log(1.5)) continue;
    f.push(Math.log(srgbToLinear(b.mean) / srgbToLinear(a.mean)) / Math.log(kx));
  }
  return f.length ? median(f) : null;
}

function fpsCheck(p, t1, t2) {
  const fr = samplesIn(p, t1, t2);
  if (fr.length < 30) return { name: 'frame rate', ok: false, hard: true, value: null, need: `≥ ${PROBE_FPS_MIN} fps, steady`, message: 'Too few camera frames. Keep this page in front and the screen on.' };
  const dts = [];
  for (let i = 1; i < fr.length; i++) dts.push(fr[i].t - fr[i - 1].t);
  const med = median(dts);
  const fps = (fr.length - 1) / ((fr[fr.length - 1].t - fr[0].t) / 1000);
  const drops = dts.filter((d) => d > 1.5 * med).length / dts.length;
  const maxGap = Math.max(...dts);
  const ok = fps >= PROBE_FPS_MIN && drops <= 0.05 && maxGap < 300;
  return {
    name: 'frame rate', ok, hard: true,
    value: `${fps.toFixed(1)} fps, ${(drops * 100).toFixed(1)} % late frames, longest gap ${maxGap.toFixed(0)} ms`,
    need: `≥ ${PROBE_FPS_MIN} fps, ≤ 5 % late frames, no gap ≥ 300 ms`,
    message: ok ? 'steady' : `The camera is too slow or stutters (${fps.toFixed(1)} frames/s, longest gap ${maxGap.toFixed(0)} ms). ` +
      'Close other apps, turn off battery saver, keep this page in front and don\'t touch the phone, then start again.',
  };
}

function locksCheck(p) {
  const probs = browserProblems(p);
  return {
    name: 'camera locks', ok: !probs.length, hard: false,
    value: probs.length ? probs.join('; ') : 'exposure, focus and white balance locked',
    need: 'manual exposure, focus and white balance reported by the camera',
    message: probs.length ? `The camera ${probs.join(', ')} (only a note: the image checks decide).` : 'locked',
  };
}

// pass 1: evaluate the probe live
async function runProbe(p) {
  const pr = p.probe = { evaluated: true, ok: null, checks: [], steps: [], timing: null };
  p.probeState = 'running';
  showProbe(p);
  try {
    await probeSteps(p);
  } catch (e) {
    pr.evaluated = false;
    if (e instanceof ProbeAbort || e instanceof Cancelled) {
      pr.aborted = e.message || 'cancelled';
    } else {
      console.error(e);
      pr.error = String((e && e.message) || e);
    }
    // never leave the camera at a probe exposure
    if (p.probeExp && p.probeExp !== '1x' && track && !p.cancelled) {
      try {
        await applyExposure(p, p.lockPlan);
        p.probeExp = '1x';
        p.liveFactor = null;
        p.aeLog.push({ t: rnd(lastT(p), 3), phase: 'probe', step: '1x', exposureTime: p.lockPlan.exposureTime,
          iso: p.lockPlan.iso === undefined ? null : p.lockPlan.iso, factor: 1, mean: null, sat: null, channel: p.channel,
          note: 'restored after an aborted setup check' });
        p.exposureLockedT = lastT(p) + 500;
      } catch (e2) { /* the pass is ending anyway */ }
    }
  }
  finishProbe(p);
}

async function probeSteps(p) {
  const S = p.seqInfo;
  const pr = p.probe;
  const info = SEQ_INFO[p.seq];
  const msNom = 1000 / S.tick_hz_nominal;
  const add = (c) => pr.checks.push(Object.assign({ hard: true }, c));
  p.plan8 = planExposure(p.lockPlan.X * hiFactor(p.seq), info.pwm, 'nearest');
  p.planQ = planExposure(p.lockPlan.X * QUARTER, info.pwm, 'down');
  const factor8 = p.plan8.X / p.lockPlan.X;
  pr.exposures = { x1: expOut(p.lockPlan), x8: expOut(p.plan8), quarter: expOut(p.planQ), factor8: rnd(factor8, 4) };
  p.probeExp = '1x';

  // 1. timing from the preview and the start flashes
  p.probeProgress = 'finding the start flashes…';
  const lastSync = S.sync_edges.length ? S.sync_edges[S.sync_edges.length - 1].tick : S.preview_ticks;
  await waitForSamples(p, p.previewStartT + (lastSync + 20) * msNom / 0.93);
  const tm = fitTiming(p);
  pr.timing = { ok: tm.ok, why: tm.why || null, lo: tm.lo, hi: tm.hi, syncEdges: tm.syncEdges,
    previewStartT: rnd(p.previewStartT, 3) };
  if (!tm.ok) {
    add({ name: 'timing', ok: false, value: null, need: 'start flashes found',
      message: `The light's start flashes could not be found: ${tm.why}. Make sure the lit spot is inside the box ` +
        'and nothing moves in front of the camera.' });
    return;
  }
  p.tm = tm;
  const T = (tick) => p.tm.t0 + tick * p.tm.ms;

  // 2. dark at 1× right before the probe
  let dark1 = null;
  const db = S.dark_before_probe;
  if (db) {
    await waitForSamples(p, T(db[1]) - 150);
    dark1 = frameStats(samplesIn(p, T(db[0]) + 300, T(db[1]) - 150));
  }
  if (!dark1) dark1 = { n: 0, r: tm.lo, g: tm.lo, b: tm.lo, sd_r: 0, sd_g: 0, sd_b: 0, sat: 0 };
  pr.dark1x = statOut(dark1);
  const dkc = chanValue(dark1, p.channel);
  p.darkThr = dkc + Math.max(4, 0.08 * (tm.hi - dkc));

  // 3. the probe steps
  const probe = S.probe;
  const firstDim = probe.findIndex((s) => s.dim);
  let quarterAt = -1;     // the bright step right before the first dim one (or the last one)
  if (firstDim > 0 && !probe[firstDim - 1].dim) quarterAt = firstDim - 1;
  else if (firstDim < 0) quarterAt = probe.length - 1;
  const brightLin = {};   // label -> linear level at 1× (before any 8× step)
  let seenDim = false;
  let repeatChecked = false;
  const drifts = [];
  for (let i = 0; i < probe.length; i++) {
    const st = probe[i];
    const s0 = () => T(st.start_tick);
    const s1 = () => T(st.start_tick + st.ticks);
    const gapStart = () => T(st.start_tick - st.gap_before);
    const mid = () => (s0() + s1()) / 2;
    const want = st.dim ? '8x' : '1x';
    p.probeProgress = `Step ${i + 1} of ${probe.length}: ${st.label}.`;
    showProbe(p);
    const rec = { label: st.label, kind: st.dim ? 'dim' : 'bright', channel: st.channel, startTick: st.start_tick };
    pr.steps.push(rec);

    let darkBefore = null;
    if (p.probeExp !== want) {
      await waitForTime(p, gapStart() + SWITCH_AFTER_MS);
      const settled = await probeSwitch(p, want);
      if (want === '1x') p.exposureLockedT = settled;
      if (st.dim) {
        await waitForSamples(p, s0() - 250);
        darkBefore = frameStats(samplesIn(p, Math.max(settled + 100, gapStart() + 600), s0() - 250));
      }
    } else if (st.dim) {
      await waitForSamples(p, s0() - 250);
      darkBefore = frameStats(samplesIn(p, gapStart() + 300, s0() - 250));
    }

    await waitForSamples(p, mid() + PROBE_WIN_MS / 2);
    const win = frameStats(samplesIn(p, mid() - PROBE_WIN_MS / 2, mid() + PROBE_WIN_MS / 2));
    if (!win || win.n < 5) throw new ProbeAbort(`too few camera frames in "${st.label}"`);
    rec.window = [rnd(mid() - PROBE_WIN_MS / 2, 1), rnd(mid() + PROBE_WIN_MS / 2, 1)];
    rec.level = statOut(win);

    if (!st.dim) {
      const key = st.channel === 'max' ? brightestKey(win) : st.channel;
      const mean = win[key];
      rec.channelUsed = key;
      refineRise(p, st, key, dark1[key], mean);
      const isQ = i === quarterAt;
      const dEnd = isQ ? mid() + PROBE_WIN_MS / 2 : s1() - 600;
      await waitForSamples(p, dEnd);
      const drift = driftOf(samplesIn(p, s0() + 600, dEnd), key, dark1[key]);
      rec.drift = rnd(drift, 5);
      const clipped = !(win.sat < PROBE_SAT_MAX && mean < PROBE_MEAN_MAX);
      if (drift !== null && !clipped) drifts.push({ label: st.label, drift });
      const c = { name: `bright: ${st.label}`, ok: !clipped,
        value: `${key.toUpperCase()} ${mean.toFixed(1)}/255, ${(win.sat * 100).toFixed(3)} % clipped`,
        need: `mean < ${PROBE_MEAN_MAX}, < ${PROBE_SAT_MAX * 100} % clipped`, message: 'not clipped' };
      if (clipped) {
        const bf = brightFail(p, st, key, mean, win.sat);
        c.message = bf.text;
        if (bf.scale) pr.newScale = Math.min(pr.newScale || 1, bf.scale);
      }
      add(c);
      const lin = srgbToLinear(mean) - srgbToLinear(dark1[key]);
      if (seenDim && brightLin[st.label] !== undefined && !repeatChecked && !clipped) {
        // the same bright step again after the 8× steps: does 1× give the same level?
        const ratio = lin / brightLin[st.label];
        repeatChecked = true;
        add({ name: 'back to 1×', ok: Math.abs(ratio - 1) <= PROBE_RETURN_TOL,
          value: `${((ratio - 1) * 100).toFixed(2)} % on "${st.label}"`, need: `within ±${PROBE_RETURN_TOL * 100} %`,
          message: Math.abs(ratio - 1) <= PROBE_RETURN_TOL ? 'same level as before the 8× steps'
            : `After switching back from 8×, "${st.label}" is ${((ratio - 1) * 100).toFixed(1)} % off. ` +
              'The camera does not return to the same exposure: keep everything still.' });
      } else if (brightLin[st.label] === undefined) {
        brightLin[st.label] = lin;
      }
      if (isQ) await quarterTest(p, key, mean, dark1[key], s1);
    } else {
      seenDim = true;
      const nextDim = !!(probe[i + 1] && probe[i + 1].dim);
      const gapEnd = () => s1() + st.gap_after * p.tm.ms;
      await waitForSamples(p, Math.min(s1() + 1000, gapEnd() - 250));
      const darkAfter = frameStats(samplesIn(p, s1() + 300, Math.min(s1() + 1000, gapEnd() - 250)));
      if (!nextDim) {
        // back to the exact 1× exposure in this gap
        await waitForTime(p, s1() + 1050);
        p.exposureLockedT = await probeSwitch(p, '1x');
      }
      const darks = [darkBefore, darkAfter].filter((d) => d && d.n >= 3);
      if (!darks.length) throw new ProbeAbort(`no dark frames around "${st.label}"`);
      const dk = {};
      for (const k of ['r', 'g', 'b', 'sd_r', 'sd_g', 'sd_b']) dk[k] = darks.reduce((a, d) => a + d[k] * d.n, 0) / darks.reduce((a, d) => a + d.n, 0);
      const diff = { r: win.r - dk.r, g: win.g - dk.g, b: win.b - dk.b };
      const key = st.channel === 'max' ? ['r', 'g', 'b'].reduce((a, k) => (diff[k] > diff[a] ? k : a), 'g') : st.channel;
      const counts = diff[key];
      rec.channelUsed = key;
      rec.dark8x = { before: statOut(darkBefore), after: statOut(darkAfter) };
      rec.countsAboveDark = rnd(counts);
      rec.darkNoise = rnd(dk['sd_' + key]);
      const ok = counts >= st.need;
      add({ name: `dim: ${st.label}`, ok, value: `${key.toUpperCase()} ${counts.toFixed(1)} counts above dark (dark ${dk[key].toFixed(1)})`,
        need: `≥ ${st.need} counts at ×${factor8.toFixed(1)}`,
        message: ok ? 'measurable' : dimFail(p, st, counts, dk[key], factor8) });
    }
  }

  // 4. make sure the camera is back at 1×
  if (p.probeExp !== '1x') {
    const lastSt = probe[probe.length - 1];
    await waitForTime(p, T(lastSt.start_tick + lastSt.ticks) + SWITCH_AFTER_MS);
    p.exposureLockedT = await probeSwitch(p, '1x');
  }
  p.probeEndT = T(S.probe_end_tick);

  // 5. camera checks
  if (drifts.length) {
    const worst = drifts.reduce((a, b) => (Math.abs(b.drift) > Math.abs(a.drift) ? b : a));
    const ok = Math.abs(worst.drift) <= PROBE_DRIFT_MAX;
    const probs = browserProblems(p);
    add({ name: 'steady brightness', ok, value: `${(worst.drift * 100).toFixed(2)} % on "${worst.label}"`,
      need: `within ±${PROBE_DRIFT_MAX * 100} % during a constant step`,
      message: ok ? 'steady' : `The brightness changed by ${(worst.drift * 100).toFixed(1)} % during a constant step. ` +
        (probs.length ? `The camera is not really locked (the camera ${probs.join(', ')}).`
          : 'Something moves or the camera still adjusts itself: put phone and light on a stand and don\'t touch them.') });
  }
  const q = pr.quarter;
  let fol = null, folText = '';
  if (q && q.follow !== undefined && q.follow !== null) {
    fol = q.follow;
    folText = `×${q.exposureFactor.toFixed(2)} exposure → ×${q.brightnessFactor.toFixed(2)} brightness`;
  } else if (q && q.brightnessFactor !== undefined) {
    fol = 0;
    folText = `×${q.exposureFactor.toFixed(2)} exposure → no darker image`;
  } else {
    fol = aeFollow(p);
    if (fol !== null) folText = `auto exposure steps: response ${fol.toFixed(2)} (1 = exact)`;
  }
  if (fol === null) {
    add({ name: 'exposure follows', ok: true, hard: false, value: null, need: 'image brightness follows the exposure',
      message: `not checked (${(q && q.skipped) || 'no usable exposure change'})` });
  } else {
    const ok = fol > 0.4 && fol < 2.5;
    add({ name: 'exposure follows', ok, value: folText, need: 'image brightness follows the exposure',
      message: ok ? 'the image follows the exposure' : `The image does not follow the exposure (${folText}). ` +
        'The browser does not really control the camera exposure.' });
  }
  if (!repeatChecked) {
    // no repeated bright step: check what the camera reports, and the dark level
    const s = track ? track.getSettings() : {};
    let ok = true, val = 'reported settings not trusted (browser)';
    if (!p.modeUnconfirmed && s.exposureTime !== undefined) {
      const dt = Math.abs(s.exposureTime / p.lockPlan.exposureTime - 1);
      const di = p.lockPlan.iso && s.iso ? Math.abs(s.iso / p.lockPlan.iso - 1) : 0;
      ok = dt <= 0.01 && di <= 0.01;
      val = `camera reports ${formatValue('exposureTime', s.exposureTime)}${s.iso ? ', ISO ' + Math.round(s.iso) : ''}`;
    }
    if (p.exposureLockedT + 400 < p.probeEndT - 250) await waitForSamples(p, p.probeEndT - 250);
    const after = frameStats(samplesIn(p, (p.exposureLockedT || 0) + 100, p.probeEndT - 250));
    if (after) {
      pr.dark1xAfter = statOut(after);
      val += `; dark ${dkc.toFixed(1)} → ${chanValue(after, p.channel).toFixed(1)}`;
    }
    add({ name: 'back to 1×', ok, hard: false, value: val, need: 'the same exposure as before the 8× steps',
      message: ok ? 'same settings as before (no repeated bright step in this sequence to compare levels)'
        : 'The camera reports a different exposure after switching back from 8×.' });
  }
  const fHi = hiFactor(p.seq);
  add({ name: 'long exposure', ok: factor8 >= fHi * 0.95, hard: false, value: `×${factor8.toFixed(2)}`, need: `×${fHi}`,
    message: factor8 >= fHi * 0.95 ? 'possible' : `Only ×${factor8.toFixed(1)} is possible with this camera (exposure time and ISO limits).` });
  add(fpsCheck(p, p.previewStartT, lastT(p)));
  add(locksCheck(p));
  pr.timing = Object.assign(pr.timing, {
    tickHz: rnd(1000 / p.tm.ms, 3), t0: rnd(p.tm.t0, 2), msPerTick: rnd(p.tm.ms, 5), rmsMs: rnd(p.tm.rms, 1),
    edgesUsed: p.tm.pts.length,
  });
}

// Only problems that make the run worthless stop it: the camera timing,
// an exposure that is not really fixed, and (dim run only) the path 1 -> 2
// reference step being too dim for the camera.  Clipped bright steps
// and dim steps on the other runs are normal and covered by the analysis.
function isFatalCheck(p, c) {
  if (c.name === 'frame rate' || c.name === 'steady brightness' || c.name === 'exposure follows') return true;
  // (the moon levels 1 and 2 are below what a phone camera can see; the
  //  path 1 -> 2 reference is what the dim run must deliver)
  if (p.seq === 'mainlow' && c.name.startsWith('dim:') && /path12/.test(c.name)) return true;
  return false;
}

function finishProbe(p) {
  const pr = p.probe;
  pr.exposureLockedT = rnd(p.exposureLockedT, 3);
  for (const c of pr.checks) c.hard = isFatalCheck(p, c);
  const hard = pr.checks.filter((c) => c.hard && !c.ok);
  const soft = pr.checks.filter((c) => !c.hard && !c.ok);
  if (!pr.evaluated && !hard.length) {
    pr.ok = null;
    p.probeState = pr.error ? 'error' : 'aborted';
    if (pr.error) {
      pr.message = `The setup check could not be evaluated (${pr.error}). Recording continues; check the result afterwards.`;
      showProbe(p);
      signal(false);
    } else {
      hideProbe();
    }
    return;
  }
  // the exposure is never changed automatically between tries
  pr.ok = hard.length === 0;
  pr.warnings = soft.map((c) => c.message);
  if (pr.ok) {
    pr.message = 'Setup check OK – keep everything still, measuring…';
  } else {
    pr.message = 'Setup check FAILED: ' + hard.map((c) => c.message).join(' ') +
      ' Click the light once to stop it (the recording is saved), fix this, then start again.';
  }
  p.probeState = pr.ok ? 'ok' : 'failed';
  showProbe(p);
  signal(pr.ok);
}

// pass 2 (8×): the probe section is recorded at the fixed 8× exposure; only the
// camera itself is checked
async function runCameraChecks(p) {
  const S = p.seqInfo;
  const pr = p.probe = { evaluated: false, ok: null, checks: [],
    note: 'pass at a fixed exposure: the probe steps are recorded but not evaluated' };
  try {
    const endT = p.previewStartT + S.probe_end_tick * 1000 / S.tick_hz_nominal / 0.93;
    await waitForSamples(p, endT);
    pr.checks.push(fpsCheck(p, p.previewStartT, endT));
    pr.checks.push(locksCheck(p));
    pr.ok = pr.checks.every((c) => c.ok || !c.hard);
    const bad = pr.checks.filter((c) => !c.ok).map((c) => c.message);
    if (bad.length) p.probeWarn = bad.join(' ');
  } catch (e) {
    pr.aborted = String((e && e.message) || e);
  }
  pr.exposureLockedT = rnd(p.exposureLockedT, 3);
}

function hideProbe() {
  $('probeBox').hidden = true;
}

function showProbe(p) {
  const box = $('probeBox');
  const pr = p.probe;
  box.hidden = false;
  box.className = p.probeState === 'running' ? 'running' : p.probeState === 'ok' ? (pr.warnings && pr.warnings.length ? 'ok warn' : 'ok') : 'fail';
  const head = $('probeHead');
  const list = $('probeList');
  list.innerHTML = '';
  if (p.probeState === 'running') {
    head.textContent = 'Setup check running – keep everything still…';
    $('probeSub').textContent = p.probeProgress || '';
    return;
  }
  head.textContent = p.probeState === 'ok' ? 'Setup check OK – keep everything still, measuring…'
    : p.probeState === 'failed' ? 'Setup check FAILED' : 'Setup check not evaluated';
  if (p.probeState === 'failed') {
    $('probeSub').textContent = pr.checks.filter((c) => c.hard && !c.ok).map((c) => c.message).join(' ') +
      ' Click the light once to stop it (the recording is saved), fix this, then start again.';
  } else if (p.probeState === 'ok') {
    $('probeSub').textContent = pr.checks.some((c) => !c.ok)
      ? 'NOTE lines are only hints (for example clipped brightest steps are normal); the run is fine.' : '';
  } else {
    $('probeSub').textContent = pr.message || '';
  }
  for (const c of pr.checks) {
    const li = document.createElement('li');
    li.className = c.ok ? 'ok' : c.hard ? 'fail' : 'warn';
    const tag = document.createElement('b');
    tag.textContent = c.ok ? 'OK' : c.hard ? 'FAIL' : 'NOTE';
    li.appendChild(tag);
    li.appendChild(document.createTextNode(` ${c.name}: ${c.value === null || c.value === undefined ? '–' : c.value}`));
    list.appendChild(li);
  }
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
    asked: { focusMode: c.focusMode || null, whiteBalanceMode: c.whiteBalanceMode || null,
      colorTemperature: c.colorTemperature || null },
    rejected: rep.slice(),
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
    probe: p.probe || null,
    exposureLockedT: p.exposureLockedT === undefined ? null : rnd(p.exposureLockedT, 3),
    aeTarget: p.aeTarget,
  };
  const probeFailed = p.probeState === 'failed';
  const item = addResult(r, `${SEQ_INFO[p.seq].long} – ${passTitle(p.seq, p.kind)}${probeFailed ? ' (setup check failed)' : ''}`, warn);
  // save right away, whatever happened: every recording can be useful
  if (item) { try { downloadItem(item); } catch (e) { console.warn('auto download failed', e); } }
  if (reason === 'complete' || reason === 'stopped by user') {
    if (p.aeResult && p.aeResult.ok && !probeFailed) doneKeys.add(p.seq + '-' + p.kind);
    setStatus(`${passLabel(p.seq, p.kind, p.n, p.of)} saved. Share or download it below.`, 'ok');
    setDetail(warn || '');
  }
}

// first sequence that does not have both passes yet
function nextSeq() {
  for (const seq of SEQ_ORDER) {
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
    browserBrave: isBrave(),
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
    exposureLockedT: nul(m.exposureLockedT),
    aeTarget: nul(m.aeTarget),
    probe: nul(m.probe),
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
  const item = { name, title, data, summary: bits.join(' · '), warn: warn || '', saved: false };
  results.push(item);
  renderResults();
  return item;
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
  setStatus('Point the camera at the white card, then tap the button of the run. The app sets up the camera by itself and records both passes.');
  showBrowserWarning();
}
