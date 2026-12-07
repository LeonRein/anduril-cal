// A button press stops a run anywhere, at once, and does not turn the light on.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { STOP_POINTS } from './points.mjs';
import { boot, watch, startRun, waitOff, goToStep, mainIsOff, auxIsOff } from './helpers.mjs';

for (const p of STOP_POINTS.button) {
  test(`a button press in ${p.what} (${p.run.name} step ${p.index}) stops everything and does not turn on`, () => {
    const b = boot();
    const w = watch(b, p.steps);
    startRun(b, p.run.run);
    goToStep(b, p.steps, p.index, 0.3);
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
    w.check();
  });
}
