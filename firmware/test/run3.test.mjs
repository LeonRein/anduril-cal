// Run 3, played to the end: every step has the right outputs, the limits hold.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import { RUNS, playRun } from './helpers.mjs';

const k = 3 - 1;
if (k < RUNS.length) {
  test(`run ${RUNS[k].run} (${RUNS[k].name}): every step has the right outputs, limits hold, ends in Off`, (t) => {
    playRun(t, k);
  });
}
