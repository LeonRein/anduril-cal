// WAIT steps: 1C goes on; other clicks, a hold, overheating, a low battery
// and 10 minutes without an answer stop the run.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  RUNS, STEPS, WAIT_MAX_S, boot, click, watch, startRun, waitOff, waiting, untilWait, mainIsOff, auxIsOff,
} from './helpers.mjs';

// the run with the earliest WAIT step (the tests get there fastest)
const firstWait = (r) => {
  const s = r.sections.find((x) => x.wait_before);
  return s ? s.start_tick : Infinity;
};
const K = RUNS.reduce((best, r, k) => (firstWait(r) < firstWait(RUNS[best]) ? k : best), 0);
assert.ok(firstWait(RUNS[K]) < Infinity, 'some run has a WAIT step');
const run = RUNS[K], steps = STEPS[K];

test('WAIT: continues on 1C, the presses of the click do not stop it, the time does not count', () => {
  const b = boot();
  const w = watch(b, steps);
  startRun(b, run.run);
  untilWait(b, steps);
  const ticks0 = b.readVar('cal_ticks_total', 4);
  b.run(5);
  assert.equal(b.readVar('cal_ticks_total', 4), ticks0, 'WAIT time is not counted');
  // a slow click: press, hold a bit (less than a hold), release
  b.setButton(true);
  b.run(0.2);
  assert.ok(waiting(b), 'still waiting while pressed');
  b.setButton(false);
  b.run(0.1);
  assert.ok(waiting(b), 'still waiting until the click is complete');
  for (let t = 0; t < 2 && waiting(b); t += 0.01) b.run(0.01);
  assert.equal(b.stateName(), 'cal_run_state');
  assert.ok(!waiting(b));
  b.run(1);
  assert.ok(b.readVar('cal_ticks_total', 4) > ticks0, 'counting again');
  w.check();
});

for (const [name, act] of [
  ['2C', (b) => click(b, 2)],
  ['3C', (b) => click(b, 3)],
  ['a hold', (b) => { b.setButton(true); b.run(1.2); }],
]) {
  test(`WAIT: ${name} stops the run`, () => {
    const b = boot();
    const w = watch(b, steps);
    startRun(b, run.run);
    untilWait(b, steps);
    b.run(0.5);
    act(b);
    for (let t = 0; t < 1 && b.stateName() === 'cal_run_state'; t += 0.01) b.run(0.01);
    assert.notEqual(b.stateName(), 'cal_run_state', 'stopped');
    assert.ok(mainIsOff(b) && auxIsOff(b), 'everything off');
    b.setButton(false);
    waitOff(b, 2);  // no error blinks, and no waiting for more clicks
    assert.equal(b.readVar('actual_level'), 0, 'the clicks did not turn the light on');
    b.run(2);
    assert.equal(b.stateName(), 'off_state');
    assert.ok(mainIsOff(b) && auxIsOff(b));
    w.check();
  });
}

test('WAIT: gives up after 10 minutes, with an error', () => {
  const b = boot();
  startRun(b, run.run);
  untilWait(b, steps);
  const t0 = b.time;
  while (b.stateName() === 'cal_run_state' && b.time - t0 < WAIT_MAX_S + 10) b.run(0.5);
  const dt = b.time - t0;
  assert.ok(dt > WAIT_MAX_S - 1 && dt < WAIT_MAX_S + 2, `stopped after ${dt.toFixed(1)} s`);
  assert.equal(b.stateName(), 'cal_error_state');
  assert.ok(mainIsOff(b));
  b.run(5);  // after the error blinks
  waitOff(b);
  assert.ok(auxIsOff(b));
});

for (const [name, act] of [
  ['overheating', (b) => b.setTemperature(60)],
  ['a low battery', (b) => b.setBattery(2.8)],
]) {
  test(`WAIT: ${name} stops the run`, () => {
    const b = boot();
    startRun(b, run.run);
    untilWait(b, steps);
    act(b);
    let t = 0;
    while (b.stateName() === 'cal_run_state' && t < 30) { b.run(0.05); t += 0.05; }
    assert.ok(t <= 20, `stopped ${t.toFixed(2)} s later`);
    assert.ok(mainIsOff(b));
    b.run(5);
    waitOff(b);
    assert.ok(auxIsOff(b));
  });
}
