/* Choosing the board's Wi-Fi on its own screen, in setup mode: the networks it hears, and for the one
 * tapped a keyboard to give its password on. It lies over ui.h's screen, whose elbows and leg show round
 * the list; the keyboard takes the whole screen. Pure LVGL, as ui.h is; the caller owns LVGL locking. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#define UI_WIFI_NETWORKS 16
#define UI_WIFI_NAME_MAX 32
#define UI_WIFI_PASSWORD_MIN 8 /* what WPA takes: JOIN is dark until there are this many ... */
#define UI_WIFI_PASSWORD_MAX 63 /* ... and the keyboard types no more than this */

typedef struct {
    char name[UI_WIFI_NAME_MAX + 1];
    int bars; /* how well it is heard: 1 to 4 */
} ui_network_t;

/* JOIN: `handler` gets both in LVGL's context, so it must only queue the request. Until the answer comes
 * back through ui_wifi_set_result() the keyboard types nothing. */
typedef void (*ui_wifi_handler_t)(const char *name, const char *password);
void ui_wifi_set_handler(ui_wifi_handler_t handler);

/* Opens the list, under it `note` (another way to set the board up), or closes the panel and forgets
 * what was typed. */
void ui_wifi_show(const char *note);
void ui_wifi_hide(void);

/* The networks heard, strongest first; `n` past UI_WIFI_NETWORKS are left out. Left as it was while a finger is
 * on the screen, so that no row moves from under it. */
void ui_wifi_set_networks(const ui_network_t *networks, int n);

/* What became of JOIN: printed under the password, which can be put right and sent again when !ok. */
void ui_wifi_set_result(bool ok, const char *message);

/* Whether the list is what shows: the time to look for networks again. */
bool ui_wifi_listing(void);

/* ui.c's: builds the panel, hidden, over the screen. x, y, w, h: where the list goes, inside the frame. */
void ui_wifi_build(int x, int y, int w, int h);
