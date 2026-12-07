// Characteristic points of the runs for the stop tests: one step of each
// situation (light, kind of step, part of a section), found in the run files.
import assert from 'node:assert/strict';
import { RUNS, STEPS, DARK, MAIN, AUX, LEVEL, WAIT } from './helpers.mjs';

// the first step matching `pred` in any run (shortest way there first)
function find(what, pred) {
  let best = null;
  RUNS.forEach((run, k) => {
    const steps = STEPS[k];
    let tick = 0;
    for (let i = 0; i < steps.length; i++) {
      if (pred(steps[i], i, steps)) {
        if (!best || tick < best.tick) best = { what, run, steps, index: i, tick };
        break;
      }
      tick += steps[i].kind === WAIT ? 0 : steps[i].ticks;
    }
  });
  assert.ok(best, `the runs have ${what}`);
  return best;
}

const lit = (st) => st.kind === MAIN || st.kind === LEVEL || (st.kind === AUX && st.pwm.some((x) => x));
const body = (st) => st.part === 'timeline' && st.group >= 0;

const level = find('a LEVEL step on path 3', (st) => body(st) && st.kind === LEVEL && st.path === 3);
const aux = find('an AUX step', (st) => body(st) && st.kind === AUX && lit(st));
const main3 = find('a MAIN step on path 3', (st) => body(st) && st.kind === MAIN && st.path === 3);

export const STOP_POINTS = {
  button: [
    find('the aim period', (st) => st.part === 'aim'),
    find('a header pulse', (st) => st.part === 'header' && st.kind !== DARK),
    level,
    aux,
    main3,
    find('a MAIN step on path 1', (st) => body(st) && st.kind === MAIN && st.path === 1),
    find('the aim period after a WAIT', (st, i, steps) => i > 0 && steps[i - 1].kind === WAIT),
    find('a trailer', (st) => st.part === 'trailer'),
  ],
  safety: [level, aux, main3],
};
