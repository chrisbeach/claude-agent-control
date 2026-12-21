/* Agent Control: every live Claude Code session from the agent-control hub, on a
 * Waveshare ESP32-S3-Touch-LCD-7. The device holds only the hub's device key. */

#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "board.h"
#include "cJSON.h"
#include "device_http.h"
#include "esp_log.h"
#include "esp_lvgl_port.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "fetch.h"
#include "fleet.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "leds.h"
#include "ota.h"
#include "pages.h"
#include "settings.h"
#include "setup.h"
#include "ui.h"
#include "wifi.h"

static const char *TAG = "main";

#define LONG_POLL_SECONDS 25           /* the hub holds the request this long when nothing changes */
#define LONG_POLL_TIMEOUT_MS ((LONG_POLL_SECONDS + 15) * 1000)
#define RETRY_SECONDS 3                /* after a failed request */
#define LINK_LOST_SECONDS 20           /* this long without an answer and the list is withdrawn */
#define MAX_FLEET_BODY (24 * 1024)
#define QUIET_MS (30 * 60 * 1000)      /* nothing working, waiting or done for this long: backlight off ... */
#define WAKE_MS 60000                  /* ... until something is, or for a minute after a touch */
#define OTA_CONFIRM_SECONDS 600        /* a new image must fetch the fleet within this or it is rolled back */
#define KEY_LEN sizeof(((ac_session_t *)0)->key)
#define MAX_ANSWER_BODY 1024

extern const uint8_t antonio_start[] asm("_binary_Antonio_Bold_ttf_start");
extern const uint8_t antonio_end[] asm("_binary_Antonio_Bold_ttf_end");

static ac_model_t fresh; /* ~7 KB: static, never on a task stack */
static char rev[sizeof(fresh.rev)];
static bool have_model;
static int64_t last_good_us;
static fetch_session_t session; /* its bearer: the device key, once the settings are read */
static bool backlight_on;
static bool screen_off; /* POST /screen?on=0 (pages.c): dark and deaf to touch until on=1, or a restart */
static QueueHandle_t request_queue; /* taps waiting to be sent to the hub: a session's key, or "" for the "+" */

/* Lit while any session is working, needs input or is done (its result is waiting to
 * be looked at), and for QUIET_MS after the last of those has gone; dark once there
 * is nothing but unused sessions, or none. A touch wakes it for WAKE_MS. All of that only while
 * the screen is switched on: after POST /screen?on=0 it is dark whatever the sessions do. */
static void backlight_timer(lv_timer_t *timer) {
    (void)timer;
    static uint32_t last_attention; /* lv ticks; boot counts as activity */
    if (ui_attention()) last_attention = lv_tick_get();
    uint32_t idle = lv_display_get_inactive_time(board_display());
    bool want = !screen_off && (lv_tick_elaps(last_attention) < QUIET_MS || idle < WAKE_MS);
    if (want != backlight_on) {
        ESP_LOGI(TAG, "backlight %s", want ? "on" : "off");
        board_backlight(want);
        backlight_on = want;
    }
}

/* The optional LEDs, left to right as the header's figures: NEEDS INPUT, WORKING, DONE, each
 * lit in its state's colour while any session is in it, and pulsing as that state's pill does.
 * NEEDS INPUT is lit full; WORKING and DONE, which can wait, lower.
 * DONE lights only for a result with something left to do: a quiet (dimmed) row does not count.
 * Dark while the list is withdrawn. */
static void show_leds(const ac_model_t *model) {
    static const ac_status_t BAND[3] = {AC_WAITING, AC_WORKING, AC_DONE};
    static const uint8_t LEVEL[3] = {255, 160, 150}; /* of 255, as BAND */
    int count[3] = {model ? model->waiting : 0, model ? model->working : 0, ac_done_to_check(model)};
    uint32_t colours[3];
    uint8_t pulsing = 0;
    for (int i = 0; i < 3; i++) {
        colours[i] = count[i] > 0 ? ui_status_colour(BAND[i]) : 0;
        if (count[i] > 0 && ui_status_pulses(BAND[i])) pulsing |= 1 << i;
    }
    leds_set(colours, LEVEL, pulsing);
}

static void show_link(ui_link_t link, const char *detail) {
    if (link != UI_LINK_OK) show_leds(NULL);
    lvgl_port_lock(0);
    ui_set_link(link, detail);
    lvgl_port_unlock();
}

/* After any failure the next request is one the hub answers at once: with the rev still in hand it would be held
 * until something changes, up to LONG_POLL_SECONDS, the screen saying NO LINK all the while. */
static void show_fetch_failure(void) {
    rev[0] = '\0';
    if (!have_model) show_link(UI_LINK_FETCHING, NULL);
    else if (esp_timer_get_time() - last_good_us > (int64_t)LINK_LOST_SECONDS * 1000000) show_link(UI_LINK_LOST, NULL);
}

/* What url_encode() makes of a string held in `size` bytes (its NUL included), at the longest. */
#define ENCODED_LEN(size) (3 * ((size) - 1) + 1)

/* `text` for a URL's query: every byte but A-Z a-z 0-9 - . _ ~ as %XX. A row key is "<host>:<pid>" with
 * the host named by whoever runs it, and must reach the hub as it was sent. `out` holds
 * ENCODED_LEN(strlen(text) + 1) bytes. */
static void url_encode(const char *text, char *out) {
    static const char hex[] = "0123456789ABCDEF";
    for (const unsigned char *c = (const unsigned char *)text; *c; c++) {
        if ((*c >= 'A' && *c <= 'Z') || (*c >= 'a' && *c <= 'z') || (*c >= '0' && *c <= '9') ||
            *c == '-' || *c == '.' || *c == '_' || *c == '~') {
            *out++ = (char)*c;
        } else {
            *out++ = '%';
            *out++ = hex[*c >> 4];
            *out++ = hex[*c & 0xF];
        }
    }
    *out = '\0';
}

/* One long poll: returns true when the hub answered (changed or not). With a rev in
 * hand the hub holds the request until the fleet changes or LONG_POLL_SECONDS
 * pass; the first call (no rev) answers at once. */
static bool fetch_once(void) {
    const char *hub = settings_get()->hub_url;
    char url[AC_HUB_URL_MAX + sizeof("/api/fleet?rev=&wait=") + ENCODED_LEN(sizeof(rev)) + 12]; /* 12: an int */
    if (have_model && rev[0]) {
        char encoded[ENCODED_LEN(sizeof(rev))];
        url_encode(rev, encoded);
        snprintf(url, sizeof(url), "%s/api/fleet?rev=%s&wait=%d", hub, encoded, LONG_POLL_SECONDS);
    } else {
        snprintf(url, sizeof(url), "%s/api/fleet", hub);
    }
    fetch_result_t result;
    if (fetch_session_get(&session, url, MAX_FLEET_BODY, LONG_POLL_TIMEOUT_MS, &result) != ESP_OK) {
        show_fetch_failure();
        return false;
    }

    char problem[96] = "";
    bool ok = result.status == 200 && ac_fleet_parse(result.body, result.length, &fresh, problem, sizeof(problem));
    free(result.body);
    if (!ok) {
        ESP_LOGW(TAG, "HTTP %d: %s", result.status, problem);
        char detail[48];
        if (result.status == 401) snprintf(detail, sizeof(detail), "WRONG DEVICE KEY");
        else if (result.status != 200) snprintf(detail, sizeof(detail), "HUB ANSWERED %d", result.status);
        else snprintf(detail, sizeof(detail), "UNREADABLE ANSWER");
        show_link(UI_LINK_ERROR, detail);
        rev[0] = '\0'; /* as after a failed request */
        return false;
    }

    snprintf(rev, sizeof(rev), "%s", fresh.rev);
    have_model = true;
    last_good_us = esp_timer_get_time();
    ota_confirm(); /* the new build works end to end: keep it */
    if (fresh.tz[0]) settings_zone(fresh.tz); /* before the screen draws the clock in it */
    lvgl_port_lock(0);
    ui_set_model(&fresh); /* also when unchanged: every answer resets the screen's clock */
    lvgl_port_unlock();
    show_leds(&fresh);
    return true;
}

/* On Wi-Fi, but with no hub to ask (a board set up only so far): where its settings page is. */
static void show_no_hub(void) {
    esp_netif_ip_info_t ip = {0};
    esp_netif_get_ip_info(esp_netif_get_handle_from_ifkey("WIFI_STA_DEF"), &ip);
    char detail[96];
    snprintf(detail, sizeof(detail), "OPEN HTTP://" IPSTR "/ TO GIVE IT THE HUB'S ADDRESS AND DEVICE KEY", IP2STR(&ip.ip));
    show_link(UI_LINK_SETUP, detail);
}

static void fetch_task(void *arg) {
    (void)arg;
    const settings_t *settings = settings_get();
    bool have_hub = settings->hub_url[0] && settings->device_key[0];
    bool was_connected = false;
    while (true) {
        if (!wifi_connected()) {
            if (was_connected) {
                fetch_session_close(&session);
                rev[0] = '\0'; /* as after a failed request: see show_fetch_failure */
                show_link(have_model ? UI_LINK_LOST : UI_LINK_WIFI, have_model ? NULL : settings->wifi_ssid);
            }
            was_connected = false;
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        if (!was_connected) {
            was_connected = true;
            if (!have_hub) show_no_hub();
            else if (!have_model) show_link(UI_LINK_FETCHING, NULL);
        }
        if (!have_hub) { /* until the settings page gives it one and it restarts */
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        bool ok = fetch_once();
        vTaskDelay(pdMS_TO_TICKS(ok ? 100 : RETRY_SECONDS * 1000)); /* straight back into the next long poll */
    }
}

/* What became of a tap's request, on the screen. The caller holds LVGL's lock. */
static void show_result(const char *key, bool ok, const char *message) {
    if (key[0]) ui_set_focus_result(key, ok, message);
    else ui_set_new_result(ok, message);
}

/* A tap, from LVGL's task: hand it over and return. A third while two are still unsent is turned away. */
static void on_request(const char *key) {
    char item[KEY_LEN];
    snprintf(item, sizeof(item), "%s", key);
    if (xQueueSend(request_queue, item, 0) != pdTRUE) show_result(key, false, "STILL BUSY WITH THE LAST TAP");
}

static void on_new(void) { on_request(""); }

/* Asks the hub for what each tap wants (a session's window raised on its PC, or a new session opened)
 * and shows the hub's answer. Its own connection: the long poll's is held open for up to LONG_POLL_SECONDS. */
static void request_task(void *arg) {
    (void)arg;
    char key[KEY_LEN], encoded[ENCODED_LEN(KEY_LEN)], message[100];
    char url[AC_HUB_URL_MAX + sizeof("/api/focus?key=") + sizeof(encoded)]; /* never cut short */
    const settings_t *settings = settings_get();
    while (true) {
        xQueueReceive(request_queue, key, portMAX_DELAY);
        if (key[0]) {
            url_encode(key, encoded);
            snprintf(url, sizeof(url), "%s/api/focus?key=%s", settings->hub_url, encoded);
        } else {
            snprintf(url, sizeof(url), "%s/api/new", settings->hub_url);
        }
        bool ok = false;
        snprintf(message, sizeof(message), "NO ANSWER FROM THE HUB");
        fetch_result_t result;
        if (fetch_post(url, settings->device_key, MAX_ANSWER_BODY, UI_REQUEST_TIMEOUT_MS, &result) == ESP_OK) {
            cJSON *json = result.status == 200 ? cJSON_ParseWithLength(result.body, result.length) : NULL;
            const cJSON *said = cJSON_GetObjectItemCaseSensitive(json, "message");
            if (cJSON_IsString(said)) {
                ok = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(json, "ok"));
                snprintf(message, sizeof(message), "%s", said->valuestring);
            } else {
                snprintf(message, sizeof(message), "HUB ANSWERED %d", result.status);
            }
            cJSON_Delete(json);
            free(result.body);
        }
        ESP_LOGI(TAG, "%s: %s", key[0] ? key : "new session", message);
        lvgl_port_lock(0);
        show_result(key, ok, message);
        lvgl_port_unlock();
    }
}

/* POST /screen?on=0 (pages.c): the panel dark and deaf to touch, LEDs dark too, whatever the sessions do;
 * on=1 hands the backlight back to its usual rule, lit for WAKE_MS first as after a touch. */
static void set_screen_off(bool off) {
    lvgl_port_lock(0);
    screen_off = off;
    lv_indev_reset(NULL, NULL); /* a press under way is dropped, not finished later */
    lv_indev_enable(NULL, !off);
    if (!off) lv_display_trigger_activity(NULL);
    backlight_timer(NULL); /* now, not at its next tick */
    lvgl_port_unlock();
    leds_dark(off);
    ESP_LOGI(TAG, "screen %s", off ? "off" : "on");
}

static bool screen_is_off(void) { return screen_off; }

/* setup.c's line for the screen: how to reach the settings page. */
static void show_setup(const char *detail) { show_link(UI_LINK_SETUP, detail); }

void app_main(void) {
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ESP_ERROR_CHECK(nvs_flash_init());
    }
    settings_load(); /* secrets.ini's, with what has been stored on the board over them */
    const settings_t *settings = settings_get();
    session.bearer = settings->device_key;

    request_queue = xQueueCreate(2, KEY_LEN);
    ESP_ERROR_CHECK(board_init(settings->rotate_180));
    settings_zone(NULL); /* the hub's clock is shown in it */
    lvgl_port_lock(0);
    ui_init(antonio_start, (size_t)(antonio_end - antonio_start));
    ui_set_link(UI_LINK_WIFI, settings->wifi_ssid);
    ui_set_focus_handler(on_request);
    ui_set_new_handler(on_new);
    lv_timer_create(backlight_timer, 1000, NULL);
    lvgl_port_unlock();
    vTaskDelay(pdMS_TO_TICKS(200)); /* let the first frame land before lighting the panel */
    board_backlight(true);
    backlight_on = true;

    ESP_ERROR_CHECK(wifi_start(settings->wifi_ssid, settings->wifi_password, settings->hostname));
    httpd_handle_t http;
    device_http_set_key(settings->device_key);
    ESP_ERROR_CHECK(device_http_start(settings->hostname, &http));
    ESP_ERROR_CHECK(ota_start(http, OTA_CONFIRM_SECONDS));
    static const pages_screen_t screen = {.set_off = set_screen_off, .is_off = screen_is_off};
    ESP_ERROR_CHECK(pages_start(http, settings->hostname, &screen));
    ESP_ERROR_CHECK(settings_start(http));
    ESP_ERROR_CHECK(setup_start(http, show_setup));
    if (settings->leds_gpio >= 0) {
        err = leds_start(http, settings->leds_gpio, settings->leds_reversed); /* the optional LEDs: never worth stopping the panel for */
        if (err != ESP_OK) ESP_LOGW(TAG, "leds: %s", esp_err_to_name(err));
    }

    xTaskCreatePinnedToCore(fetch_task, "fetch", 12 * 1024, NULL, 3, NULL, 0);
    xTaskCreatePinnedToCore(request_task, "request", 8 * 1024, NULL, 3, NULL, 0);
}
