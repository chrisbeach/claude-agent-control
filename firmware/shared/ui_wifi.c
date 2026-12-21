#include "ui_wifi.h"

#include <stdio.h>
#include <string.h>

#include "lvgl.h"
#include "ui_parts.h"

/* ---- geometry: the list -------------------------------------------------- */
#define ROW_H 48
#define ROW_PITCH 56
#define ROW_R 10
#define LIST_TOP 44   /* under the panel's title */
#define NOTE_H 40     /* the line under the list */
#define RIGHT 14      /* clear of the screen's edge */
#define BAR_W 7       /* a signal's four bars: each this wide, this far apart, and taller than the last by BAR_STEP */
#define BAR_PITCH 11
#define BAR_STEP 6

/* ---- geometry: the keyboard ---------------------------------------------- */
#define EDGE 12
#define BACK_W 104
#define TOP_H 44
#define FIELD_Y (EDGE + TOP_H + EDGE)
#define FIELD_H 56
#define SHOW_W 92
#define JOIN_W 132
#define FIELD_PAD 14
#define CURSOR_W 3
#define RESULT_Y (FIELD_Y + FIELD_H + 10)
#define KEYS_Y (RESULT_Y + 34)
#define KEY_GAP 6
#define KEY_R 8

#define DARK 30 /* percent: a key that does nothing yet, and the field */

/* ---- the keyboard's maps --------------------------------------------------- *
 * Every character a WPA password may have (ASCII, space to ~) is on one of the three. A key's text is
 * what it types, but for these. */
#define K_SHIFT "SHIFT"
#define K_DELETE "DELETE"
#define K_SYMBOLS "#+="
#define K_LETTERS "ABC"
#define K_SPACE "SPACE"

static const char *const LOWER[] = {
    "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "\n",
    "q", "w", "e", "r", "t", "y", "u", "i", "o", "p", "\n",
    "a", "s", "d", "f", "g", "h", "j", "k", "l", "\n",
    K_SHIFT, "z", "x", "c", "v", "b", "n", "m", K_DELETE, "\n",
    K_SYMBOLS, "-", K_SPACE, "_", ".", ""};
static const char *const UPPER[] = {
    "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "\n",
    "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "\n",
    "A", "S", "D", "F", "G", "H", "J", "K", "L", "\n",
    K_SHIFT, "Z", "X", "C", "V", "B", "N", "M", K_DELETE, "\n",
    K_SYMBOLS, "-", K_SPACE, "_", ".", ""};
static const char *const SYMBOLS[] = {
    "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "\n",
    "!", "\"", "#", "$", "%", "&", "'", "(", ")", "*", "\n",
    "+", ",", "/", ":", ";", "<", "=", ">", "?", "@", "\n",
    "[", "\\", "]", "^", "`", "{", "|", "}", "~", K_DELETE, "\n",
    K_LETTERS, "-", K_SPACE, "_", ".", ""};

/* A key's width beside its row's others (the low bits), and what else it is: MODE keys act when the finger
 * lifts, since they change the map under it, and do not repeat; CHECKED gives them their colour. */
#define MODE(w) ((lv_buttonmatrix_ctrl_t)((w) | LV_BUTTONMATRIX_CTRL_CHECKED | LV_BUTTONMATRIX_CTRL_CLICK_TRIG | LV_BUTTONMATRIX_CTRL_NO_REPEAT))
#define DELETE_KEY(w) ((lv_buttonmatrix_ctrl_t)((w) | LV_BUTTONMATRIX_CTRL_CHECKED)) /* held down, it goes on */
#define TYPE(w) ((lv_buttonmatrix_ctrl_t)((w) | LV_BUTTONMATRIX_CTRL_NO_REPEAT))
#define TEN TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1)
#define LAST_ROW MODE(3), TYPE(2), TYPE(10), TYPE(2), TYPE(2)
static const lv_buttonmatrix_ctrl_t LETTERS_CTRL[] = {
    TEN, TEN,
    TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1), TYPE(1),
    MODE(3), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), DELETE_KEY(3),
    LAST_ROW};
static const lv_buttonmatrix_ctrl_t SYMBOLS_CTRL[] = {
    TEN, TEN, TEN,
    TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), TYPE(2), DELETE_KEY(3),
    LAST_ROW};

typedef enum { SHIFT_OFF, SHIFT_ONCE, SHIFT_LOCKED } shift_t; /* for the next letter, or until tapped again */

static struct {
    ui_wifi_handler_t handler;
    ui_network_t networks[UI_WIFI_NETWORKS];
    int n;
    char name[UI_WIFI_NAME_MAX + 1]; /* the network tapped */
    char password[UI_WIFI_PASSWORD_MAX + 1];
    size_t length;
    shift_t shift;
    bool symbols, hidden, joining;

    lv_obj_t *list_panel, *looking, *list, *note;
    struct {
        lv_obj_t *row, *name, *bar[4];
    } rows[UI_WIFI_NETWORKS];
    lv_obj_t *key_panel, *title, *field, *text, *cursor, *show_text, *join, *result, *keys;
} P;

/* ---- the keyboard --------------------------------------------------------- */

/* What is typed, its end always in sight, and the keys that follow from it. */
static void update_field(void) {
    char stars[UI_WIFI_PASSWORD_MAX + 1];
    memset(stars, '*', P.length);
    stars[P.length] = '\0';
    set_text(P.text, P.hidden ? stars : P.password);
    lv_obj_update_layout(P.text);
    int width = P.length ? lv_obj_get_width(P.text) : 0, room = lv_obj_get_width(P.field) - 2 * FIELD_PAD - CURSOR_W - 2;
    int x = width <= room ? FIELD_PAD : FIELD_PAD + room - width;
    lv_obj_set_x(P.text, x);
    lv_obj_set_x(P.cursor, x + width + 2);
    set_text(P.show_text, P.hidden ? "SHOW" : "HIDE");
    bool ready = P.length >= UI_WIFI_PASSWORD_MIN && !P.joining;
    lv_obj_set_style_bg_color(P.join, shade(C_AMBER, ready ? 100 : DARK), 0);
}

static void update_keys(void) {
    const char *const *map = P.symbols ? SYMBOLS : P.shift ? UPPER : LOWER;
    if (lv_buttonmatrix_get_map(P.keys) != map) {
        lv_buttonmatrix_set_map(P.keys, map);
        lv_buttonmatrix_set_ctrl_map(P.keys, P.symbols ? SYMBOLS_CTRL : LETTERS_CTRL);
    }
}

static void say_result(uint32_t colour, const char *text) {
    lv_obj_set_style_text_color(P.result, C(colour), 0);
    set_text(P.result, text);
}

static void type(const char *key) {
    if (P.length >= UI_WIFI_PASSWORD_MAX) return;
    P.password[P.length++] = strcmp(key, K_SPACE) == 0 ? ' ' : key[0];
    P.password[P.length] = '\0';
    if (P.shift == SHIFT_ONCE && !P.symbols && key[0] >= 'A' && key[0] <= 'Z' && !key[1]) P.shift = SHIFT_OFF;
}

static void key_pressed(lv_event_t *e) {
    (void)e;
    uint32_t id = lv_buttonmatrix_get_selected_button(P.keys);
    const char *key = id == LV_BUTTONMATRIX_BUTTON_NONE ? NULL : lv_buttonmatrix_get_button_text(P.keys, id);
    if (!key || P.joining) return;
    if (strcmp(key, K_SHIFT) == 0) {
        P.shift = P.shift == SHIFT_OFF ? SHIFT_ONCE : P.shift == SHIFT_ONCE ? SHIFT_LOCKED : SHIFT_OFF;
        say_result(C_LAV, P.shift == SHIFT_LOCKED ? "CAPITALS UNTIL SHIFT IS TAPPED AGAIN" : "");
    } else if (strcmp(key, K_SYMBOLS) == 0 || strcmp(key, K_LETTERS) == 0) {
        P.symbols = !P.symbols;
    } else {
        if (strcmp(key, K_DELETE) != 0) type(key);
        else if (P.length) P.password[--P.length] = '\0';
        if (P.shift != SHIFT_LOCKED) say_result(C_LAV, "");
    }
    update_keys();
    update_field();
}

static void forget(void) {
    memset(P.password, 0, sizeof(P.password));
    P.length = 0;
    P.shift = SHIFT_OFF;
    P.symbols = P.hidden = P.joining = false;
    say_result(C_LAV, "");
    update_keys();
    update_field(); /* the label's own copy goes too */
}

static void show_clicked(lv_event_t *e) {
    (void)e;
    P.hidden = !P.hidden;
    update_field();
}

static void back_clicked(lv_event_t *e) {
    (void)e;
    if (P.joining) return; /* its answer is on the way, and belongs here */
    forget();
    set_hidden(P.key_panel, true);
}

static void join_clicked(lv_event_t *e) {
    (void)e;
    if (P.joining) return;
    if (P.length < UI_WIFI_PASSWORD_MIN) {
        say_result(C_LAV, "A WI-FI PASSWORD HAS AT LEAST 8 CHARACTERS");
        return;
    }
    P.joining = true;
    say_result(C_TAN, "JOINING...");
    update_field();
    if (P.handler) P.handler(P.name, P.password);
}

static lv_obj_t *button(lv_obj_t *parent, uint32_t colour, int x, int y, int w, int h, const char *text, lv_event_cb_t clicked,
                        lv_obj_t **text_label) {
    lv_obj_t *b = fill(parent, colour, x, y, w, h);
    lv_obj_set_style_radius(b, h / 2, 0);
    lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(b, clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *l = label(b, F26, C_BLACK, text);
    lv_obj_set_width(l, w);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_pos(l, 0, cap_centre(26, 0, h));
    if (text_label) *text_label = l;
    return b;
}

static void build_keyboard(lv_obj_t *scr) {
    int sw = lv_display_get_horizontal_resolution(NULL), sh = lv_display_get_vertical_resolution(NULL);
    P.key_panel = fill(scr, C_BLACK, 0, 0, sw, sh);
    lv_obj_add_flag(P.key_panel, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN); /* clickable: nothing under it feels a touch */
    button(P.key_panel, C_LAV, EDGE, EDGE, BACK_W, TOP_H, "BACK", back_clicked, NULL);
    int title_x = EDGE + BACK_W + 18;
    P.title = line(P.key_panel, F26, C_TAN, title_x, EDGE + cap_centre(26, 0, TOP_H), sw - title_x - EDGE);

    int join_x = sw - EDGE - JOIN_W, show_x = join_x - EDGE - SHOW_W;
    P.field = fill(P.key_panel, C_BLACK, EDGE, FIELD_Y, show_x - 2 * EDGE, FIELD_H);
    lv_obj_set_style_bg_color(P.field, shade(C_LAV, DARK), 0);
    lv_obj_set_style_radius(P.field, KEY_R, 0);
    P.text = label(P.field, F26, C_PALE, "");
    lv_obj_set_y(P.text, cap_centre(26, 0, FIELD_H));
    P.cursor = fill(P.field, C_AMBER, FIELD_PAD, 12, CURSOR_W, FIELD_H - 24);
    button(P.key_panel, C_LAV, show_x, FIELD_Y, SHOW_W, FIELD_H, "HIDE", show_clicked, &P.show_text);
    P.join = button(P.key_panel, C_AMBER, join_x, FIELD_Y, JOIN_W, FIELD_H, "JOIN", join_clicked, NULL);
    P.result = line(P.key_panel, F20, C_LAV, EDGE + FIELD_PAD, cap_at(20, RESULT_Y), sw - 2 * EDGE - FIELD_PAD);

    P.keys = lv_buttonmatrix_create(P.key_panel);
    lv_obj_remove_style_all(P.keys);
    lv_obj_set_pos(P.keys, EDGE, KEYS_Y);
    lv_obj_set_size(P.keys, sw - 2 * EDGE, sh - KEYS_Y - EDGE);
    lv_obj_set_style_pad_row(P.keys, KEY_GAP, 0);
    lv_obj_set_style_pad_column(P.keys, KEY_GAP, 0);
    lv_obj_set_style_text_font(P.keys, F26, LV_PART_ITEMS);
    lv_obj_set_style_text_color(P.keys, C(C_BLACK), LV_PART_ITEMS);
    lv_obj_set_style_radius(P.keys, KEY_R, LV_PART_ITEMS);
    lv_obj_set_style_bg_opa(P.keys, LV_OPA_COVER, LV_PART_ITEMS);
    lv_obj_set_style_bg_color(P.keys, C(C_TAN), LV_PART_ITEMS);
    lv_obj_set_style_bg_color(P.keys, C(C_LAV), LV_PART_ITEMS | LV_STATE_CHECKED);
    lv_obj_set_style_bg_color(P.keys, C(C_PALE), LV_PART_ITEMS | LV_STATE_PRESSED);
    lv_obj_set_style_bg_color(P.keys, C(C_PALE), LV_PART_ITEMS | LV_STATE_PRESSED | LV_STATE_CHECKED);
    lv_obj_add_event_cb(P.keys, key_pressed, LV_EVENT_VALUE_CHANGED, NULL);
}

/* ---- the list ------------------------------------------------------------- */

static void row_clicked(lv_event_t *e) {
    int i = (int)(intptr_t)lv_event_get_user_data(e);
    if (i >= P.n) return;
    snprintf(P.name, sizeof(P.name), "%s", P.networks[i].name);
    char title[UI_WIFI_NAME_MAX + 24];
    snprintf(title, sizeof(title), "PASSWORD FOR  %s", P.name);
    set_text(P.title, title);
    forget();
    set_hidden(P.key_panel, false);
}

static void build_networks(lv_obj_t *scr, int x, int y, int w, int h) {
    P.list_panel = fill(scr, C_BLACK, x, y, w, h);
    lv_obj_add_flag(P.list_panel, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);
    lv_obj_t *title = label(P.list_panel, F26, C_TAN, "CHOOSE YOUR WI-FI NETWORK");
    lv_obj_set_pos(title, 0, cap_at(26, 8));
    P.note = line(P.list_panel, F18, C_LAV, 0, cap_centre(18, h - NOTE_H, NOTE_H), w - RIGHT);
    P.looking = label(P.list_panel, F20, C_LAV, "LOOKING FOR NETWORKS...");
    lv_obj_set_pos(P.looking, 0, cap_at(20, LIST_TOP + 14));
    P.list = box(P.list_panel);
    lv_obj_set_pos(P.list, 0, LIST_TOP);
    lv_obj_set_size(P.list, w, h - LIST_TOP - NOTE_H);
    lv_obj_add_flag(P.list, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scroll_dir(P.list, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(P.list, LV_SCROLLBAR_MODE_AUTO);
    lv_obj_set_style_bg_color(P.list, C(C_LAV), LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(P.list, LV_OPA_70, LV_PART_SCROLLBAR);
    lv_obj_set_style_width(P.list, 4, LV_PART_SCROLLBAR);
    int row_w = w - RIGHT, bars_x = row_w - 18 - 3 * BAR_PITCH - BAR_W;
    for (int i = 0; i < UI_WIFI_NETWORKS; i++) {
        lv_obj_t *row = fill(P.list, C_TAN, 0, i * ROW_PITCH, row_w, ROW_H);
        lv_obj_set_style_radius(row, ROW_R, 0);
        lv_obj_set_style_bg_color(row, C(C_PALE), LV_STATE_PRESSED);
        lv_obj_add_flag(row, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_event_cb(row, row_clicked, LV_EVENT_CLICKED, (void *)(intptr_t)i);
        P.rows[i].row = row;
        P.rows[i].name = line(row, F26, C_BLACK, 18, cap_centre(26, 0, ROW_H), bars_x - 36);
        for (int b = 0; b < 4; b++) {
            int bar_h = (b + 1) * BAR_STEP;
            P.rows[i].bar[b] = fill(row, C_BLACK, bars_x + b * BAR_PITCH, (ROW_H + 4 * BAR_STEP) / 2 - bar_h, BAR_W, bar_h);
        }
    }
}

/* ---- public ---------------------------------------------------------------- */

void ui_wifi_build(int x, int y, int w, int h) {
    lv_obj_t *scr = lv_screen_active();
    build_networks(scr, x, y, w, h);
    build_keyboard(scr);
    forget();
}

void ui_wifi_set_handler(ui_wifi_handler_t handler) { P.handler = handler; }

void ui_wifi_show(const char *note) {
    set_text(P.note, note);
    set_hidden(P.list_panel, false);
}

void ui_wifi_hide(void) {
    forget();
    set_hidden(P.key_panel, true);
    set_hidden(P.list_panel, true);
}

void ui_wifi_set_networks(const ui_network_t *networks, int n) {
    lv_indev_t *touch = lv_indev_get_next(NULL);
    if (touch && lv_indev_get_state(touch) == LV_INDEV_STATE_PRESSED) return;
    P.n = n < UI_WIFI_NETWORKS ? n : UI_WIFI_NETWORKS;
    memcpy(P.networks, networks, (size_t)P.n * sizeof(P.networks[0]));
    for (int i = 0; i < UI_WIFI_NETWORKS; i++) {
        set_hidden(P.rows[i].row, i >= P.n);
        if (i >= P.n) continue;
        set_text(P.rows[i].name, P.networks[i].name);
        for (int b = 0; b < 4; b++) {
            lv_obj_set_style_bg_opa(P.rows[i].bar[b], b < P.networks[i].bars ? LV_OPA_COVER : LV_OPA_20, 0);
        }
    }
    set_hidden(P.looking, P.n > 0);
}

void ui_wifi_set_result(bool ok, const char *message) {
    P.joining = ok; /* joined: nothing left to type */
    say_result(ok ? C_GREEN : C_SALMON, message);
    update_field();
}

bool ui_wifi_listing(void) {
    return !lv_obj_has_flag(P.list_panel, LV_OBJ_FLAG_HIDDEN) && lv_obj_has_flag(P.key_panel, LV_OBJ_FLAG_HIDDEN);
}
