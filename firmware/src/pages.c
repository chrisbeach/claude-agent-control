#include "pages.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "board.h"
#include "cJSON.h"
#include "device_http.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_netif.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_lvgl_port.h"
#include "lv_mem_psram.h"
#include "ota.h"
#include "setup.h"
#include "ui.h"

#define SCREENSHOT_ROWS 8 /* rows per chunk of GET /screenshot */

static const char *s_hostname;
static const pages_screen_t *s_screen;

static const char *reset_reason_name(void) {
    switch (esp_reset_reason()) {
        case ESP_RST_POWERON: return "power_on";
        case ESP_RST_SW: return "software";
        case ESP_RST_PANIC: return "panic";
        case ESP_RST_INT_WDT: return "interrupt_wdt";
        case ESP_RST_TASK_WDT: return "task_wdt";
        case ESP_RST_WDT: return "wdt";
        case ESP_RST_BROWNOUT: return "brownout";
        case ESP_RST_DEEPSLEEP: return "deep_sleep";
        default: return "other";
    }
}

/* GET /status (open: tools/ota_push.py reads it before and after an update). */
static esp_err_t status_handler(httpd_req_t *req) {
    const esp_app_desc_t *app = esp_app_get_description();
    char sha[65];
    ota_sha_hex(app->app_elf_sha256, sha);

    cJSON *json = cJSON_CreateObject();
    cJSON_AddStringToObject(json, "hostname", s_hostname);
    cJSON_AddStringToObject(json, "project", app->project_name);
    cJSON_AddStringToObject(json, "version", app->version);
    cJSON_AddStringToObject(json, "built", app->date);
    cJSON_AddStringToObject(json, "built_time", app->time);
    cJSON_AddStringToObject(json, "idf", app->idf_ver);
    cJSON_AddStringToObject(json, "elf_sha256", sha);
    cJSON_AddStringToObject(json, "slot", esp_ota_get_running_partition()->label);
    cJSON_AddStringToObject(json, "ota_state", ota_state_name());
    cJSON_AddStringToObject(json, "reset_reason", reset_reason_name());
    cJSON_AddNumberToObject(json, "uptime_s", (double)(esp_timer_get_time() / 1000000));
    cJSON_AddNumberToObject(json, "free_heap", (double)esp_get_free_heap_size());
    /* internal RAM alone (no PSRAM): what Wi-Fi, lwIP, task stacks and every other small malloc live in */
    cJSON_AddNumberToObject(json, "free_internal", (double)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(json, "largest_internal", (double)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(json, "min_free_internal", (double)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    /* LVGL's own heap, in PSRAM (lv_mem_psram.c): it grows as the glyph caches fill, then levels off */
    cJSON_AddNumberToObject(json, "lvgl_heap", (double)lv_mem_psram_bytes());
    cJSON_AddNumberToObject(json, "lvgl_heap_fallbacks", (double)lv_mem_psram_fallbacks());
    /* input diagnostics: the backlight schedule keeps the panel lit while idle_ms < 60000 */
    cJSON_AddBoolToObject(json, "backlight", board_backlight_on());
    cJSON_AddBoolToObject(json, "touch", board_touch_available());
    lv_display_t *disp = lv_display_get_default();
    if (disp) cJSON_AddNumberToObject(json, "idle_ms", (double)lv_display_get_inactive_time(disp));
    lv_indev_t *indev = lv_indev_get_next(NULL);
    if (indev) {
        lv_point_t pt;
        lv_indev_get_point(indev, &pt);
        cJSON_AddBoolToObject(json, "pressed", lv_indev_get_state(indev) == LV_INDEV_STATE_PRESSED);
        cJSON_AddNumberToObject(json, "touch_x", pt.x);
        cJSON_AddNumberToObject(json, "touch_y", pt.y);
    }
    cJSON_AddBoolToObject(json, "update_in_progress", ota_in_progress());
    cJSON_AddBoolToObject(json, "setup_mode", setup_active()); /* its own access point is open (setup.c) */

    esp_netif_t *sta = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    esp_netif_ip_info_t ip;
    if (sta && esp_netif_get_ip_info(sta, &ip) == ESP_OK) {
        char text[16];
        snprintf(text, sizeof(text), IPSTR, IP2STR(&ip.ip));
        cJSON_AddStringToObject(json, "ip", text);
    }
    return device_http_send_json(req, "200 OK", json);
}

/* POST /tap?row=N or /tap?new=1 (bearer = the device key): what a finger on row N of the list,
 * or on the "+", does. With /screenshot it lets a build be tried without standing at the panel. */
static esp_err_t tap_handler(httpd_req_t *req) {
    if (!device_http_authorised(req)) return device_http_refuse(req);
    char query[32], value[8];
    bool have_query = httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK;
    bool row = have_query && httpd_query_key_value(query, "row", value, sizeof(value)) == ESP_OK;
    if (!row && !(have_query && httpd_query_key_value(query, "new", value, sizeof(value)) == ESP_OK)) {
        httpd_resp_set_status(req, "400 Bad Request");
        return httpd_resp_sendstr(req, "row=N or new=1 is required\n");
    }
    lvgl_port_lock(0);
    lv_display_trigger_activity(NULL); /* a touch, as far as the backlight goes */
    if (row) ui_tap_row(atoi(value));
    else ui_tap_new();
    lvgl_port_unlock();
    return httpd_resp_sendstr(req, "ok\n");
}

/* POST /screen?on=0|1 (bearer = the device key): 0 switches the panel off, for a "screens off"
 * button that also darkens the room's monitors: backlight and LEDs dark whatever the sessions do,
 * and touches do nothing (a finger on a dark panel must not raise a window or open a session).
 * 1 hands the backlight back to its usual rule, lit for a minute first as after a touch.
 * GET /screen says which it is. The fleet is still followed meanwhile, so the list is current the
 * moment the panel is lit. Not kept across a restart: the panel always starts switched on. */
static esp_err_t screen_handler(httpd_req_t *req) {
    if (!device_http_authorised(req)) return device_http_refuse(req);
    if (req->method == HTTP_POST) {
        char query[16], value[4];
        if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK ||
            httpd_query_key_value(query, "on", value, sizeof(value)) != ESP_OK ||
            (strcmp(value, "0") != 0 && strcmp(value, "1") != 0)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "on=0 or on=1 is required\n");
        }
        s_screen->set_off(value[0] == '0');
    }
    return httpd_resp_sendstr(req, s_screen->is_off() ? "off\n" : "on\n");
}

/* GET /screenshot (bearer = the device key): the screen as LVGL draws it, raw
 * RGB565 little-endian, row by row, at the screen's own size, which the X-Screen-Size
 * header gives as WxH. sim/render.py --raw makes a PNG of it (SIM_SIZE=WxH for a screen
 * that is not 800x480). */
static esp_err_t screenshot_handler(httpd_req_t *req) {
    if (!device_http_authorised(req)) return device_http_refuse(req);
    lvgl_port_lock(0);
    lv_draw_buf_t *snap = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_RGB565);
    lvgl_port_unlock();
    if (!snap) return httpd_resp_send_500(req);

    httpd_resp_set_type(req, "application/octet-stream");
    char size[24];
    snprintf(size, sizeof(size), "%" PRIu32 "x%" PRIu32, (uint32_t)snap->header.w, (uint32_t)snap->header.h);
    httpd_resp_set_hdr(req, "X-Screen-Size", size);
    esp_err_t err = ESP_OK;
    uint32_t row_bytes = snap->header.w * 2;
    for (uint32_t y = 0; y < snap->header.h && err == ESP_OK; y += SCREENSHOT_ROWS) {
        uint32_t rows = snap->header.h - y < SCREENSHOT_ROWS ? snap->header.h - y : SCREENSHOT_ROWS;
        if (snap->header.stride == row_bytes) {
            err = httpd_resp_send_chunk(req, (const char *)snap->data + (size_t)y * row_bytes, rows * row_bytes);
        } else {
            for (uint32_t r = 0; r < rows && err == ESP_OK; r++) {
                err = httpd_resp_send_chunk(req, (const char *)snap->data + (size_t)(y + r) * snap->header.stride, row_bytes);
            }
        }
    }
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, NULL, 0);
    lvgl_port_lock(0);
    lv_draw_buf_destroy(snap);
    lvgl_port_unlock();
    return err;
}

esp_err_t pages_start(httpd_handle_t server, const char *hostname, const pages_screen_t *screen) {
    s_hostname = hostname;
    s_screen = screen;
    const httpd_uri_t uris[] = {
        {.uri = "/status", .method = HTTP_GET, .handler = status_handler},
        {.uri = "/screenshot", .method = HTTP_GET, .handler = screenshot_handler},
        {.uri = "/tap", .method = HTTP_POST, .handler = tap_handler},
        {.uri = "/screen", .method = HTTP_GET, .handler = screen_handler},
        {.uri = "/screen", .method = HTTP_POST, .handler = screen_handler},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        esp_err_t err = httpd_register_uri_handler(server, &uris[i]);
        if (err != ESP_OK) return err;
    }
    return ESP_OK;
}
