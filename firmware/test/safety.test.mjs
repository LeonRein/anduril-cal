// Overheating and a low battery stop a run (in a LEVEL, AUX and MAIN step).
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { STOP_POINTS } from './points.mjs';
import { boot, startRun, waitOff, goToStep, mainIsOff, auxIsOff } from './helpers.mjs';

for (const p of STOP_POINTS.safety) {
  test(`overheating in ${p.what} (${p.run.name} step ${p.index}) stops the run`, () => {
    const b = boot();
    startRun(b, p.run.run);
    goToStep(b, p.steps, p.index, 0.3);
    b.setTemperature(60);
    let t = 0;
    while (b.stateName() === 'cal_run_state' && t < 20) { b.run(0.05); t += 0.05; }
    assert.ok(t <= 10, `stopped ${t.toFixed(2)} s after the temperature rise`);
    assert.ok(mainIsOff(b));
    b.run(4);  // after the error blinks
    assert.ok(auxIsOff(b), 'aux off after the error blinks');
    waitOff(b);
  });

  test(`a low battery in ${p.what} (${p.run.name} step ${p.index}) stops the run`, () => {
    const b = boot();
    startRun(b, p.run.run);
    goToStep(b, p.steps, p.index, 0.3);
    b.setBattery(2.8);
    let t = 0;
    while (b.stateName() === 'cal_run_state' && t < 30) { b.run(0.05); t += 0.05; }
    // Anduril low-passes the voltage reading; with only the aux LEDs on it
    // falls ~0.08 V/s, so a sudden 4.0 -> 2.8 V drop takes ~14 s to stop the
    // run (aux current is a few mA, so this is harmless)
    assert.ok(t <= 20, `stopped ${t.toFixed(2)} s after the voltage drop`);
    assert.ok(mainIsOff(b));
    waitOff(b);
  });
}
