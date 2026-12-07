#include "settings.h"

#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "cJSON.h"
#include "device_http.h"
#include "esp_log.h"
#include "esp_lvgl_port.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "nvs.h"

static const char *TAG = "settings";

#define NAMESPACE "settings"
#define MAX_BODY 2048
#define ZONE_UNTIL_THE_HUB_SAYS "UTC0"
#define TEXT_OF(x) #x
#define NUMBER_TEXT(x) TEXT_OF(x) /* a number macro's value, as text */

static settings_t s_running, s_stored; /* s_stored: written only by the HTTP server's task, under s_lock */
static SemaphoreHandle_t s_lock;       /* s_stored's time zone, s_hub_tz and s_zone: settings_zone() runs on two tasks */
static char s_hub_tz[AC_TIMEZONE_MAX + 1];
static char s_zone[AC_TIMEZONE_MAX + 1];

/* secrets.ini, as tools/board_settings.py checked it and wrote it out for this build */
static const char *const DEFAULTS[SETTING_COUNT] = {
    [SETTING_WIFI_SSID] = AC_WIFI_SSID,
    [SETTING_WIFI_PASSWORD] = AC_WIFI_PASSWORD,
    [SETTING_HUB_URL] = AC_HUB_URL,
    [SETTING_DEVICE_KEY] = AC_DEVICE_KEY,
    [SETTING_HOSTNAME] = AC_HOSTNAME,
    [SETTING_TIMEZONE] = AC_TIMEZONE,
    [SETTING_ROTATE_180] = NUMBER_TEXT(AC_ROTATE_180),
    [SETTING_LEDS_GPIO] = NUMBER_TEXT(AC_LEDS_GPIO),
    [SETTING_LEDS_REVERSED] = NUMBER_TEXT(AC_LEDS_REVERSED),
};

void settings_load(void) {
    s_lock = xSemaphoreCreateMutex();
    for (int i = 0; i < SETTING_COUNT; i++) setting_put(&s_running, i, DEFAULTS[i]);
    nvs_handle_t nvs;
    esp_err_t err = nvs_open(NAMESPACE, NVS_READONLY, &nvs);
    if (err == ESP_OK) {
        for (int i = 0; i < SETTING_COUNT; i++) {
            char value[SETTING_TEXT_MAX], why[96];
            size_t size = sizeof(value);
            err = nvs_get_str(nvs, setting_name(i), value, &size);
            if (err == ESP_ERR_NVS_NOT_FOUND) continue;
            if (err != ESP_OK || !setting_check(i, value, why, sizeof(why))) {
                ESP_LOGW(TAG, "stored %s left out: %s", setting_name(i), err != ESP_OK ? esp_err_to_name(err) : why);
                continue;
            }
            setting_put(&s_running, i, value);
            ESP_LOGI(TAG, "%s: as stored on the board", setting_name(i));
        }
        nvs_close(nvs);
    } else if (err != ESP_ERR_NVS_NOT_FOUND) { /* not found: nothing stored yet */
        ESP_LOGW(TAG, "NVS: %s; running on the built-in settings", esp_err_to_name(err));
    }
    s_stored = s_running;
}

const settings_t *settings_get(void) { return &s_running; }

const settings_t *settings_stored(void) { return &s_stored; }

bool settings_restart_needed(void) {
    char a[SETTING_TEXT_MAX], b[SETTING_TEXT_MAX];
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (i != SETTING_TIMEZONE && strcmp(setting_get(&s_running, i, a), setting_get(&s_stored, i, b)) != 0) return true;
    }
    return false;
}

bool settings_update(const char *const values[SETTING_COUNT], uint32_t *changed, setting_t *bad, char *why, size_t why_len) {
    *changed = 0;
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (values[i] && !setting_check(i, values[i], why, why_len)) {
            *bad = i;
            return false;
        }
    }
    settings_t next = s_stored;
    char was[SETTING_TEXT_MAX];
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (values[i] && strcmp(setting_get(&next, i, was), values[i]) != 0) {
            setting_put(&next, i, values[i]);
            *changed |= 1u << i;
        }
    }
    if (!*changed) return true;
    nvs_handle_t nvs;
    esp_err_t err = nvs_open(NAMESPACE, NVS_READWRITE, &nvs);
    if (err == ESP_OK) {
        for (int i = 0; i < SETTING_COUNT && err == ESP_OK; i++) {
            if (*changed & (1u << i)) err = nvs_set_str(nvs, setting_name(i), setting_get(&next, i, was));
        }
        if (err == ESP_OK) err = nvs_commit(nvs);
        nvs_close(nvs);
    }
    if (err != ESP_OK) { /* some may be stored, but none is used before the commit: a later update writes them again */
        *bad = SETTING_COUNT;
        snprintf(why, why_len, "could not be stored: %s", esp_err_to_name(err));
        *changed = 0;
        return false;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_stored = next;
    xSemaphoreGive(s_lock);
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (*changed & (1u << i)) ESP_LOGI(TAG, "%s stored", setting_name(i));
    }
    if (*changed & (1u << SETTING_DEVICE_KEY)) device_http_set_key(next.device_key); /* the board's own pages: at once */
    if (*changed & (1u << SETTING_TIMEZONE)) settings_zone(NULL);
    return true;
}

void settings_zone(const char *hub_tz) {
    char why[96];
    if (hub_tz && (strcmp(hub_tz, "auto") == 0 || !setting_check(SETTING_TIMEZONE, hub_tz, why, sizeof(why)))) {
        ESP_LOGW(TAG, "the hub's time zone, %s, left out", hub_tz);
        hub_tz = NULL;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (hub_tz) snprintf(s_hub_tz, sizeof(s_hub_tz), "%s", hub_tz);
    const char *want = strcmp(s_stored.timezone, "auto") != 0 ? s_stored.timezone
                       : s_hub_tz[0]                          ? s_hub_tz
                                                              : ZONE_UNTIL_THE_HUB_SAYS;
    if (strcmp(want, s_zone) != 0) {
        snprintf(s_zone, sizeof(s_zone), "%s", want);
        lvgl_port_lock(0);
        setenv("TZ", s_zone, 1);
        tzset();
        lvgl_port_unlock();
        ESP_LOGI(TAG, "time zone %s", s_zone);
    }
    xSemaphoreGive(s_lock);
}

void settings_zone_in_use(char out[AC_TIMEZONE_MAX + 1]) {
    xSemaphoreTake(s_lock, portMAX_DELAY);
    memcpy(out, s_zone, sizeof(s_zone));
    xSemaphoreGive(s_lock);
}

/* --- the pages ---------------------------------------------------------- */

static bool may_change(httpd_req_t *req) { return device_http_authorised(req) || !device_http_has_key(); }

static esp_err_t get_handler(httpd_req_t *req) {
    if (!device_http_authorised(req)) return device_http_refuse(req);
    cJSON *json = cJSON_CreateObject();
    char text[SETTING_TEXT_MAX], zone[AC_TIMEZONE_MAX + 1], set[24];
    for (int i = 0; i < SETTING_COUNT; i++) {
        const char *value = setting_get(&s_stored, i, text);
        if (setting_secret(i)) {
            snprintf(set, sizeof(set), "%s_set", setting_name(i));
            cJSON_AddBoolToObject(json, set, value[0] != '\0');
        } else {
            cJSON_AddStringToObject(json, setting_name(i), value);
        }
    }
    settings_zone_in_use(zone);
    cJSON_AddStringToObject(json, "timezone_in_use", zone);
    cJSON_AddBoolToObject(json, "restart_needed", settings_restart_needed());
    return device_http_send_json(req, "200 OK", json);
}

static esp_err_t problem(httpd_req_t *req, const char *status, const char *name, const char *why) {
    cJSON *json = cJSON_CreateObject();
    if (name) cJSON_AddStringToObject(json, "setting", name);
    cJSON_AddStringToObject(json, "error", why);
    return device_http_send_json(req, status, json);
}

/* The settings in `json`, checked and stored, and the answer. */
static esp_err_t read_values(httpd_req_t *req, const cJSON *json, bool restart) {
    if (!cJSON_IsObject(json)) return problem(req, "400 Bad Request", NULL, "the body must be a JSON object of settings");
    const char *values[SETTING_COUNT] = {0};
    const cJSON *item;
    cJSON_ArrayForEach(item, json) {
        int which = setting_find(item->string);
        if (which < 0) return problem(req, "400 Bad Request", item->string, "there is no such setting");
        if (values[which]) return problem(req, "400 Bad Request", item->string, "it is given twice");
        if (!cJSON_IsString(item)) return problem(req, "400 Bad Request", item->string, "every value is a string, as in secrets.ini");
        values[which] = item->valuestring;
    }
    uint32_t changed;
    setting_t bad;
    char why[128];
    if (!settings_update(values, &changed, &bad, why, sizeof(why))) {
        if (bad == SETTING_COUNT) return problem(req, "500 Internal Server Error", NULL, why);
        return problem(req, "400 Bad Request", setting_name(bad), why);
    }
    cJSON *answer = cJSON_CreateObject(), *list = cJSON_AddArrayToObject(answer, "changed");
    for (int i = 0; i < SETTING_COUNT; i++) {
        if (changed & (1u << i)) cJSON_AddItemToArray(list, cJSON_CreateString(setting_name(i)));
    }
    cJSON_AddBoolToObject(answer, "restart_needed", settings_restart_needed());
    cJSON_AddBoolToObject(answer, "restarting", restart);
    esp_err_t err = device_http_send_json(req, "200 OK", answer);
    if (restart) device_http_restart_soon();
    return err;
}

static esp_err_t post_handler(httpd_req_t *req) {
    if (!may_change(req)) return device_http_refuse(req);
    char query[16], value[4];
    bool restart = httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK &&
                   httpd_query_key_value(query, "restart", value, sizeof(value)) == ESP_OK && strcmp(value, "1") == 0;
    char *body;
    esp_err_t err = device_http_read_body(req, MAX_BODY, &body);
    if (err == ESP_ERR_INVALID_SIZE) return problem(req, "413 Content Too Large", NULL, "the body is over 2 KB");
    if (err != ESP_OK) return err == ESP_ERR_NO_MEM ? httpd_resp_send_500(req) : ESP_FAIL;
    cJSON *json = cJSON_Parse(body);
    free(body);
    err = read_values(req, json, restart);
    cJSON_Delete(json);
    return err;
}

esp_err_t settings_start(httpd_handle_t server) {
    const httpd_uri_t uris[] = {
        {.uri = "/settings", .method = HTTP_GET, .handler = get_handler},
        {.uri = "/settings", .method = HTTP_POST, .handler = post_handler},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        esp_err_t err = httpd_register_uri_handler(server, &uris[i]);
        if (err != ESP_OK) return err;
    }
    return ESP_OK;
}
