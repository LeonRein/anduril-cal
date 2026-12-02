// Lume10 calibration firmware for anduril-cal
// SPDX-License-Identifier: GPL-3.0-or-later
// Anduril for the Lume10 as the hardware base, but the only thing it does:
// from Off, 1C plays the aux sequence, 2C the main LED (bright), 3C the main LED (dim).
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
