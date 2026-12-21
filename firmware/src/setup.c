#include "setup.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "device_http.h"
#include "esp_log.h"
#include "esp_lvgl_port.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "settings.h"
#include "setup_rules.h"
#include "ui_wifi.h"
#include "wifi.h"

static const char *TAG = "setup";

#define MAX_FORM 3072            /* every field at its longest, each byte as %XX */
#define SCAN_EVERY_US (15 * 1000000LL) /* a fresh list of networks for a page asked for at least this long after the last */
#define DNS_PORT 53
#define LIST_EVERY_US (10 * 1000000LL) /* the list on the screen: as often as this, while it shows */

static volatile bool s_active; /* written by setup's task, read by the server's */
static int s_dns = -1;
static uint8_t *s_dns_buf; /* a query and its answer, only while there is an access point to ask on */
#define DNS_QUERY_MAX 512
#define DNS_ANSWER_MAX (DNS_QUERY_MAX + 16)
static char s_ap_name[24];
static void (*s_show)(void);
static httpd_handle_t s_server;
static QueueHandle_t s_choices;
static int64_t s_scanned_us = -SCAN_EVERY_US;

bool setup_active(void) { return s_active; }

/* --- the page ------------------------------------------------------------ */

typedef struct {
    const char *value, *label;
} option_t;
static const option_t ORIENTATION[] = {{"0", "Normal"}, {"1", "Upside down"}, {0}};
static const option_t LEDS[] = {{"-1", "Off"}, {"6", "On"}, {0}};
static const option_t LED_ORDER[] = {{"0", "First LED on the left"}, {"1", "First LED on the right"}, {0}};

/* What the form asks for, in its order: typed in, or one of `choices`. */
static const struct {
    setting_t which;
    const char *label, *type, *hint;
    const option_t *choices;
} FIELDS[] = {
    {SETTING_WIFI_SSID, "Wi-Fi network", "text", "2.4 GHz: the board has no 5 GHz radio"},
    {SETTING_WIFI_PASSWORD, "Wi-Fi password", "password", "8 to 63 characters"},
    {SETTING_HUB_URL, "The hub's address", "text", "http://its-machine.local:8767, or http://its-address:8767"},
    {SETTING_DEVICE_KEY, "The hub's device key", "password", "what ~/.config/agent-control/device_key holds on the hub's machine"},
    {SETTING_TIMEZONE, "Time zone", "text", "auto takes the hub's; or a POSIX TZ string, such as CET-1CEST,M3.5.0,M10.5.0/3"},
    {SETTING_HOSTNAME, "This board's name on the network", "text", "letters, digits and hyphens: it is then http://name.local/"},
    {SETTING_ROTATE_180, "Screen orientation", NULL, "choose upside down if your case holds the board with its USB sockets at the top", ORIENTATION},
    {SETTING_LEDS_GPIO, "Status LEDs", NULL, "optional: three WS2812B LEDs that you have wired to the AD pin (GPIO 6) of the Sensor header", LEDS},
    {SETTING_LEDS_REVERSED, "Status LED order", NULL, "seen from the front", LED_ORDER},
};
#define N_FIELDS (sizeof(FIELDS) / sizeof(FIELDS[0]))

static const char *label_of(setting_t which) {
    for (size_t i = 0; i < N_FIELDS; i++) {
        if (FIELDS[i].which == which) return FIELDS[i].label;
    }
    return setting_name(which);
}

/* Chunks of the page, sent as they come; after the first that fails, none. */
typedef struct {
    httpd_req_t *req;
    esp_err_t err;
} page_t;

static void say(page_t *p, const char *html) {
    if (!html[0]) return; /* an empty chunk ends the page */
    if (p->err == ESP_OK) p->err = httpd_resp_send_chunk(p->req, html, HTTPD_RESP_USE_STRLEN);
}

static void say_text(page_t *p, const char *text) {
    char html[6 * SETTING_TEXT_MAX]; /* every byte at its longest reference, "&quot;" */
    html_escape(text, html, sizeof(html));
    say(p, html);
}

static const char HEAD[] =
    "<!DOCTYPE html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
    "<title>Agent Control</title><style>"
    "body{font:16px system-ui,sans-serif;background:#000;color:#f2e8d8;max-width:32em;margin:auto;padding:1em}"
    "h1{color:#f6a35c;font-size:1.4em;letter-spacing:.05em}p.bad{color:#ff7b6b}p.ok{color:#8fd694}"
    "label{display:block;margin-top:1em;color:#c9a6d8}small{display:block;color:#9a9087}"
    "input,select{display:block;width:100%;box-sizing:border-box;margin:.3em 0;padding:.55em;font-size:1em;border:0;border-radius:.4em}"
    "hr{margin:1.5em 0 0;border:0;border-top:1px solid #554d44}code{color:#f2e8d8}form{overflow:hidden}button{float:right;margin-top:1.5em;padding:.7em 2.2em;font-size:1em;border:0;"
    "border-radius:2em;background:#f6a35c;color:#000}"
    "</style></head><body><h1>AGENT CONTROL: ";

/* A choice: `now` is chosen, or with "" "unchanged", which is sent as nothing. A value that is not one of the
 * choices (another GPIO for the LEDs, from secrets.ini) is offered as it is. */
static void say_choices(page_t *p, const char *name, const option_t *choices, const char *now) {
    say(p, "<select name=");
    say(p, name);
    say(p, ">");
    bool listed = false;
    for (const option_t *c = choices; c->value; c++) listed |= strcmp(now, c->value) == 0;
    if (!listed) {
        say(p, "<option value='");
        say_text(p, now);
        say(p, "' selected>");
        say_text(p, now[0] ? now : "unchanged");
        say(p, "</option>");
    }
    for (const option_t *c = choices; c->value; c++) {
        say(p, "<option value='");
        say(p, c->value);
        say(p, strcmp(now, c->value) == 0 ? "' selected>" : "'>");
        say(p, c->label);
        say(p, "</option>");
    }
    say(p, "</select>");
}

/* The page: `problem` (a line, or NULL) at the top, then the form. */
static esp_err_t send_page(httpd_req_t *req, const char *status, const char *problem) {
    const settings_t *stored = settings_stored();
    bool keyed = device_http_has_key();
    char text[SETTING_TEXT_MAX];
    page_t p = {.req = req};
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    say(&p, HEAD);
    say_text(&p, settings_get()->hostname);
    say(&p, "</h1>");
    if (problem) {
        say(&p, "<p class=bad>");
        say_text(&p, problem);
        say(&p, "</p>");
    } else if (s_active && stored->wifi_ssid[0]) {
        say(&p, "<p class=bad>It has not joined its Wi-Fi network: check the network's name and password.</p>");
    }
    say(&p, "<form method=post action='/'>");
    for (size_t i = 0; i < N_FIELDS; i++) {
        const char *now = setting_get(stored, FIELDS[i].which, text);
        /* With a device key, what it holds is not shown: GET /settings, with the key, says. */
        bool shown = !keyed && !setting_secret(FIELDS[i].which);
        say(&p, "<label>");
        say_text(&p, FIELDS[i].label);
        if (FIELDS[i].choices) {
            say_choices(&p, setting_name(FIELDS[i].which), FIELDS[i].choices, shown ? now : "");
        } else {
            say(&p, "<input autocapitalize=off autocomplete=off spellcheck=false name=");
            say(&p, setting_name(FIELDS[i].which));
            say(&p, " type=");
            say(&p, FIELDS[i].type);
            if (FIELDS[i].which == SETTING_WIFI_SSID) say(&p, " list=networks");
            say(&p, " value='");
            say_text(&p, shown ? now : "");
            say(&p, "' placeholder='");
            say_text(&p, !shown && now[0] ? "unchanged" : "");
            say(&p, "'>");
        }
        say(&p, "</label><small>");
        say_text(&p, keyed && FIELDS[i].which == SETTING_DEVICE_KEY ? "only if the hub has a new one" : FIELDS[i].hint);
        say(&p, "</small>");
    }
    wifi_network_t networks[UI_WIFI_NETWORKS];
    int n = wifi_networks(networks, UI_WIFI_NETWORKS);
    say(&p, "<datalist id=networks>");
    for (int i = 0; i < n; i++) {
        say(&p, "<option value='");
        say_text(&p, networks[i].name);
        say(&p, "'>");
    }
    say(&p, "</datalist>");
    if (keyed) {
        say(&p, "<p>Anything you leave empty or unchanged above stays as it is.</p><hr>"
                "<label>Password for this page<input name=current_key type=password required autocomplete=current-password></label>"
                "<small>This is the device key that the display and the hub share, so that nobody else on your network can "
                "change these settings. To see it, run this on the hub's machine:<br><code>cat ~/.config/agent-control/device_key</code></small>");
    }
    say(&p, "<button>Save</button></form></body></html>");
    if (p.err == ESP_OK) p.err = httpd_resp_send_chunk(req, NULL, 0);
    return p.err;
}

static esp_err_t page_handler(httpd_req_t *req) {
    if (s_active && esp_timer_get_time() - s_scanned_us > SCAN_EVERY_US) { /* for the next page: this one shows the last */
        s_scanned_us = esp_timer_get_time();
        wifi_scan();
    }
    return send_page(req, "200 OK", NULL);
}

static esp_err_t saved_page(httpd_req_t *req, bool restarting) {
    page_t p = {.req = req};
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    say(&p, HEAD);
    say_text(&p, settings_get()->hostname);
    say(&p, "</h1><p class=ok>Saved.</p>");
    if (restarting) {
        say(&p, "<p>It restarts now and joins ");
        say_text(&p, settings_stored()->wifi_ssid);
        say(&p, ". If it cannot within a minute, it opens its own network again, so that this page can put it right.</p>");
    }
    say(&p, "</body></html>");
    if (p.err == ESP_OK) p.err = httpd_resp_send_chunk(req, NULL, 0);
    return p.err;
}

static esp_err_t form_handler(httpd_req_t *req) {
    char *body;
    esp_err_t err = device_http_read_body(req, MAX_FORM, &body);
    if (err == ESP_ERR_INVALID_SIZE) return send_page(req, "413 Content Too Large", "That form was too long to be this page's.");
    if (err != ESP_OK) return err == ESP_ERR_NO_MEM ? httpd_resp_send_500(req) : ESP_FAIL;

    char why[160] = "";
    if (device_http_has_key()) {
        char key[AC_DEVICE_KEY_MAX + 2];
        if (form_value(body, "current_key", key, sizeof(key)) != FORM_FOUND || !device_http_key_matches(key)) {
            free(body);
            return send_page(req, "401 Unauthorized", "That password is not right, so nothing was changed. It is the device key: see the bottom of this page.");
        }
    }
    char (*given)[SETTING_TEXT_MAX + 1] = malloc(N_FIELDS * sizeof(*given)); /* a byte over the longest, so a longer one is caught */
    if (!given) {
        free(body);
        return httpd_resp_send_500(req);
    }
    const char *values[SETTING_COUNT] = {0};
    const settings_t *stored = settings_stored();
    char text[SETTING_TEXT_MAX];
    for (size_t i = 0; i < N_FIELDS && !why[0]; i++) {
        setting_t which = FIELDS[i].which;
        form_result_t got = form_value(body, setting_name(which), given[i], sizeof(given[i]));
        if (got == FORM_BAD) snprintf(why, sizeof(why), "%s: too long, or not readable.", label_of(which));
        else if (got == FORM_FOUND && given[i][0]) values[which] = given[i]; /* empty: kept as it is */
        else if (!setting_get(stored, which, text)[0]) snprintf(why, sizeof(why), "%s: the board needs one.", label_of(which));
    }
    free(body);
    uint32_t changed;
    setting_t bad;
    char problem[96];
    if (!why[0] && !settings_update(values, &changed, &bad, problem, sizeof(problem))) {
        snprintf(why, sizeof(why), "%s: %s.", bad == SETTING_COUNT ? "The settings" : label_of(bad), problem);
    }
    free(given);
    if (why[0]) return send_page(req, "400 Bad Request", why);
    bool restarting = settings_restart_needed();
    err = saved_page(req, restarting);
    if (restarting) device_http_restart_soon();
    return err;
}

/* In setup mode, every page the board does not have leads to its settings page: that is how a phone that
 * joins its network finds out that it must sign in, and where. */
static esp_err_t not_found(httpd_req_t *req, httpd_err_code_t code) {
    if (!s_active) return httpd_resp_send_err(req, code, NULL);
    httpd_resp_set_status(req, "302 Found");
    httpd_resp_set_hdr(req, "Location", "http://" WIFI_AP_ADDRESS "/");
    return httpd_resp_sendstr(req, "the settings page is at http://" WIFI_AP_ADDRESS "/\n"); /* iOS wants a body */
}

/* --- setup mode ---------------------------------------------------------- */

static void begin(void) {
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    snprintf(s_ap_name, sizeof(s_ap_name), "AGENT-CONTROL-%02X%02X", mac[4], mac[5]);
    s_active = true; /* also when the access point will not start: no trying again every second */
    s_scanned_us = esp_timer_get_time();
    wifi_scan();
    if (wifi_ap_start(s_ap_name) != ESP_OK) return;
    s_dns_buf = malloc(DNS_QUERY_MAX + DNS_ANSWER_MAX);
    s_dns = s_dns_buf ? socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP) : -1;
    struct sockaddr_in at = {.sin_family = AF_INET, .sin_port = htons(DNS_PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (s_dns < 0 || bind(s_dns, (struct sockaddr *)&at, sizeof(at)) != 0) { /* phones then find the page by the screen's address */
        ESP_LOGW(TAG, "no DNS on port %d", DNS_PORT);
        if (s_dns >= 0) close(s_dns);
        s_dns = -1;
    }
}

/* The screen in setup mode: the networks to choose from, with the phone's way in under them. */
static void open_panel(void) {
    char note[96];
    snprintf(note, sizeof(note), "OR FROM A PHONE: JOIN WI-FI %s, THEN OPEN %s", s_ap_name, WIFI_AP_ADDRESS);
    s_show();
    lvgl_port_lock(0);
    ui_wifi_show(note);
    lvgl_port_unlock();
}

/* A scan's networks onto the screen, and the next scan. None while a phone is on the board's own network: the
 * radio leaves that network's channel to look at the others. */
static void refresh_panel(void) {
    wifi_network_t heard[UI_WIFI_NETWORKS];
    ui_network_t shown[UI_WIFI_NETWORKS];
    int n = wifi_networks(heard, UI_WIFI_NETWORKS);
    for (int i = 0; i < n; i++) {
        memcpy(shown[i].name, heard[i].name, sizeof(shown[i].name));
        shown[i].bars = heard[i].rssi >= -55 ? 4 : heard[i].rssi >= -67 ? 3 : heard[i].rssi >= -78 ? 2 : 1;
    }
    lvgl_port_lock(0);
    bool listing = ui_wifi_listing();
    if (listing) ui_wifi_set_networks(shown, n);
    lvgl_port_unlock();
    if (listing && esp_timer_get_time() - s_scanned_us > LIST_EVERY_US && wifi_ap_clients() == 0) {
        s_scanned_us = esp_timer_get_time();
        wifi_scan();
    }
}

/* --- a network chosen on the screen ---------------------------------------- */

typedef struct {
    char name[AC_WIFI_SSID_MAX + 1], password[AC_WIFI_PASSWORD_MAX + 1];
} choice_t;
_Static_assert(UI_WIFI_NAME_MAX == AC_WIFI_SSID_MAX && UI_WIFI_PASSWORD_MAX == AC_WIFI_PASSWORD_MAX &&
               UI_WIFI_PASSWORD_MIN == AC_WIFI_PASSWORD_MIN, "the keyboard's bounds are the settings'");

/* JOIN, from LVGL's task. One at a time: the keyboard takes nothing more until it is answered. */
static void on_choice(const char *name, const char *password) {
    choice_t choice;
    snprintf(choice.name, sizeof(choice.name), "%s", name);
    snprintf(choice.password, sizeof(choice.password), "%s", password);
    xQueueSend(s_choices, &choice, 0);
    memset(&choice, 0, sizeof(choice));
}

typedef struct {
    const choice_t *choice;
    bool stored;
    SemaphoreHandle_t done;
} store_t;

/* On the HTTP server's task, the only one that writes the settings (settings.c). */
static void store(void *arg) {
    store_t *s = arg;
    const char *values[SETTING_COUNT] = {[SETTING_WIFI_SSID] = s->choice->name, [SETTING_WIFI_PASSWORD] = s->choice->password};
    uint32_t changed;
    setting_t bad;
    char why[96];
    s->stored = settings_update(values, &changed, &bad, why, sizeof(why));
    if (!s->stored) ESP_LOGW(TAG, "Wi-Fi not stored: %s", why);
    xSemaphoreGive(s->done);
}

static bool store_choice(const choice_t *choice) {
    store_t s = {.choice = choice, .done = xSemaphoreCreateBinary()};
    if (!s.done) return false;
    if (httpd_queue_work(s_server, store, &s) == ESP_OK) xSemaphoreTake(s.done, portMAX_DELAY);
    vSemaphoreDelete(s.done);
    return s.stored;
}

/* Joined first and stored after, so that what is stored is known to work; then a restart onto it. */
static void take_choice(void) {
    choice_t choice;
    if (xQueueReceive(s_choices, &choice, 0) != pdTRUE) return;
    static const char *const SAID[] = {
        [WIFI_JOINED] = "JOINED. RESTARTING...",
        [WIFI_WRONG_PASSWORD] = "WRONG PASSWORD",
        [WIFI_NOT_FOUND] = "THAT NETWORK DID NOT ANSWER",
        [WIFI_NOT_JOINED] = "COULD NOT JOIN: TRY AGAIN, OR RESTART THE ROUTER",
    };
    wifi_join_t result = wifi_join(choice.name, choice.password);
    bool ok = result == WIFI_JOINED;
    const char *said = SAID[result];
    if (ok && !store_choice(&choice)) {
        ok = false;
        said = "JOINED, BUT IT COULD NOT BE STORED";
    }
    memset(&choice, 0, sizeof(choice));
    lvgl_port_lock(0);
    ui_wifi_set_result(ok, said);
    lvgl_port_unlock();
    if (ok) {
        device_http_restart_soon();
        vTaskDelay(portMAX_DELAY); /* setup mode stays up, saying so, until then */
    }
}

static void end(void) {
    wifi_ap_stop();
    if (s_dns >= 0) close(s_dns);
    s_dns = -1;
    free(s_dns_buf);
    s_dns_buf = NULL;
    s_active = false;
    lvgl_port_lock(0);
    ui_wifi_hide();
    lvgl_port_unlock();
}

/* One DNS query answered, if one comes within a second. */
static void answer_dns(void) {
    uint8_t *query = s_dns_buf, *answer = s_dns_buf + DNS_QUERY_MAX;
    fd_set ready;
    FD_ZERO(&ready);
    FD_SET(s_dns, &ready);
    struct timeval wait = {.tv_sec = 1};
    if (select(s_dns + 1, &ready, NULL, NULL, &wait) <= 0) return;
    struct sockaddr_in from;
    socklen_t from_len = sizeof(from);
    int n = recvfrom(s_dns, query, DNS_QUERY_MAX, 0, (struct sockaddr *)&from, &from_len);
    if (n <= 0) return;
    size_t length = dns_answer(query, (size_t)n, inet_addr(WIFI_AP_ADDRESS), answer, DNS_ANSWER_MAX);
    if (length) sendto(s_dns, answer, length, 0, (struct sockaddr *)&from, from_len);
}

static void setup_task(void *arg) {
    (void)arg;
    bool no_network = !settings_get()->wifi_ssid[0];
    while (true) {
        bool connected = wifi_connected();
        if (!s_active && !connected && !wifi_ever_connected() &&
            (no_network || esp_timer_get_time() >= SETUP_AFTER_S * 1000000LL)) {
            if (no_network) ESP_LOGI(TAG, "no Wi-Fi network set: setup mode");
            else ESP_LOGI(TAG, "not on Wi-Fi %d s after starting: setup mode", SETUP_AFTER_S);
            begin();
            open_panel();
        } else if (s_active && connected) {
            ESP_LOGI(TAG, "on Wi-Fi: setup mode over");
            end();
        }
        if (s_active) {
            take_choice();
            refresh_panel();
        }
        if (s_dns >= 0) answer_dns();
        else vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

esp_err_t setup_start(httpd_handle_t server, void (*show)(void)) {
    s_show = show;
    s_server = server;
    s_choices = xQueueCreate(1, sizeof(choice_t));
    if (!s_choices) return ESP_ERR_NO_MEM;
    lvgl_port_lock(0);
    ui_wifi_set_handler(on_choice);
    lvgl_port_unlock();
    const httpd_uri_t uris[] = {
        {.uri = "/", .method = HTTP_GET, .handler = page_handler},
        {.uri = "/", .method = HTTP_POST, .handler = form_handler},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        esp_err_t err = httpd_register_uri_handler(server, &uris[i]);
        if (err != ESP_OK) return err;
    }
    esp_err_t err = httpd_register_err_handler(server, HTTPD_404_NOT_FOUND, not_found);
    if (err != ESP_OK) return err;
    return xTaskCreatePinnedToCore(setup_task, "setup", 6144, NULL, 2, NULL, 0) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
}
