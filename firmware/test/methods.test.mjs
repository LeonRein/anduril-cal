// LEVEL / RAMP / REPEAT / MAIN with test tables loaded into the emulated flash
// (the published runs use only some of the methods): every method, kicks,
// switching from and to MAIN steps, and the refusal of everything outside
// the limits or the table format.
// usage: firmware/build.sh && node --test firmware/test/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  RUNS, TICK_HZ, END, DARK, MAIN, AUX, AUX1, LEVEL, RAMP, REPEAT, KICKS, RAMP_TABLE, flashBytes, expandTable,
  boot, watch, startRun, waitOff, playAndCheck, mainIsOff, auxIsOff, stepIndex,
} from './helpers.mjs';

const ANDURIL = 0, DAC0 = 1, SAFE = 2;
const KICK_METHODS = Object.keys(KICKS).map(Number);
const T = 8;  // ticks per test step

// table bytes from [kind, ticks, ...params] entries
const table = (entries) => Uint8Array.from([...entries.flat(), END, 0]);

// the expected steps of a table (as the run files describe them)
function stepsOf(bytes) {
  const steps = expandTable(bytes).map(([kind, ticks, ...p], i) => {
    const st = { kind, ticks, index: i, part: 'test', block: 'test', tag: String(kind) };
    if (kind === LEVEL) {
      const r = RAMP_TABLE[p[0]];
      Object.assign(st, { level: p[0], method: p[1], path: r.path, vref: r.vref === 2500 ? 1 : 0, dac: r.dac });
    } else if (kind === MAIN) {
      Object.assign(st, { path: p[0], vref: p[1], dac: p[2] });
    } else if (kind === AUX) {
      const imax = { 0: 15, 1: 30, 2: 5, 3: 10 }[p[0] & 3];
      Object.assign(st, { linear: !!(p[0] & 0x80), imax, cur: [p[1] >> 4, p[1] & 15, p[2]], pwm: p.slice(3, 6) });
    }
    return st;
  });
  steps.run = { name: 'test', methods: {} };
  return steps;
}

// a light with this table as run 1
function bootWith(bytes) {
  const b = boot();
  const { addr, bytes: old } = flashBytes(b, `cal_run${RUNS[0].run}`);
  assert.ok(bytes.length <= old.length, 'test table fits');
  b.mcu.flash.set(bytes, addr);
  return b;
}

const name = (st) => `kind ${st.kind}${st.level ? ` level ${st.level} method ${st.method}` : ''}`;

test('LEVEL / RAMP / REPEAT: every method, kicks, MAIN in between', (t) => {
  const L = (level, method) => [LEVEL, T, level, method];
  const entries = [
    [DARK, T],
    // path 1 <-> 2 with every method, every kick
    L(5, ANDURIL), L(6, DAC0), L(5, SAFE), L(6, SAFE), L(5, DAC0), L(6, ANDURIL),
    ...KICK_METHODS.flatMap((m) => [L(5, m), L(6, m)]),
    // Vref switches on path 2, path 2 <-> 3
    L(38, SAFE), L(39, DAC0), L(38, DAC0), L(39, SAFE), L(50, SAFE), L(51, KICK_METHODS[0]),
    L(50, KICK_METHODS[0]), L(51, DAC0), L(53, SAFE), L(50, ANDURIL), L(51, SAFE), L(50, DAC0),
    // from Off, with each kind of switch
    [DARK, T], L(51, KICK_METHODS[0]), [DARK, T], L(6, DAC0), [DARK, T], L(3, SAFE), [DARK, T], L(53, ANDURIL),
    // MAIN <-> LEVEL (the player's idea of path and Vref must stay right)
    [MAIN, T, 3, 24, 0], L(50, ANDURIL), [MAIN, T, 1 | (1 << 4), 0xff, 3], L(6, KICK_METHODS[0]),
    [MAIN, T, 2, 100, 0], L(53, SAFE), [AUX, T, 0x82, 0x0f, 0, 0, 255, 0], L(12, DAC0),
    // AUX1: one LED each (red 30 mA CUR 15, green 30 mA CUR 4 exp. PWM, blue 10 mA CUR 15)
    [AUX1, T, 0x81, 0x0f, 200], [AUX1, T, 0x01, 0x14, 255], [AUX1, T, 0x83, 0x2f, 1], L(6, ANDURIL),
    [AUX1, T, 0x82, 0x10, 0], [AUX, T, 0x82, 0xf0, 0, 255, 0, 0],
    // whole ramps, one level per tick, replayed once
    [RAMP, 1, 1, 53, KICK_METHODS[0]], [RAMP, 1, 53, 1, DAC0], [REPEAT, 1, 1, 10, 0],
    [RAMP, 1, 1, 53, SAFE], [RAMP, 2, 53, 1, ANDURIL],
    [DARK, T],
  ];
  const bytes = table(entries);
  const steps = stepsOf(bytes);
  const b = bootWith(bytes);
  const w = watch(b, steps);
  startRun(b, RUNS[0].run);
  const { duration } = playAndCheck(b, steps, name);
  const expected = (2 * TICK_HZ + steps.reduce((a, s) => a + s.ticks, 0)) / TICK_HZ;
  assert.ok(Math.abs(duration - expected) < 0.1, `duration ${duration.toFixed(2)} s, expected ${expected.toFixed(2)} s`);
  waitOff(b);
  w.check();
  const kicked = w.checkKicks();
  assert.deepEqual([...kicked].sort(), KICK_METHODS, 'every kick method kicked');
  t.diagnostic(`${steps.length} steps, ${w.transients.length} transients ` +
    `(longest ${(w.maxTransient * 1e6).toFixed(2)} us), ${w.kicks.size} kicks`);
});

// tables the firmware must refuse: [name, entries, index of the bad step]
const BAD = [
  ['LEVEL above the limit', [[DARK, T], [LEVEL, T, 54, ANDURIL]], 1],
  ['LEVEL 150 (FET)', [[LEVEL, T, 150, ANDURIL]], 0],
  ['LEVEL 0', [[LEVEL, T, 0, ANDURIL]], 0],
  ['an unknown method', [[LEVEL, T, 10, 3 + KICK_METHODS.length]], 0],
  ['RAMP past the limit', [[RAMP, 1, 50, 54, ANDURIL]], 4],
  ['MAIN path 3 at 2.5 V', [[MAIN, T, 3 | (1 << 4), 1, 0]], 0],
  ['MAIN path 3 above DAC 24', [[MAIN, T, 3, 25, 0]], 0],
  ['MAIN path 4', [[MAIN, T, 4, 1, 0]], 0],
  ['MAIN DAC 1024', [[MAIN, T, 2, 0, 4]], 0],
  ['aux above the current limit', [[AUX, T, 0x01, 0x07, 0, 0, 255, 0]], 0],  // green 14 mA
  ['zero ticks', [[DARK, T], [DARK, 0]], 1],
  ['an unknown kind', [[DARK, T], [9, T]], 1],
  ['AUX1 with LED 3', [[AUX1, T, 0x82, 0x3f, 255]], 0],
  ['AUX1 above the current limit', [[DARK, T], [AUX1, T, 0x01, 0x17, 255]], 1],  // green 14 mA
  ['a REPEAT jumping before the table', [[DARK, T], [REPEAT, 1, 1, 3, 0]], 1],
  // inner REPEAT (replays the first DARK), then an outer one around it
  ['nested REPEATs', [[DARK, T], [REPEAT, 1, 1, 2, 0], [DARK, T], [REPEAT, 1, 1, 9, 0]], 4],
];

for (const [what, entries, bad] of BAD) {
  test(`refuses ${what} (stops with an error, nothing above the limits)`, () => {
    const b = bootWith(table(entries));
    const w = watch(b);
    startRun(b, RUNS[0].run);
    let t = 0;
    while (b.stateName() === 'cal_run_state' && t < 10) { b.run(0.01); t += 0.01; }
    assert.equal(b.stateName(), 'cal_error_state', 'stopped with an error');
    assert.equal(b.readVar('cal_index', 2), bad, 'at the bad step');
    assert.ok(mainIsOff(b), 'main LED off');
    b.run(5);  // the error blinks
    waitOff(b);
    assert.ok(auxIsOff(b), 'aux off after the error blinks');
    w.check();
    assert.equal(w.transients.length, 0);
  });
}
