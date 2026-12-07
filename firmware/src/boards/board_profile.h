/* What board.c needs to know of one board: its panel's size and timings, its pins, the lines of
 * its CH422G IO expander and its touch controller. Each board this firmware runs on has a header
 * in this directory that fills in BOARD; platformio.ini's env picks one with -DAC_BOARD_<NAME>.
 * Included by board.c alone, which is the only code that knows what board it is on: everything
 * else asks LVGL for the display's size.
 *
 * A profile's figures come from the maker's own demo or schematic for that board, never by
 * analogy with a neighbouring model: a wrong pin or timing shows as a dark, shifted or torn
 * screen, not as an error.
 *
 * Porting to another RGB-panel ESP32-S3 board (Waveshare's 4.3B, 5B or 7B, say) takes:
 *   - a header here and a branch below, and an env in platformio.ini that sets its flag;
 *   - the panel's resolution, timings and pixel clock, and the 16 data pins in the order the
 *     driver takes them (B, then G, then R, low bits first); a bigger panel needs a pixel clock
 *     the PSRAM can keep up with, which is why bounce_buffer_lines is here too;
 *   - its touch controller: board.c drives only the GT911, so another chip needs a case there;
 *   - its expander: board.c drives a CH422G for the backlight and the touch reset; a board that
 *     wires those to GPIOs (or dims its backlight by PWM) needs board_backlight() and
 *     touch_reset() taught that;
 *   - in ../../shared/ui.c, LIGHT_PITCH measured again: it is in pixels, set by the LEDs'
 *     spacing in millimetres, and another panel has another pixel pitch. The rest of the layout
 *     follows the display's size; draw it first in the simulator (SIM_SIZE=WxH make png). */
#pragma once

#include <stdint.h>

#include "driver/gpio.h"
#include "esp_lcd_panel_rgb.h"

typedef enum {
    BOARD_TOUCH_GT911,
} board_touch_t;

typedef struct {
    const char *name;
    esp_lcd_rgb_timing_t timings; /* the resolution is here: h_res, v_res */
    int bounce_buffer_lines;      /* the panel's DMA reads through internal RAM this many lines at a time */
    gpio_num_t i2c_sda, i2c_scl;
    gpio_num_t touch_int;
    gpio_num_t lcd_vsync, lcd_hsync, lcd_de, lcd_pclk;
    int lcd_data[16];
    /* the CH422G's output lines (EXIO bits) */
    uint8_t exio_touch_reset, exio_backlight, exio_lcd_reset, exio_sd_cs;
    board_touch_t touch;
} board_profile_t;

#if defined(AC_BOARD_WAVESHARE_ESP32S3_TOUCH_LCD_7)
#include "waveshare_esp32s3_touch_lcd_7.h"
#else
#error "No board chosen: platformio.ini's env sets one with build_flags = -DAC_BOARD_<NAME> (see src/boards/)"
#endif
