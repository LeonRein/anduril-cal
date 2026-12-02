'use strict';

// anduril-cal recorder: fixed camera exposure, mean brightness of a region per frame.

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
  if (p === 'exposureTime') return (v / 10).toFixed(1) + ' ms';  // unit: 100 µs
  if (p === 'focusDistance') return v ? (1 / v).toFixed(2) + ' m' : '∞';  // diopters
  return String(v);
}
// manual value properties and the mode they need
const NEEDS_MODE = {
  exposureTime: ['exposureMode', 'manual'],
  iso: ['exposureMode', 'manual'],
  focusDistance: ['focusMode', 'manual'],
  colorTemperature: ['whiteBalanceMode', 'manual'],
};

const WORK = 128;  // region is scaled to WORK x WORK pixels before averaging
const work = document.createElement('canvas');
work.width = work.height = WORK;
const workCtx = work.getContext('2d', { willReadFrequently: true });

let stream = null;
let track = null;
let caps = {};
let wakeLock = null;
let recording = null;    // { samples, events, ... } while recording
let lastRecording = null;
const live = [];         // recent samples for graph and readout
const LIVE_SECONDS = 10;

function setStatus(text, rec = false) {
  $('status').textContent = text;
  $('status').classList.toggle('rec', rec);
}

function fail(err) {
  console.error(err);
  setStatus('error: ' + (err && err.message ? err.message : err));
}

// ---------- camera ----------

async function listCameras() {
  const devices = await navigator.mediaDevices.enumerateDevices();
  const sel = $('camSelect');
  const current = sel.value;
  sel.innerHTML = '';
  for (const d of devices.filter((d) => d.kind === 'videoinput')) {
    const o = document.createElement('option');
    o.value = d.deviceId;
    o.textContent = d.label || ('camera ' + (sel.length + 1));
    sel.appendChild(o);
  }
  if (current) sel.value = current;
}

async function startCamera() {
  stopCamera();
  const deviceId = $('camSelect').value;
  const video_c = {
    width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 },
  };
  if (deviceId) video_c.deviceId = { exact: deviceId };
  else video_c.facingMode = { ideal: 'environment' };

  stream = await navigator.mediaDevices.getUserMedia({ video: video_c, audio: false });
  track = stream.getVideoTracks()[0];
  video.srcObject = stream;
  await video.play();
  await listCameras();
  if (!deviceId) $('camSelect').value = track.getSettings().deviceId || '';

  caps = track.getCapabilities ? track.getCapabilities() : {};
  buildSettingRows();
  showCaps();
  for (const id of ['camSettings', 'roiSettings', 'recSettings']) $(id).disabled = false;
  $('btnStart').textContent = 'Restart camera';
  setStatus('camera on');
  requestWakeLock();
  startFrameLoop();
}

function stopCamera() {
  if (stream) for (const t of stream.getTracks()) t.stop();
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
  if (document.visibilityState === 'visible' && stream) requestWakeLock();
});

// ---------- settings UI ----------

function buildSettingRows() {
  const box = $('settingRows');
  box.innerHTML = '';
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
      const range = document.createElement('input');
      range.type = 'range';
      const num = document.createElement('input');
      num.type = 'number';
      num.id = 'set_' + p;
      const out = document.createElement('span');
      out.id = 'out_' + p;
      out.className = 'out';
      for (const el of [range, num]) {
        el.min = cap.min;
        el.max = cap.max;
        el.step = cap.step || 'any';
        el.value = settings[p] !== undefined ? settings[p] : cap.min;
      }
      range.id = 'rng_' + p;
      out.textContent = formatValue(p, Number(num.value));
      // changes apply right away (debounced while dragging)
      const changed = (v) => {
        out.textContent = formatValue(p, Number(v));
        applyOneSoon(p, Number(v));
      };
      range.addEventListener('input', () => { num.value = range.value; changed(range.value); });
      num.addEventListener('change', () => { range.value = num.value; changed(num.value); });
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

function readSettingRows() {
  const c = {};
  for (const p of PROPS) {
    const el = $('set_' + p);
    if (!el) continue;
    c[p] = Array.isArray(caps[p]) ? el.value : Number(el.value);
  }
  return c;
}

async function applySettings(c) {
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
  for (const p of PROPS) {
    if (s[p] === undefined) continue;
    const el = $('set_' + p);
    if (el) el.value = s[p];
    if ($('rng_' + p)) $('rng_' + p).value = s[p];
    if ($('out_' + p)) $('out_' + p).textContent = formatValue(p, s[p]);
  }
  showCaps();
  if (recording) recording.events.push({ t: performance.now(), settings: pickSettings(s) });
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
  const el = $('set_exposureTime');
  if (el) el.value = v;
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
    live.push(s);
    while (live.length && t - live[0].t > LIVE_SECONDS * 1000) live.shift();
    if (recording) recording.samples.push(s);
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
  for (const s of live) for (const v of [s.r, s.g, s.b]) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  const pad = Math.max(1, (hi - lo) * 0.1);
  lo -= pad; hi += pad;
  const t0 = live[live.length - 1].t - LIVE_SECONDS * 1000;
  const X = (t) => (t - t0) / (LIVE_SECONDS * 1000) * w;
  const Y = (v) => h - (v - lo) / (hi - lo) * h;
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
  if (recording) {
    const secs = ((s.t - recording.samples[0].t) / 1000) || 0;
    $('recInfo').textContent = `${recording.samples.length} frames, ${secs.toFixed(0)} s`;
  }
}

// ---------- recording ----------

function toggleRecording() {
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
    $('btnExport').disabled = true;
    setStatus('recording', true);
  } else {
    const r = recording;
    recording = null;
    r.settingsEnd = pickSettings(track.getSettings());
    lastRecording = r;
    $('btnRec').textContent = 'Start recording';
    $('btnRec').classList.remove('on');
    $('btnExport').disabled = r.samples.length === 0;
    setStatus('camera on');
    const secs = r.samples.length ? (r.samples[r.samples.length - 1].t - r.samples[0].t) / 1000 : 0;
    $('recInfo').textContent = `Recorded ${r.samples.length} frames, ${secs.toFixed(1)} s. Export it before recording again.`;
  }
}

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
  return {
    format: 'anduril-cal-recording',
    version: 1,
    label: r.label,
    startedAt: r.startedAt,
    userAgent: navigator.userAgent,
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

async function exportRecording() {
  if (!lastRecording) return;
  const data = JSON.stringify(buildExport(lastRecording));
  const stamp = lastRecording.startedAt.replace(/[:.]/g, '-');
  const name = `${lastRecording.label || 'recording'}_${stamp}.json`;
  const file = new File([data], name, { type: 'application/json' });
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    try {
      await navigator.share({ files: [file], title: name });
      return;
    } catch (e) {
      if (e.name === 'AbortError') return;
      // fall through to download
    }
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(file);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

// ---------- wiring ----------

$('btnStart').addEventListener('click', () => startCamera().catch(fail));
$('camSelect').addEventListener('change', () => { if (stream) startCamera().catch(fail); });
$('btnApply').addEventListener('click', () => applySettings(readSettingRows()).catch(fail));
$('btnLock').addEventListener('click', () => lockCurrent().catch(fail));
$('preset').addEventListener('change', () => onPreset().catch(fail));
$('roiSize').addEventListener('input', () => { $('roiSizeV').textContent = $('roiSize').value + ' %'; });
$('btnRec').addEventListener('click', toggleRecording);
$('btnExport').addEventListener('click', () => exportRecording().catch(fail));
$('btnCopyCaps').addEventListener('click', () => navigator.clipboard.writeText($('caps').textContent).catch(fail));

if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
  setStatus('no camera access: needs HTTPS (or localhost) and a recent Chrome');
  $('btnStart').disabled = true;
}
