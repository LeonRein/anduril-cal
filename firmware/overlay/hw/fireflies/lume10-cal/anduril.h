// Lume10 calibration firmware for anduril-cal
// SPDX-License-Identifier: GPL-3.0-or-later
// Anduril for the Lume10 as the hardware base, but the only thing it does:
// from Off, n clicks play run n (1C = run 1 ... 4C = run 4, see docs/RUNS.md).
// Every other button action is ignored (no ramp, turbo, strobes, menus).
#pragma once

#include "fireflies/lume10/anduril.h"

#define USE_CAL_MODE

// keep the light dark between runs: aux off in Off mode, no post-off
// voltage display
#undef RGB_LED_OFF_DEFAULT
#define RGB_LED_OFF_DEFAULT  auxrgb_cfg_byte(aux_off_e, aux_rgb_voltage_e)
#undef DEFAULT_POST_OFF_VOLTAGE_SECONDS
#define DEFAULT_POST_OFF_VOLTAGE_SECONDS  0

// no way into the normal UI or to the FET:
// - factory reset (button held at boot) ramps up to turbo
#undef USE_FACTORY_RESET
#undef USE_SOFT_FACTORY_RESET
// - autolock would switch Off to Lockout, whose own buttons work
#undef USE_AUTOLOCK
// (saved settings are not loaded either, see cal-mode-hooks.patch)

// the normal UI can't be reached, so its modes are only dead code: leave them
// out, to make room for the run tables
#undef USE_BIKE_FLASHER_MODE
#undef USE_PARTY_STROBE_MODE
#undef USE_TACTICAL_STROBE_MODE
#undef USE_LIGHTNING_MODE
#undef USE_CANDLE_MODE
#undef USE_CANDLE_RELATIVE_FLICKER
#undef USE_POLICE_COLOR_STROBE_MODE
#undef USE_SOS_MODE
#undef USE_SOS_MODE_IN_BLINKY_GROUP
#undef USE_BEACON_MODE
#undef USE_MOMENTARY_MODE
#undef USE_TACTICAL_MODE
#undef USE_SUNSET_TIMER
#undef USE_LOCKOUT_MODE
#undef USE_VERSION_CHECK
#undef USE_SIMPLE_UI
// (aux-leds.c uses pseudo_rand(), which the strobe modes would have enabled)
#define USE_PSEUDO_RAND
