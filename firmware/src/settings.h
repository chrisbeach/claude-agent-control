/* The board's settings: what secrets.ini compiled in, with what has been stored on the board since
 * (NVS, namespace "settings", a string per setting under its own name) over it. A board whose NVS holds
 * none starts exactly as the build says.
 *
 *   GET  /settings            -> JSON: every setting but the Wi-Fi password and the device key, and
 *                                whether each of those is set; "restart_needed" (bearer)
 *   POST /settings[?restart=1] -> body = JSON object of settings to change, each a string as in
 *                                secrets.ini: all are checked, then all are stored or none; answers
 *                                {"changed": [...], "restart_needed": bool, "restarting": bool};
 *                                restart=1 restarts the board once that answer is sent (bearer)
 *
 * "bearer" = Authorization: Bearer <the device key>. A board with no key yet takes a POST without one,
 * as its setup page does (setup.c): the first that gives it a key decides it. The time zone takes effect
 * at once; everything else at the next restart. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_http_server.h"
#include "settings_rules.h"

/* Reads the settings: the compiled-in ones, and what NVS holds over them (a value there that no longer
 * passes setting_check() is logged and left out). Before anything uses settings_get(). */
void settings_load(void);

/* The settings the board is running on: as they were at boot, for as long as it runs. */
const settings_t *settings_get(void);

/* What the next boot will run on: settings_get() with whatever has been stored since. */
const settings_t *settings_stored(void);

/* Whether what is stored differs from what runs in anything that takes a restart (all but the time zone). */
bool settings_restart_needed(void);

/* Checks every non-NULL value (values[setting]) and, only if all pass, stores those that differ from what
 * is stored, setting bit s of `changed` for each. When one does not pass, or NVS refuses: false, with
 * `bad` naming the setting (SETTING_COUNT for NVS) and `why` saying what is wrong. */
bool settings_update(const char *const values[SETTING_COUNT], uint32_t *changed, setting_t *bad, char *why, size_t why_len);

/* Adds GET and POST /settings to `server`. */
esp_err_t settings_start(httpd_handle_t server);

/* The clock's zone: the timezone setting, unless that is "auto", when it is the hub's (`hub_tz`, from each
 * answer to /api/fleet that has one, checked as the setting would be; NULL = the last one given), or UTC
 * until the hub has said. Applied (TZ, tzset) only
 * when it changes, holding LVGL's lock: the screen's task reads the zone as it draws the clock. So only
 * once LVGL is up (board_init). */
void settings_zone(const char *hub_tz);

/* The zone that settings_zone() last applied, into `out`. */
void settings_zone_in_use(char out[AC_TIMEZONE_MAX + 1]);
