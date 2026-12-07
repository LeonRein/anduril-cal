// Shared helpers for the Lume10 calibration firmware tests (anduril-emu).
// usage: firmware/build.sh && node --test firmware/test/
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Lume10 } from '../../emu/src/boards/lume.js';

const ROOT = new URL('../../', import.meta.url);
export const FW = readFileSync(new URL('build/out/anduril-cal.fireflies-lume10.elf', ROOT));
const readJson = (path) => JSON.parse(readFileSync(new URL(path, ROOT)));
export const INDEX = readJson('runs/index.json');
export const RUNS = INDEX.runs.map((r) => readJson(`runs/${r.file}`));
export const NUM_RUNS = RUNS.length;
export const TICK_HZ = 64;       // RTC PIT, 32768 Hz / 512
export const END = 0, DARK = 1, MAIN = 2, AUX = 3, LEVEL = 4, WAIT = 5, RAMP = 6, REPEAT = 7, AUX1 = 8;
export const PARAM_BYTES = [0, 0, 3, 6, 2, 0, 3, 3, 3];
export const IMAX_CODE = { 15: 0, 30: 1, 5: 2, 10: 3 };
const LED = { r: 1, g: 0, b: 2 };  // aw2016 LED index per color (hwdef AW_*_CH)
// highest allowed main output: path 3, 1.024 V, DAC 24 (between ramp levels 53 and 54)
export const MAX_PATH3_DAC = 24;
export const MAX_UNITS = MAX_PATH3_DAC / 1023 * 1024 * 132;
export const MAX_LEVEL = 53;
// aux LED current limits (mA, at PWM 255): the most the light's own firmware uses (cal-mode.c)
export const AUX_MAX_MA = { r: 30, g: 12, b: 10 };
const IMAX_MA = { 0: 15, 1: 30, 2: 5, 3: 10 };  // GCR2.IMAX code -> mA
// limit states shorter than this are the intermediate states of one change
// (hwdef set_level_udrf(): DAC, Vref, then the power path pins one by one)
export const MAX_TRANSIENT_S = 20e-6;
export const WAIT_MAX_S = 10 * 60;

// ---- the expanded run (what the light plays, step by step) ----

// one entry per step of the firmware (= cal_index): per section [WAIT], the
// aim period (ref light, steady, aim_ticks), the header (from protocol +
// header.bits + ref), the timeline, the trailer
function expandRun(run) {
  const P = run.protocol, out = [];
  run.sections.forEach((sec, si) => {
    const push = (st, part) => out.push({ ...st, section: si, part });
    const dark = (ticks, part) => push({ kind: DARK, ticks, tag: part, block: part }, part);
    const ref = (ticks) => push({ ...sec.ref, ticks, tag: 'header', block: 'header' }, 'header');
    if (sec.wait_before) push({ kind: WAIT, ticks: 1, tag: 'wait', block: 'wait' }, 'wait');
    // aim: the ref light, steady, in pieces of <= 255 ticks
    assert.ok(Number.isInteger(sec.aim_ticks) && sec.aim_ticks >= 0, `${run.name}/${sec.name}: aim_ticks`);
    for (let aim = sec.aim_ticks; aim > 0; aim -= 255) {
      push({ ...sec.ref, ticks: Math.min(255, aim), tag: 'aim', block: 'aim' }, 'aim');
    }
    const h0 = out.length;
    dark(P.lead_dark, 'header');
    ref(P.start_on);
    dark(P.start_dark, 'header');
    for (const bit of sec.header.bits) {
      ref(bit ? P.bit1_on : P.bit0_on);
      dark(P.bit_dark, 'header');
    }
    dark(P.tail_dark, 'header');
    const headerTicks = out.slice(h0).reduce((a, s) => a + s.ticks, 0);
    assert.equal(headerTicks, sec.header.ticks, `${run.name}/${sec.name}: header ticks`);
    for (const st of sec.timeline.steps) push(st, 'timeline');
    // the trailer: dark until the next section's aim period / header
    // (start_tick, the setup window, comes after both)
    const nx = run.sections[si + 1];
    const next = nx ? nx.start_tick - nx.header.ticks - nx.aim_ticks : run.total_ticks;
    assert.ok(si > 0 || sec.start_tick === sec.aim_ticks + sec.header.ticks, `${run.name}: first section start`);
    let trailer = next - (sec.start_tick + sec.timeline.total_ticks);
    assert.ok(trailer > 0, `${run.name}/${sec.name}: trailer`);
    while (trailer > 0) {
      const t = Math.min(255, trailer);
      dark(t, 'trailer');
      trailer -= t;
    }
  });
  out.run = run;
  return out;
}
export const STEPS = RUNS.map(expandRun);

// a firmware image to read tables from
const REF_BOARD = new Lume10(FW, { battery: 4.0, temperature: 25 });
// a flash object: in program space, or in the data space mapping (0x8000..)
export function flashBytes(b, name) {
  const s = b.flashSyms.get(name);
  assert.ok(s, `${name} in the firmware`);
  const a = s.addr >= 0x8000 ? s.addr - 0x8000 : s.addr;
  return { addr: a, bytes: b.mcu.flash.slice(a, a + s.size) };
}

// the firmware's own ramp tables: level (1-based) -> { path, vref (mV), dac }
export const RAMP_TABLE = (() => {
  const p1 = flashBytes(REF_BOARD, 'pwm1_levels').bytes, p2 = flashBytes(REF_BOARD, 'pwm2_levels').bytes;
  const mv = { 0: 1024, 3: 2500 };
  const out = {};
  for (let lv = 1; lv <= 150; lv++) {
    out[lv] = {
      path: lv >= 51 ? 3 : lv >= 6 ? 2 : 1,  // LED_PATH2/3_PIN_LEVEL_MIN
      vref: mv[p2[lv - 1] & 7],
      dac: p1[2 * (lv - 1)] | (p1[2 * (lv - 1) + 1] << 8),
    };
  }
  return out;
})();

// kick methods, from the firmware (cal_kicks: DAC factor in quarters,
// duration in 4 ms units), as { method number: { factor, ms } }
export const KICKS = (() => {
  const k = flashBytes(REF_BOARD, 'cal_kicks').bytes;
  const out = {};
  for (let i = 0; i < k.length / 2; i++) out[3 + i] = { factor: k[2 * i] / 4, ms: k[2 * i + 1] * 4 };
  return out;
})();
// method number of a step (run files give names)
const methodNo = (run, m) => (typeof m === 'number' ? m : run.methods[m]);
export const isKick = (run, st) => methodNo(run, st.method) in KICKS;
// the kick of a LEVEL step (if its path goes up): DAC and duration, or null
export function kickFor(run, st) {
  if (!isKick(run, st)) return null;
  const k = KICKS[methodNo(run, st.method)];
  const dac = Math.min(Math.floor(st.dac * k.factor), st.path === 3 ? MAX_PATH3_DAC : 1023);
  return dac > st.dac ? { dac, ms: k.ms, method: st.method } : null;
}

// step table bytes as they are in the firmware
export function tableBytes(b, run) {
  return flashBytes(b, `cal_run${run.run}`).bytes;
}

// expand a step table like the firmware does (RAMP: one step per level,
// REPEAT: replay, AUX1: the AUX step it stands for); every step as
// [kind, ticks, ...params]
export function expandTable(bytes) {
  const out = [];
  let pos = 0, rep = null;
  for (let guard = 0; guard < 1e6; guard++) {
    const kind = bytes[pos], ticks = bytes[pos + 1];
    assert.ok(kind < PARAM_BYTES.length, `kind ${kind} at ${pos}`);
    if (kind === END) return out;
    const p = Array.from(bytes.slice(pos + 2, pos + 2 + PARAM_BYTES[kind]));
    if (kind === REPEAT) {
      if (!rep || rep.pos !== pos) {
        assert.equal(rep, null, 'no nested repeats');
        rep = { pos, left: p[0] };
      }
      if (rep.left) {
        rep.left--;
        pos -= p[1] | (p[2] << 8);
      } else {
        rep = null;
        pos += 5;
      }
      continue;
    }
    if (kind === RAMP) {
      const dir = p[1] >= p[0] ? 1 : -1;
      for (let lv = p[0]; lv !== p[1] + dir; lv += dir) out.push([LEVEL, ticks, lv, p[2]]);
    } else if (kind === WAIT) {
      out.push([WAIT, 0]);
    } else if (kind === MAIN) {
      out.push([MAIN, ticks, p[0] & 15, p[0] >> 4, p[1] | (p[2] << 8)]);
    } else if (kind === AUX1) {
      const led = p[1] >> 4, cur = [0, 0, 0], pwm = [0, 0, 0];
      assert.ok(led <= 2, `AUX1 LED ${led} at ${pos}`);
      cur[led] = p[1] & 15;
      pwm[led] = p[2];
      out.push([AUX, ticks, p[0], (cur[0] << 4) | cur[1], cur[2], ...pwm]);
    } else {
      out.push([kind, ticks, ...p]);
    }
    pos += 2 + PARAM_BYTES[kind];
  }
  assert.fail('table does not end');
}

// a run file step in the same form as expandTable()
export function stepTuple(run, st) {
  switch (st.kind) {
    case WAIT: return [WAIT, 0];
    case DARK: return [DARK, st.ticks];
    case MAIN: return [MAIN, st.ticks, st.path, st.vref, st.dac];
    case LEVEL: return [LEVEL, st.ticks, st.level, run.methods[st.method]];
    case AUX: {
      const [r, g, b] = st.cur;
      return [AUX, st.ticks, (st.linear ? 0x80 : 0) | IMAX_CODE[st.imax], (r << 4) | g, b, ...st.pwm];
    }
  }
  assert.fail(`unknown kind ${st.kind}`);
}

// ---- the light ----

export function newBoard(opts = {}) {
  return new Lume10(FW, { battery: 4.0, temperature: 25, ...opts });
}

export function boot(opts = {}) {
  const b = newBoard(opts);
  b.run(6);  // boot blink, voltage display, standby
  b.takeOutputs();
  return b;
}

export function click(b, n = 1, holdLast = 0) {
  for (let i = 0; i < n; i++) {
    b.setButton(true);
    b.run(i === n - 1 && holdLast ? holdLast : 0.05);
    b.setButton(false);
    if (i < n - 1) b.run(0.08);
  }
}

export function mainIsOff(b) {
  const m = b.mainInfo;
  return !m.fet && (!m.enabled || !m.dac || !m.path);
}

// aux LEDs dark: no current (the chip may be in standby with old PWM values)
export function auxIsOff(b) {
  return b.aw.currents(b.time).every((mA) => mA < 1e-6);
}

function auxMilliamps(b) {
  const cur = b.aw.currents(b.time);
  return { r: cur[LED.r], g: cur[LED.g], b: cur[LED.b] };
}

// Watch every I/O and pin change, in every state (this build has no way to
// the FET or the normal ramp).  A state above the limits that ends within
// MAX_TRANSIENT_S is a transient (the intermediate states of one change, as
// in hwdef set_level_udrf()); anything longer is a violation.  With `steps`
// (the expanded run, with .run), every transient must happen at a LEVEL step
// that uses hwdef set_level_udrf() (method anduril or a kick), and kicks are
// recorded: the DAC at factor x value (limited) on the new path.
export function watch(b, steps = null) {
  const run = steps ? steps.run : null;
  const w = { violations: [], transients: [], maxTransient: 0, maxUnits: 0, fetInCal: 0, kicks: new Set(), kickTimes: [] };
  let since = null, kickSince = null;
  const onChange = () => {
    const m = b.mainInfo;  // updated by the board's own listeners first
    if (m.fet) w.fetInCal++;
    const inRun = b.stateName() === 'cal_run_state' && b.readVar('cal_started');
    const index = inRun ? b.readVar('cal_index', 2) : -1;
    let bad = false;
    if (m.enabled && m.path && m.dac) {
      const u = b.unitsFor(m.dac, m.vref, m.path);
      bad = u > MAX_UNITS * 1.0001 || (m.path === 3 && (m.vref !== 1024 || m.dac > MAX_PATH3_DAC));
      if (!bad) w.maxUnits = Math.max(w.maxUnits, u);
    }
    if (bad && since === null) {
      since = { t: b.time, index, ...m };
    } else if (!bad && since !== null) {
      const dt = b.time - since.t;
      if (dt < MAX_TRANSIENT_S) {
        w.transients.push({ ...since, dt });
        w.maxTransient = Math.max(w.maxTransient, dt);
      } else {
        w.violations.push({ ...since, dt });
      }
      since = null;
    }
    let kicking = false;
    if (steps && index >= 0 && steps[index]?.kind === LEVEL) {
      const st = steps[index], k = kickFor(run, st);
      kicking = k !== null && m.enabled && m.path === st.path && m.dac === k.dac;
    }
    if (kicking && kickSince === null) kickSince = { t: b.time, index };
    else if (!kicking && kickSince !== null) {
      const dt = b.time - kickSince.t;
      // (a state from the step before can match for a moment)
      if (dt > 1e-3) {
        w.kicks.add(kickSince.index);
        w.kickTimes.push({ dt, ...kickFor(run, steps[kickSince.index]), index: kickSince.index });
      }
      kickSince = null;
    }
  };
  b.mcu.on('io', onChange);
  b.mcu.on('pins', onChange);
  // check everything seen so far
  w.check = () => {
    if (since !== null && b.time - since.t >= MAX_TRANSIENT_S) {
      w.violations.push({ ...since, dt: b.time - since.t, open: true });
      since = null;
    }
    assert.deepEqual(w.violations, [], 'no state above the limits (except transients)');
    assert.equal(w.fetInCal, 0, 'FET never on');
    assert.ok(w.maxTransient < MAX_TRANSIENT_S, `longest transient ${w.maxTransient * 1e6} us`);
    for (const tr of w.transients) {
      const st = steps && tr.index >= 0 ? steps[tr.index] : null;
      assert.ok(st && st.kind === LEVEL && (methodNo(run, st.method) === 0 || isKick(run, st)),
        `transient at ${tr.t.toFixed(6)} s (path ${tr.path}, DAC ${tr.dac}, Vref ${tr.vref}) ` +
        `is not at a LEVEL step switched by hwdef set_level_udrf() (step ${tr.index})`);
    }
  };
  // every kick step onto a higher path kicked (DAC x factor, limited) for its
  // time, and no other step did
  w.checkKicks = () => {
    const methods = new Set();
    steps.forEach((st, i) => {
      if (st.kind !== LEVEL || !isKick(run, st)) return;
      const prev = steps[i - 1];
      const prevPath = prev && (prev.kind === MAIN || prev.kind === LEVEL) ? prev.path : 1;
      if (st.path > prevPath && kickFor(run, st)) {
        assert.ok(w.kicks.has(i), `step ${i}: kick (method ${st.method}) to level ${st.level}`);
        methods.add(methodNo(run, st.method));
      } else {
        assert.ok(!w.kicks.has(i), `step ${i}: no kick to level ${st.level}`);
      }
    });
    for (const k of w.kickTimes) {
      assert.ok(Math.abs(k.dt * 1e3 - k.ms) < 1.5,
        `step ${k.index}: kick (method ${k.method}) lasted ${(k.dt * 1e3).toFixed(2)} ms, not ${k.ms}`);
    }
    return methods;
  };
  return w;
}

export function startRun(b, run) {
  click(b, run);
  // wait for the click-complete event
  for (let i = 0; i < 40 && b.stateName() !== 'cal_run_state'; i++) b.run(0.025);
  assert.equal(b.stateName(), 'cal_run_state');
}

// Off mode, after the post-off voltage display (smooth_povd_state) it may show first
export function waitOff(b, maxS = 8) {
  for (let t = 0; t < maxS && b.stateName() !== 'off_state'; t += 0.1) {
    assert.ok(['off_state', 'smooth_povd_state', 'cal_error_state'].includes(b.stateName()),
      `unexpected state ${b.stateName()}`);
    b.run(0.1);
  }
  assert.equal(b.stateName(), 'off_state');
}

export const waiting = (b) => b.stateName() === 'cal_run_state' && b.readVar('cal_waiting') === 1;

// answer a WAIT step with 1C
export function answerWait(b) {
  b.run(0.3);
  click(b, 1);
  for (let t = 0; t < 2 && waiting(b); t += 0.01) b.run(0.01);
  assert.ok(!waiting(b), '1C ends the WAIT step');
}

// the current step, -1 before the first one
export const stepIndex = (b) => (b.readVar('cal_started') === 1 ? b.readVar('cal_index', 2) : -1);

// play up to step i (answering WAIT steps with 1C), then `frac` into its time
export function goToStep(b, steps, i, frac = 0.5) {
  for (let t = 0; t < 1500 && stepIndex(b) < i; t += 0.02) {
    assert.equal(b.stateName(), 'cal_run_state', `playing towards step ${i}`);
    if (waiting(b) && stepIndex(b) < i) answerWait(b);
    else b.run(0.02);
  }
  assert.equal(stepIndex(b), i, `at step ${i}`);
  if (steps[i].kind !== WAIT) b.run(frac * steps[i].ticks / TICK_HZ);
  assert.equal(stepIndex(b), i, `still at step ${i}`);
}

// run until the first WAIT step of a run
export function untilWait(b, steps) {
  const i = steps.findIndex((s) => s.kind === WAIT);
  assert.ok(i >= 0, 'the run has a WAIT step');
  goToStep(b, steps, i);
  b.run(0.05);
  assert.ok(waiting(b), 'reached the WAIT step');
}

// compare the outputs with what a step says
export function checkStep(b, st, where) {
  const m = b.mainInfo, reg = b.aw.reg;
  if (st.kind === DARK || (st.kind === AUX && st.pwm.every((x) => x === 0))) {
    assert.ok(mainIsOff(b), `${where}: main LED should be off`);
    assert.ok(auxIsOff(b), `${where}: aux should be off`);
  } else if (st.kind === MAIN || st.kind === LEVEL) {
    assert.ok(m.enabled && !m.fet, `${where}: buck on, FET off`);
    assert.equal(m.path, st.path, `${where}: path`);
    assert.equal(m.dac, st.dac, `${where}: DAC`);
    assert.equal(m.vref, st.vref ? 2500 : 1024, `${where}: vref`);
    assert.ok(auxIsOff(b), `${where}: aux should be off`);
  } else if (st.kind === AUX) {
    assert.ok(mainIsOff(b), `${where}: main LED should be off`);
    assert.equal(reg[0x04] & 3, IMAX_CODE[st.imax], `${where}: IMAX`);
    assert.equal(reg[0x30], st.linear ? 0x0f : 0x07, `${where}: LCTR`);
    ['r', 'g', 'b'].forEach((c, i) => {
      assert.equal(reg[0x31 + LED[c]] & 0x1f, st.cur[i], `${where}: CUR ${c}, manual mode`);
      assert.equal(reg[0x34 + LED[c]], st.pwm[i], `${where}: PWM ${c}`);
      // a lit LED's current (range x CUR / 15) stays within its limit
      const ma = IMAX_MA[reg[0x04] & 3] * (reg[0x31 + LED[c]] & 0x0f) / 15;
      if (reg[0x34 + LED[c]]) assert.ok(ma <= AUX_MAX_MA[c] + 1e-9, `${where}: ${c} at ${ma} mA`);
    });
  } else {
    assert.fail(`${where}: unknown kind ${st.kind}`);
  }
}

// WAIT step: main LED off, aux red blinks 0.25 s on / 0.75 s off; sampled
// for 2 s, then answered with 1C
function checkWait(b, where) {
  let on = 0, n = 0;
  for (let t = 0; t < 2; t += 1 / 128) {
    b.run(1 / 128);
    assert.ok(waiting(b), `${where}: still waiting`);
    assert.ok(mainIsOff(b), `${where}: main LED off`);
    const a = auxMilliamps(b);
    assert.ok(a.g < 1e-6 && a.b < 1e-6, `${where}: only red`);
    assert.ok(a.r < 2, `${where}: red at a low current (${a.r} mA)`);
    if (a.r > 0.1) on++;
    n++;
  }
  assert.ok(Math.abs(on / n - 0.25) < 0.03, `${where}: red on ${(100 * on / n).toFixed(0)}% of the time`);
  click(b, 1);
}

// Play a whole run (already started).  The start of every step is taken from
// the first output change after cal_index changed (every step writes the
// outputs right away); every step is checked 3/4 into its time (after any
// kick, before the next).  `name(st)` describes a step for messages.
export function playAndCheck(b, steps, name) {
  const starts = new Map();
  let last = -1, active = true;
  const onChange = () => {
    if (!active || b.readVar('cal_started') !== 1) return;
    const i = b.readVar('cal_index', 2);
    if (i !== last) { starts.set(i, b.time); last = i; }
  };
  b.mcu.on('io', onChange);
  b.mcu.on('pins', onChange);

  const seen = new Set();
  const t0 = b.time;
  let waitTime = 0;
  while (b.stateName() === 'cal_run_state') {
    const i = last;
    if (i < 0) {
      b.run(1 / TICK_HZ);
      // (the first step may have started meanwhile)
      if (last < 0) assert.ok(mainIsOff(b) && auxIsOff(b), 'everything off while waiting for fresh readings');
      continue;
    }
    // after the last step: cal_index = number of steps, leaving the state
    assert.ok(i <= steps.length, `step ${i} is past the end of the run (${steps.length} steps)`);
    if (i === steps.length) { b.run(0.001); continue; }
    const st = steps[i], tS = starts.get(i);
    const where = `step ${i} (${name(st)})`;
    if (st.kind === WAIT) {
      b.runUntil(tS + 0.05);  // the step has started writing its outputs
      assert.equal(b.readVar('cal_waiting'), 1, `${where}: waiting`);
      checkWait(b, where);
      for (let t = 0; t < 2 && last === i; t += 0.005) b.run(0.005);
      assert.notEqual(last, i, `${where}: 1C goes on`);
      waitTime += starts.get(last) - tS;
      seen.add(i);
      continue;
    }
    if (!seen.has(i)) {
      const target = tS + 0.75 * st.ticks / TICK_HZ;
      if (b.time < target) b.runUntil(target);
      if (last === i) {
        const left = b.readVar('cal_ticks_left');
        assert.ok(left >= 1 && left <= st.ticks, `${where}: cal_ticks_left ${left} of ${st.ticks}`);
        checkStep(b, st, where);
        seen.add(i);
      }
      b.runUntil(Math.max(b.time, tS + st.ticks / TICK_HZ + 0.002));
    } else {
      b.run(0.001);
    }
  }
  active = false;
  const missing = steps.map((_, i) => i).filter((i) => !seen.has(i));
  assert.deepEqual(missing.slice(0, 20), [], `every step was checked (${missing.length} missing)`);
  return { duration: b.time - t0, waitTime };
}

// describe a run file step
export const runStepName = (run) => (st) => `${run.name} ${run.sections[st.section].name} ${st.part} ${st.block}/${st.tag}`;

// play a whole run from Off and check everything; returns the watch
export function playRun(t, k) {
  const run = RUNS[k], steps = STEPS[k];
  const b = boot();
  const w = watch(b, steps);
  startRun(b, run.run);
  const { duration, waitTime } = playAndCheck(b, steps, runStepName(run));
  const expected = (run.start_wait_ticks + run.total_ticks) / TICK_HZ;
  const played = duration - waitTime;
  assert.ok(Math.abs(played - expected) < 0.01 * expected + 0.1,
    `duration without waits ${played.toFixed(2)} s, expected ${expected.toFixed(2)} s`);
  waitOff(b);
  assert.ok(mainIsOff(b) && auxIsOff(b));
  w.check();
  w.checkKicks();
  t.diagnostic(`${steps.length} steps, ${played.toFixed(1)} s + ${waitTime.toFixed(1)} s waiting, ` +
    `${w.transients.length} transients (longest ${(w.maxTransient * 1e6).toFixed(2)} us), ` +
    `${w.kicks.size} kicks, max ${(100 * w.maxUnits / MAX_UNITS).toFixed(1)}% of the limit`);
  // the runs which go up to the limit reach it
  if (steps.some((s) => (s.kind === MAIN || s.kind === LEVEL) && s.path === 3 && s.dac >= 23)) {
    assert.ok(w.maxUnits > 0.9 * MAX_UNITS, 'reaches about the limit');
  }
  return w;
}
