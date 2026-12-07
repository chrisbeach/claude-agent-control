/* The board: an RGB panel, its touch controller and its IO expander, as the profile in
 * boards/ that platformio.ini's env picks describes them. The display's size is LVGL's to
 * tell (lv_display_get_horizontal_resolution(board_display()) and _vertical_). */
#pragma once

#include <stdbool.h>

#include "esp_err.h"
#include "lvgl.h"

/* Brings up I2C, the expander, the panel, touch and the LVGL port task, the picture and touch upside
 * down with `rotate_180`. A touch controller that does not answer is logged and skipped, not fatal. */
esp_err_t board_init(bool rotate_180);

bool board_touch_available(void);

/* The backlight is a plain on/off line on the expander (no dimming). */
esp_err_t board_backlight(bool on);
bool board_backlight_on(void); /* as last set */

lv_display_t *board_display(void);
