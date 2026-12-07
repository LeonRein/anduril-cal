// Calibration firmware basics: the tables, Off mode, starting runs, start checks.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import {
  INDEX, RUNS, NUM_RUNS, STEPS, DARK, MAIN, LEVEL, WAIT, MAX_LEVEL, MAX_PATH3_DAC, MAX_UNITS, RAMP_TABLE, KICKS,
  tableBytes, expandTable, stepTuple, newBoard, boot, click, mainIsOff, auxIsOff, watch, startRun, waitOff,
  checkStep, stepIndex,
} from './helpers.mjs';

test('the run files match the step tables in the firmware', () => {
  const b = newBoard();
  assert.equal(INDEX.runs.length, NUM_RUNS);
  RUNS.forEach((run, k) => {
    assert.equal(run.run, k + 1, 'runs are numbered 1..n');
    assert.equal(run.button, `${run.run}C`);
    const bytes = tableBytes(b, run);
    assert.equal(bytes.length, run.table_bytes, `${run.name}: table size`);
    const fw = expandTable(bytes);
    const file = STEPS[k].map((st) => stepTuple(run, st));
    assert.equal(fw.length, file.length, `${run.name}: number of steps`);
    for (let i = 0; i < fw.length; i++) assert.deepEqual(fw[i], file[i], `${run.name} step ${i}`);
    const ticks = STEPS[k].filter((s) => s.kind !== WAIT).reduce((a, s) => a + s.ticks, 0);
    assert.equal(ticks, run.total_ticks, `${run.name}: total ticks`);
    // LEVEL steps: the firmware's ramp values, within the limit
    for (const st of STEPS[k].filter((x) => x.kind === LEVEL)) {
      assert.ok(st.level >= 1 && st.level <= MAX_LEVEL, `${run.name}: level ${st.level}`);
      const r = RAMP_TABLE[st.level];
      assert.deepEqual([st.path, st.vref ? 2500 : 1024, st.dac], [r.path, r.vref, r.dac], `${run.name}: level ${st.level}`);
    }
    for (const st of STEPS[k].filter((x) => x.kind === MAIN)) {
      assert.ok(st.path < 3 || (st.vref === 0 && st.dac <= MAX_PATH3_DAC), `${run.name}: MAIN step above the limit`);
    }
    // the kick table of the run file is the firmware's
    for (const [m, k2] of Object.entries(run.kicks || {})) assert.deepEqual(KICKS[m], k2, `kick method ${m}`);
  });
});

test('every run has its own test file (runN.test.mjs, played in parallel)', () => {
  for (const run of RUNS) {
    assert.ok(existsSync(new URL(`run${run.run}.test.mjs`, import.meta.url)), `firmware/test/run${run.run}.test.mjs`);
  }
});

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
  const w = watch(b);
  let mainOn = 0;
  b.mcu.on('io', () => { if (!mainIsOff(b)) mainOn++; });
  b.mcu.on('pins', () => { if (!mainIsOff(b)) mainOn++; });
  for (let n = 1; n <= 15; n++) {
    for (const hold of [0, 1.2]) {
      if (!hold && n <= NUM_RUNS) continue;  // these start a run
      click(b, n, hold);
      b.run(1.5);
      assert.equal(b.stateName(), 'off_state', `${n}${hold ? 'H' : 'C'}`);
      assert.equal(mainOn, 0, `main LED came on after ${n}${hold ? 'H' : 'C'}`);
      assert.equal(b.readVar('actual_level'), 0);
      assert.ok(auxIsOff(b), `aux came on after ${n}${hold ? 'H' : 'C'}`);
    }
  }
  w.check();
  assert.equal(w.transients.length, 0);
});

test('n clicks start run n, and a run can be started again after the first one', () => {
  const b = boot();
  const order = [...Array(NUM_RUNS).keys()].map((k) => k + 1);
  for (const n of [...order, ...order.reverse()]) {
    startRun(b, n);
    // the first lit step (the aim period): run n's reference light
    const i = STEPS[n - 1].findIndex((s) => s.kind !== DARK);
    for (let t = 0; t < 5 && stepIndex(b) !== i; t += 0.01) b.run(0.01);
    assert.equal(stepIndex(b), i, `run ${n} plays step ${i}`);
    b.run(0.2);
    assert.equal(b.stateName(), 'cal_run_state');
    checkStep(b, STEPS[n - 1][i], `run ${n} step ${i}`);
    click(b); b.run(1);
    waitOff(b);
    assert.ok(mainIsOff(b));
  }
});

test('does not start on a low battery', () => {
  const b = boot({ battery: 3.2 });
  const w = watch(b);
  click(b, 2);
  b.run(3);  // the firmware waits 2 s for fresh readings, then refuses
  assert.notEqual(b.stateName(), 'cal_run_state');
  assert.equal(w.maxUnits, 0, 'main LED never turned on');
  w.check();
  waitOff(b);
});

test('does not start when warm (40 C)', () => {
  const b = boot({ temperature: 42 });
  const w = watch(b);
  click(b, 2);
  b.run(3);  // the firmware waits 2 s for fresh readings, then refuses
  assert.notEqual(b.stateName(), 'cal_run_state');
  assert.equal(w.maxUnits, 0, 'main LED never turned on');
  w.check();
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
  const b = newBoard();
  const w = watch(b);
  b.setButton(true);
  b.run(6);
  b.setButton(false);
  b.run(4);
  w.check();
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
  const b = newBoard({ eeprom });
  const w = watch(b);
  b.run(6);
  b.run(150);  // well past any autolock time
  assert.equal(b.stateName(), 'off_state');
  assert.ok(auxIsOff(b), 'aux off in Off mode');
  click(b, 4); b.run(1.5);  // would unlock / lock
  click(b, 5); b.run(1.5);
  assert.equal(b.stateName(), 'off_state');
  w.check();
  assert.ok(mainIsOff(b));
  startRun(b, 1);
});
