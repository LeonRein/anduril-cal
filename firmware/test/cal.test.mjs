// Tests for the Lume10 calibration firmware, running the real .elf in anduril-emu.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Lume10 } from '../../emu/src/boards/lume.js';

const ROOT = new URL('../../', import.meta.url);
const FW = readFileSync(new URL('build/out/anduril-cal.fireflies-lume10.elf', ROOT));
const SEQ = {
  aux: JSON.parse(readFileSync(new URL('sequences/aux.json', ROOT))),
  main: JSON.parse(readFileSync(new URL('sequences/main.json', ROOT))),
  mainlow: JSON.parse(readFileSync(new URL('sequences/mainlow.json', ROOT))),
};
const CLICKS = { aux: 1, main: 2, mainlow: 3 };
const TICK_HZ = 64;       // RTC PIT, 32768 Hz / 512
const DARK = 1, MAIN = 2, AUX = 3;
const IMAX_CODE = { 15: 0, 30: 1, 5: 2, 10: 3 };
const LED = { r: 1, g: 0, b: 2 };  // aw2016 LED index per color (hwdef AW_*_CH)
// highest allowed main output: path 3, 1.024 V, DAC 24
const MAX_UNITS = 24 / 1023 * 1024 * 132;

// ---- helpers ----

function boot(opts = {}) {
  const b = new Lume10(FW, { battery: 4.0, temperature: 25, ...opts });
  b.run(6);  // boot blink, voltage display, standby
  b.takeOutputs();
  return b;
}

function click(b, n = 1, holdLast = 0) {
  for (let i = 0; i < n; i++) {
    b.setButton(true);
    b.run(i === n - 1 && holdLast ? holdLast : 0.05);
    b.setButton(false);
    if (i < n - 1) b.run(0.08);
  }
}

const isCal = (st) => typeof st === 'string' && st.startsWith('cal_');

// watch every I/O write, in every state (this build has no way to the FET or
// the normal ramp): record anything above the limits, or the FET
function watch(b) {
  const w = { violations: [], maxUnits: 0, fetInCal: 0 };
  b.mcu.on('io', () => {
    const m = b.mainInfo;  // updated by the board's own io listener first
    if (m.fet) w.fetInCal++;
    if (m.enabled && m.path && m.dac) {
      const u = b.unitsFor(m.dac, m.vref, m.path);
      w.maxUnits = Math.max(w.maxUnits, u);
      if (u > MAX_UNITS * 1.0001) w.violations.push({ t: b.time, ...m });
      if (m.path === 3 && (m.vref !== 1024 || m.dac > 24)) w.violations.push({ t: b.time, ...m });
    }
  });
  return w;
}

function startRun(b, which) {
  click(b, CLICKS[which]);
  // wait for the click-complete event
  for (let i = 0; i < 40 && b.stateName() !== 'cal_run_state'; i++) b.run(0.025);
  assert.equal(b.stateName(), 'cal_run_state');
}

// Off mode, after the post-off voltage display (smooth_povd_state) it may show first
function waitOff(b, maxS = 8) {
  for (let t = 0; t < maxS && b.stateName() !== 'off_state'; t += 0.1) {
    assert.ok(['off_state', 'smooth_povd_state', 'cal_error_state'].includes(b.stateName()),
      `unexpected state ${b.stateName()}`);
    b.run(0.1);
  }
  assert.equal(b.stateName(), 'off_state');
}

function mainIsOff(b) {
  const m = b.mainInfo;
  return !m.fet && (!m.enabled || !m.dac || !m.path);
}

function auxPwm(b) {
  return [b.aw.reg[0x34 + LED.r], b.aw.reg[0x34 + LED.g], b.aw.reg[0x34 + LED.b]];
}

// aux LEDs dark: no current (the chip may be in standby with old PWM values)
function auxIsOff(b) {
  return b.aw.currents(b.time).every((mA) => mA < 1e-6);
}

// compare the outputs with what a timeline step says
function checkStep(b, st) {
  const m = b.mainInfo, reg = b.aw.reg;
  const where = `step ${st.index} (${st.block}/${st.tag})`;
  if (st.kind === DARK || (st.kind === AUX && st.pwm.every((x) => x === 0))) {
    assert.ok(mainIsOff(b), `${where}: main LED should be off`);
    assert.ok(auxIsOff(b), `${where}: aux should be off`);
  } else if (st.kind === MAIN) {
    assert.ok(m.enabled && !m.fet, `${where}: buck on, FET off`);
    assert.equal(m.path, st.path, `${where}: path`);
    assert.equal(m.dac, st.dac, `${where}: DAC`);
    assert.equal(m.vref, st.vref ? 2500 : 1024, `${where}: vref`);
    assert.ok(auxIsOff(b), `${where}: aux should be off`);
  } else if (st.kind === AUX) {
    assert.ok(mainIsOff(b), `${where}: main LED should be off`);
    assert.equal(reg[0x04] & 3, IMAX_CODE[st.imax], `${where}: IMAX`);
    assert.equal(reg[0x30], st.linear ? 0x0f : 0x07, `${where}: LCTR`);
    const cols = ['r', 'g', 'b'];
    cols.forEach((c, i) => {
      assert.equal(reg[0x31 + LED[c]] & 0x1f, st.cur[i], `${where}: CUR ${c}, manual mode`);
      assert.equal(reg[0x34 + LED[c]], st.pwm[i], `${where}: PWM ${c}`);
    });
  } else {
    assert.fail(`${where}: unknown kind ${st.kind}`);
  }
}

// play a whole sequence, checking every step in the middle of its time
function playAndCheck(b, which) {
  const steps = SEQ[which].steps;
  const seen = new Set();
  const t0 = b.time;
  while (b.stateName() === 'cal_run_state') {
    b.run(1 / TICK_HZ);
    const i = b.readVar('cal_index', 2);
    const left = b.readVar('cal_ticks_left');
    const started = b.readVar('cal_started');
    if (i === undefined || left === undefined || started === undefined) assert.fail('cal_* symbols missing');
    if (!started) {
      assert.ok(mainIsOff(b), 'everything off while waiting for fresh readings');
      continue;
    }
    if (i < steps.length && left >= 2 && left <= steps[i].ticks - 1) {
      checkStep(b, steps[i]);
      seen.add(i);
    }
  }
  return { seen, duration: b.time - t0 };
}

// ---- the calibration firmware does nothing else ----

test('boots to Off and stays dark', () => {
  const b = boot();
  assert.equal(b.stateName(), 'off_state');
  b.run(5);
  assert.equal(b.stateName(), 'off_state');
  assert.ok(mainIsOff(b));
  const aux = b.takeOutputs().auxMilliamps;
  assert.ok(aux.every((mA) => mA < 0.001), `aux off in Off mode, got ${aux}`);
});

test('every other click count and every hold leaves the light dark', () => {
  const b = boot();
  let mainOn = 0;
  b.mcu.on('io', () => { if (!mainIsOff(b)) mainOn++; });
  for (let n = 1; n <= 15; n++) {
    for (const hold of [0, 1.2]) {
      if (!hold && n <= 3) continue;  // these start a run
      click(b, n, hold);
      b.run(1.5);
      assert.equal(b.stateName(), 'off_state', `${n}${hold ? 'H' : 'C'}`);
      assert.equal(mainOn, 0, `main LED came on after ${n}${hold ? 'H' : 'C'}`);
      assert.equal(b.readVar('actual_level'), 0);
      assert.ok(auxIsOff(b), `aux came on after ${n}${hold ? 'H' : 'C'}`);
    }
  }
});

test('a run can be started again after the first one', () => {
  const b = boot();
  startRun(b, 'aux');
  click(b); b.run(1);
  waitOff(b);
  startRun(b, 'main');
  click(b); b.run(1);
  waitOff(b);
  assert.ok(mainIsOff(b));
});

// ---- full sequences ----

for (const which of ['aux', 'main', 'mainlow']) {
  test(`${which} sequence: every step has the right outputs, limits hold, ends in Off`, () => {
    const b = boot();
    const w = watch(b);
    startRun(b, which);
    const { seen, duration } = playAndCheck(b, which);
    const steps = SEQ[which].steps;
    const missing = steps.map((s) => s.index).filter((i) => !seen.has(i));
    assert.deepEqual(missing, [], 'every step was checked');
    const expected = (SEQ[which].start_wait_ticks + SEQ[which].total_ticks) / TICK_HZ;
    assert.ok(Math.abs(duration - expected) < 0.01 * expected + 0.1,
      `duration ${duration.toFixed(2)} s, expected ${expected.toFixed(2)} s`);
    waitOff(b);
    assert.ok(mainIsOff(b));
    assert.deepEqual(w.violations, []);
    assert.equal(w.fetInCal, 0);
    if (which === 'main') assert.ok(w.maxUnits > 0.9 * MAX_UNITS, 'reaches about the limit');
  });
}

// ---- stopping ----

const POINTS = [0.03, 0.2, 0.45, 0.7, 0.95];

for (const which of ['aux', 'main', 'mainlow']) {
  for (const f of POINTS) {
    test(`${which}: a button press at ${f * 100}% stops everything and does not turn on`, () => {
      const b = boot();
      const w = watch(b);
      startRun(b, which);
      b.run(f * SEQ[which].total_ticks / TICK_HZ);
      assert.equal(b.stateName(), 'cal_run_state');
      b.setButton(true);
      const t0 = b.time;
      while (b.stateName() === 'cal_run_state' && b.time - t0 < 0.5) b.run(0.005);
      const dt = b.time - t0;
      assert.ok(dt <= 0.1, `left the run ${(dt * 1000).toFixed(0)} ms after the press`);
      assert.ok(mainIsOff(b), 'main LED off');
      assert.ok(auxIsOff(b), 'aux off');
      b.run(0.1);
      b.setButton(false);
      b.run(1.5);
      waitOff(b);
      assert.equal(b.readVar('actual_level'), 0, 'the click did not turn the light on');
      assert.ok(mainIsOff(b));
      assert.deepEqual(w.violations, []);
      assert.equal(w.fetInCal, 0);
    });

    test(`${which}: overheating at ${f * 100}% stops the run`, () => {
      const b = boot();
      startRun(b, which);
      b.run(f * SEQ[which].total_ticks / TICK_HZ);
      b.setTemperature(60);
      let t = 0;
      while (b.stateName() === 'cal_run_state' && t < 20) { b.run(0.05); t += 0.05; }
      assert.ok(t < 20, 'stopped');
      assert.ok(t <= 10, `stopped ${t.toFixed(2)} s after the temperature rise`);
      assert.ok(mainIsOff(b));
      b.run(4);  // after the error blinks
      assert.ok(auxIsOff(b), 'aux off after the error blinks');
      waitOff(b);
    });

    test(`${which}: a low battery at ${f * 100}% stops the run`, () => {
      const b = boot();
      startRun(b, which);
      b.run(f * SEQ[which].total_ticks / TICK_HZ);
      b.setBattery(2.8);
      let t = 0;
      while (b.stateName() === 'cal_run_state' && t < 30) { b.run(0.05); t += 0.05; }
      // Anduril low-passes the voltage reading; with only the aux LEDs on it
      // falls ~0.08 V/s, so a sudden 4.0 -> 2.8 V drop takes ~14 s to stop the
      // run (aux current is a few mA, so this is harmless)
      const limit = which === 'main' ? 10 : 20;
      assert.ok(t <= limit, `stopped ${t.toFixed(2)} s after the voltage drop`);
      assert.ok(mainIsOff(b));
      waitOff(b);
    });
  }
}

test('does not start on a low battery', () => {
  const b = boot({ battery: 3.2 });
  const w = watch(b);
  click(b, 2);
  b.run(3);  // the firmware waits 2 s for fresh readings, then refuses
  assert.notEqual(b.stateName(), 'cal_run_state');
  assert.equal(w.maxUnits, 0, 'main LED never turned on');
  waitOff(b);
});

test('does not start when warm (40 C)', () => {
  const b = boot({ temperature: 42 });
  const w = watch(b);
  click(b, 2);
  b.run(3);  // the firmware waits 2 s for fresh readings, then refuses
  assert.notEqual(b.stateName(), 'cal_run_state');
  assert.equal(w.maxUnits, 0, 'main LED never turned on');
  waitOff(b);
});

// Anduril reads the MCU temperature about 2 C low (it subtracts 275 instead of
// 273, and truncates), so the 40 C start limit trips at about 42 C
test('starts when cool (38 C), refuses when warm (43 C)', () => {
  for (const [temp, starts] of [[38, true], [43, false]]) {
    const b = boot({ temperature: temp });
    click(b, 1);
    b.run(3.5);
    assert.equal(b.stateName() === 'cal_run_state', starts, `${temp} C`);
  }
});

test('holding the button at power-on does not do a factory reset (no ramp, no FET)', () => {
  const b = new Lume10(FW, { battery: 4.0, temperature: 25 });
  const w = watch(b);
  b.setButton(true);
  b.run(6);
  b.setButton(false);
  b.run(4);
  assert.equal(w.fetInCal, 0, 'FET never on');
  assert.deepEqual(w.violations, []);
  // only the power-on blink, at a low level
  assert.ok(w.maxUnits < MAX_UNITS / 4, `max output ${w.maxUnits.toFixed(0)} units`);
  waitOff(b);
  assert.ok(mainIsOff(b) && auxIsOff(b));
});

test('settings saved by other firmware are ignored (no autolock, aux stays off)', () => {
  // EEPROM with the Anduril marker and every setting byte non-zero
  // (would mean e.g. autolock after 1 minute, aux on in Off mode)
  const eeprom = new Uint8Array(256).fill(0x01);
  eeprom[0] = 0xa5;
  const b = new Lume10(FW, { battery: 4.0, temperature: 25, eeprom });
  const w = watch(b);
  b.run(6);
  b.run(150);  // well past any autolock time
  assert.equal(b.stateName(), 'off_state');
  assert.ok(auxIsOff(b), 'aux off in Off mode');
  click(b, 4); b.run(1.5);  // would unlock / lock
  click(b, 5); b.run(1.5);
  assert.equal(b.stateName(), 'off_state');
  assert.equal(w.fetInCal, 0);
  assert.ok(mainIsOff(b));
  startRun(b, 'aux');
});
