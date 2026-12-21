/* What the screen's parts (ui.c, ui_wifi.c) are drawn with: the palette, the fonts and the smallest helpers.
 * Theirs alone: the firmware and the simulator use ui.h and ui_wifi.h. */
#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "lvgl.h"

/* ---- palette ---------------------------------------------------------------- */
#define C_BLACK 0x000000
#define C_TAN 0xE8A85F
#define C_ROSE 0xAF7265 /* the elbows, clock and AGENTS: a dusty rose sampled from a classic LCARS panel */
#define C_SALMON 0xE07A6A
#define C_LAV 0xB994C9
#define C_PALE 0xF6E3C5
#define C_GREY 0x55556A
#define C_GREYPALE 0x8A8AA0
#define C_BLUEPALE 0xB9D4FF
#define C_GREEN 0x73BF69
#define C_AMBER 0xFFAA33
#define C_RED 0xFF5544

extern lv_font_t *F15, *F18, *F20, *F26, *F34, *F44; /* Antonio Bold at each size, made by ui_init() */

/* ---- small helpers -------------------------------------------------------- */

static inline lv_color_t C(uint32_t hex) { return lv_color_hex(hex); }

static inline lv_color_t shade(uint32_t hex, int percent) {
    return lv_color_make((uint8_t)(((hex >> 16) & 0xFF) * percent / 100), (uint8_t)(((hex >> 8) & 0xFF) * percent / 100),
                         (uint8_t)((hex & 0xFF) * percent / 100));
}

/* Antonio Bold's metrics: capitals are 0.859 em tall and start 0.296 em below the
 * top of the line box. Everything on the screen is capitals and figures, so text
 * is placed by where that ink falls, not by the line box. */
static inline int cap_h(int font_px) { return (font_px * 859 + 500) / 1000; }
static inline int cap_top(int font_px) { return (font_px * 296 + 500) / 1000; }
/* y for a label so its capitals sit centred in a band `height` tall starting at `top` */
static inline int cap_centre(int font_px, int top, int height) { return top + (height - cap_h(font_px)) / 2 - cap_top(font_px); }
/* y for a label so its capitals start at `y` */
static inline int cap_at(int font_px, int y) { return y - cap_top(font_px); }

static inline lv_obj_t *box(lv_obj_t *parent) {
    lv_obj_t *b = lv_obj_create(parent);
    lv_obj_remove_style_all(b);
    lv_obj_remove_flag(b, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    return b;
}

static inline lv_obj_t *fill(lv_obj_t *parent, uint32_t colour, int x, int y, int w, int h) {
    lv_obj_t *b = box(parent);
    lv_obj_set_pos(b, x, y);
    lv_obj_set_size(b, w, h);
    lv_obj_set_style_bg_color(b, C(colour), 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
    return b;
}

static inline lv_obj_t *label(lv_obj_t *parent, const lv_font_t *font, uint32_t colour, const char *text) {
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, C(colour), 0);
    lv_label_set_text(l, text);
    return l;
}

/* A one-line label of fixed width that ends in dots when the text is longer. */
static inline lv_obj_t *line(lv_obj_t *parent, const lv_font_t *font, uint32_t colour, int x, int y, int w) {
    lv_obj_t *l = label(parent, font, colour, "");
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_set_pos(l, x, y);
    lv_obj_set_size(l, w, lv_font_get_line_height(font));
    return l;
}

/* lv_label_set_text redraws even when nothing changed; most ticks change nothing. */
static inline void set_text(lv_obj_t *l, const char *text) {
    if (strcmp(lv_label_get_text(l), text) != 0) lv_label_set_text(l, text);
}

static inline void set_hidden(lv_obj_t *obj, bool hidden) {
    if (hidden) lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
}
