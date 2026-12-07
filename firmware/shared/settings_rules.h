/* The board's settings as values: their names, what each may be, and the struct that holds them.
 * The rules are tools/board_settings.py's, for what reaches the board over the network (POST /settings,
 * the setup page); their bounds come from it too, as AC_<NAME>_MIN and _MAX in ac_settings.h.
 * tools/test_board_settings.py runs this file and board_settings.py on the same values. Plain C, so
 * the simulator's tests (../sim/test_shared.c) run it on its own. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "ac_settings.h" /* AC_<NAME>_MIN, AC_<NAME>_MAX: tools/board_settings.py's */

typedef enum {
    SETTING_WIFI_SSID,
    SETTING_WIFI_PASSWORD,
    SETTING_HUB_URL,
    SETTING_DEVICE_KEY,
    SETTING_HOSTNAME,
    SETTING_TIMEZONE,
    SETTING_ROTATE_180,
    SETTING_LEDS_GPIO,
    SETTING_LEDS_REVERSED,
    SETTING_COUNT,
} setting_t;

/* Every setting; a text is empty when not set (a generic image's Wi-Fi, hub and key). */
typedef struct {
    char wifi_ssid[AC_WIFI_SSID_MAX + 1];
    char wifi_password[AC_WIFI_PASSWORD_MAX + 1];
    char hub_url[AC_HUB_URL_MAX + 1];
    char device_key[AC_DEVICE_KEY_MAX + 1];
    char hostname[AC_HOSTNAME_MAX + 1];
    char timezone[AC_TIMEZONE_MAX + 1]; /* "auto": the hub's */
    int rotate_180, leds_gpio, leds_reversed;
} settings_t;

/* The longest any setting is as text, its NUL included: a buffer this size holds any of them. */
#define SETTING_TEXT_MAX (AC_DEVICE_KEY_MAX + 1)

/* "wifi_ssid" ... as in secrets.ini; setting_find() is the other way, -1 for no such setting. */
const char *setting_name(setting_t s);
int setting_find(const char *name);

/* The Wi-Fi password and the device key: never shown, only whether they are set. */
bool setting_secret(setting_t s);

/* Whether `value` will do for setting s; when not, `why` (of `why_len` bytes) says what is wrong.
 * An empty value never will. */
bool setting_check(setting_t s, const char *value, char *why, size_t why_len);

/* Puts `value` into `out` (cut to fit), a number as its whole-number value. Check it first. */
void setting_put(settings_t *out, setting_t s, const char *value);

/* Setting s of `in` as text, a number in decimal: `buf` (SETTING_TEXT_MAX bytes) or the struct's own. */
const char *setting_get(const settings_t *in, setting_t s, char buf[SETTING_TEXT_MAX]);
