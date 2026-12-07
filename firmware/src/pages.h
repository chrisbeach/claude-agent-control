/* The board's own pages, on device_http's server:
 *
 *   GET  /status         -> JSON: running build, slot, confirmation state, IP, uptime, heap, touch, setup mode
 *   GET  /screenshot     -> the screen as raw RGB565 (bearer)
 *   POST /tap?row=N      -> a finger on row N of the list, or /tap?new=1 on the "+" (bearer)
 *   GET  /screen         -> "on" or "off" (bearer)
 *   POST /screen?on=0|1  -> switches the panel off or back on (bearer)
 *
 * "bearer" = Authorization: Bearer <the device key>. /ota is ota.c's, /leds leds.c's, /settings settings.c's,
 * and / (the settings page) setup.c's. */
#pragma once

#include <stdbool.h>

#include "esp_err.h"
#include "esp_http_server.h"

/* What /screen acts on: main.c's backlight rule, which the pages only switch and ask about. */
typedef struct {
    void (*set_off)(bool off);
    bool (*is_off)(void);
} pages_screen_t;

/* Adds the pages above to `server`. `hostname` (as /status reports it) and `screen` must outlive it. */
esp_err_t pages_start(httpd_handle_t server, const char *hostname, const pages_screen_t *screen);
