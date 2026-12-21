/* Setting the board up without a toolchain: its settings page, and, when it has no network, choosing one
 * on its own screen (ui_wifi.h) or from a phone on the Wi-Fi network it opens to serve that page.
 *
 *   GET  /    -> the settings page: Wi-Fi name (from a scan, when there is one) and password, the hub's
 *                address and device key, the time zone, the board's name
 *   POST /    -> the page's form: what is filled in is checked and stored (settings.c), and the board
 *                restarts on it. A board that has a device key asks for it first; one that has none
 *                takes the first save, which must give it one.
 *
 * Setup mode: when the board has no Wi-Fi name, or has not joined its network within SETUP_AFTER_S of
 * starting (and not once since), its screen lists the networks it hears: one joined there is stored, and the
 * board restarts on it. It also opens an access point of its own, AGENT-CONTROL-<the last two bytes
 * of its MAC>, at 192.168.4.1, beside the station, which goes on trying. There every name resolves to the
 * board (a small DNS responder) and every other page redirects to /, so a phone that joins opens the
 * settings page by itself. The access point closes as soon as the station is on its network. */
#pragma once

#include <stdbool.h>

#include "esp_err.h"
#include "esp_http_server.h"

#define SETUP_AFTER_S 60

/* Adds the page to `server` and starts watching for setup mode. `show` puts the screen
 * in UI_LINK_SETUP, from setup's own task. Once wifi_start() and ui_init() have run. */
esp_err_t setup_start(httpd_handle_t server, void (*show)(void));

bool setup_active(void);
