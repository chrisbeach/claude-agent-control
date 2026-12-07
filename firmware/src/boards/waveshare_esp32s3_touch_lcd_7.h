/* Waveshare ESP32-S3-Touch-LCD-7: 800x480 RGB panel, GT911 touch, CH422G IO expander.
 * Pins and timings from Waveshare's ESP-IDF demo (08_lvgl_Porting/waveshare_rgb_lcd_port.h).
 * Not the 7B, which has a 1024x600 panel and needs a profile of its own. */
#pragma once

static const board_profile_t BOARD = {
    .name = "Waveshare ESP32-S3-Touch-LCD-7",
    .timings = {
        .pclk_hz = 16 * 1000 * 1000,
        .h_res = 800,
        .v_res = 480,
        .hsync_pulse_width = 4,
        .hsync_back_porch = 8,
        .hsync_front_porch = 8,
        .vsync_pulse_width = 4,
        .vsync_back_porch = 8,
        .vsync_front_porch = 8,
        .flags.pclk_active_neg = true,
    },
    .bounce_buffer_lines = 10,
    .i2c_sda = GPIO_NUM_8,
    .i2c_scl = GPIO_NUM_9,
    .touch_int = GPIO_NUM_4,
    .lcd_vsync = GPIO_NUM_3,
    .lcd_hsync = GPIO_NUM_46,
    .lcd_de = GPIO_NUM_5,
    .lcd_pclk = GPIO_NUM_7,
    .lcd_data = {14, 38, 18, 17, 10, 39, 0, 45, 48, 47, 21, 1, 2, 42, 41, 40}, /* B3..B7, G2..G7, R3..R7 */
    /* EXIO5, left low, selects USB on the pins it shares */
    .exio_touch_reset = 1 << 1,
    .exio_backlight = 1 << 2,
    .exio_lcd_reset = 1 << 3,
    .exio_sd_cs = 1 << 4,
    .touch = BOARD_TOUCH_GT911,
};
