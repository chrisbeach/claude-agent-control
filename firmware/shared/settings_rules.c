#include "settings_rules.h"

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum { TEXT, HUB_URL, PRINTABLE, HOSTNAME, NUMBER } kind_t;

static const struct {
    const char *name;
    kind_t kind;
    int low, high; /* a text's bytes, or a number's own bounds */
    size_t offset, size; /* where it is in settings_t; size 0 for a number (an int) */
} RULES[SETTING_COUNT] = {
#define TEXT_FIELD(field) offsetof(settings_t, field), sizeof(((settings_t *)0)->field)
#define NUMBER_FIELD(field) offsetof(settings_t, field), 0
    [SETTING_WIFI_SSID] = {"wifi_ssid", TEXT, AC_WIFI_SSID_MIN, AC_WIFI_SSID_MAX, TEXT_FIELD(wifi_ssid)},
    [SETTING_WIFI_PASSWORD] = {"wifi_password", TEXT, AC_WIFI_PASSWORD_MIN, AC_WIFI_PASSWORD_MAX, TEXT_FIELD(wifi_password)},
    [SETTING_HUB_URL] = {"hub_url", HUB_URL, AC_HUB_URL_MIN, AC_HUB_URL_MAX, TEXT_FIELD(hub_url)},
    [SETTING_DEVICE_KEY] = {"device_key", PRINTABLE, AC_DEVICE_KEY_MIN, AC_DEVICE_KEY_MAX, TEXT_FIELD(device_key)},
    [SETTING_HOSTNAME] = {"hostname", HOSTNAME, AC_HOSTNAME_MIN, AC_HOSTNAME_MAX, TEXT_FIELD(hostname)},
    [SETTING_TIMEZONE] = {"timezone", PRINTABLE, AC_TIMEZONE_MIN, AC_TIMEZONE_MAX, TEXT_FIELD(timezone)},
    [SETTING_ROTATE_180] = {"rotate_180", NUMBER, AC_ROTATE_180_MIN, AC_ROTATE_180_MAX, NUMBER_FIELD(rotate_180)},
    [SETTING_LEDS_GPIO] = {"leds_gpio", NUMBER, AC_LEDS_GPIO_MIN, AC_LEDS_GPIO_MAX, NUMBER_FIELD(leds_gpio)},
    [SETTING_LEDS_REVERSED] = {"leds_reversed", NUMBER, AC_LEDS_REVERSED_MIN, AC_LEDS_REVERSED_MAX, NUMBER_FIELD(leds_reversed)},
#undef TEXT_FIELD
#undef NUMBER_FIELD
};

_Static_assert(AC_WIFI_SSID_MAX < SETTING_TEXT_MAX && AC_WIFI_PASSWORD_MAX < SETTING_TEXT_MAX &&
               AC_HUB_URL_MAX < SETTING_TEXT_MAX && AC_HOSTNAME_MAX < SETTING_TEXT_MAX && AC_TIMEZONE_MAX < SETTING_TEXT_MAX,
               "SETTING_TEXT_MAX must hold the longest setting");

const char *setting_name(setting_t s) { return RULES[s].name; }

int setting_find(const char *name) {
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (strcmp(RULES[i].name, name) == 0) return i;
    }
    return -1;
}

bool setting_secret(setting_t s) { return s == SETTING_WIFI_PASSWORD || s == SETTING_DEVICE_KEY; }

static bool alnum(char c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'); }
static bool printable(char c) { return c >= 0x21 && c <= 0x7e; } /* ASCII, no space */

/* "-?[0-9]+", as a whole number, saturated well past any bound. */
static bool parse_number(const char *text, long *out) {
    const char *c = text + (*text == '-');
    long n = 0;
    if (!*c) return false;
    for (; *c; c++) {
        if (*c < '0' || *c > '9') return false;
        if (n < 1000000) n = n * 10 + (*c - '0');
    }
    *out = *text == '-' ? -n : n;
    return true;
}

bool setting_check(setting_t s, const char *value, char *why, size_t why_len) {
    int low = RULES[s].low, high = RULES[s].high;
    size_t size = strlen(value);
    bool length_ok = size >= (size_t)low && size <= (size_t)high;
    switch (RULES[s].kind) {
    case NUMBER: {
        long n;
        if (parse_number(value, &n) && n >= low && n <= high) return true;
        snprintf(why, why_len, "must be a whole number from %d to %d", low, high);
        return false;
    }
    case HUB_URL: {
        const char *rest = strncmp(value, "http://", 7) == 0 ? value + 7 : strncmp(value, "https://", 8) == 0 ? value + 8 : NULL;
        bool ok = rest && *rest;
        for (const char *c = rest; ok && *c; c++) ok = printable(*c) && *c != '/';
        if (!ok) {
            snprintf(why, why_len, "must be http://address:port (or https://), with no path after it and no spaces");
            return false;
        }
        break;
    }
    case HOSTNAME: {
        bool ok = size > 0 && alnum(value[0]) && alnum(value[size - 1]);
        for (const char *c = value; ok && *c; c++) ok = alnum(*c) || *c == '-';
        if (!ok || !length_ok) {
            snprintf(why, why_len, "must be %d to %d letters, digits and hyphens, with no hyphen at either end", low, high);
            return false;
        }
        break;
    }
    case PRINTABLE: {
        bool ok = size > 0;
        for (const char *c = value; ok && *c; c++) ok = printable(*c);
        if (!ok || !length_ok) {
            snprintf(why, why_len, "must be %d to %d letters, digits and punctuation, with no spaces", low, high);
            return false;
        }
        break;
    }
    case TEXT:
        break;
    }
    if (!length_ok) {
        snprintf(why, why_len, "is %u bytes long, and must be %d to %d", (unsigned)size, low, high);
        return false;
    }
    return true;
}

void setting_put(settings_t *out, setting_t s, const char *value) {
    char *field = (char *)out + RULES[s].offset;
    if (RULES[s].size) snprintf(field, RULES[s].size, "%s", value);
    else *(int *)field = atoi(value);
}

const char *setting_get(const settings_t *in, setting_t s, char buf[SETTING_TEXT_MAX]) {
    const char *field = (const char *)in + RULES[s].offset;
    if (RULES[s].size) return field;
    snprintf(buf, SETTING_TEXT_MAX, "%d", *(const int *)field);
    return buf;
}
