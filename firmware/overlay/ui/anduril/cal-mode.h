// cal-mode.h: brightness calibration sequences for anduril-cal
// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

// Off -> 15H: calibration menu.  1C = aux sequence, 2C = main LED sequence.
uint8_t cal_menu_state(Event event, uint16_t arg);
// plays one sequence (arg: CAL_SEQ_AUX or CAL_SEQ_MAIN)
uint8_t cal_run_state(Event event, uint16_t arg);
// signals why a sequence stopped, then goes to Off (arg: CAL_ERR_*)
uint8_t cal_error_state(Event event, uint16_t arg);

#define CAL_SEQ_AUX   0
#define CAL_SEQ_MAIN  1

// why a run stopped (number of red blinks in cal_error_state)
#define CAL_ERR_BUTTON     1  // stopped by the user: no error blinks
#define CAL_ERR_TEMP       2  // too hot
#define CAL_ERR_VOLTAGE    3  // battery too low
#define CAL_ERR_TIMEOUT    4  // ran longer than CAL_MAX_TICKS
#define CAL_ERR_STEP       5  // a step was out of the allowed range
