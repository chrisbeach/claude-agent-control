#include "wifi.h"

#include <string.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

static const char *TAG = "wifi";
static EventGroupHandle_t events;
#define CONNECTED_BIT BIT0
#define EVER_CONNECTED_BIT BIT1
#define JOIN_FAILED_BIT BIT2 /* wifi_join(): this attempt is over */

/* After a drop or a failed attempt the next one waits RETRY_FIRST_MS, doubling each time to
 * RETRY_LONGEST_MS, and back to the first once an address is had: quick after a blip, without
 * hammering an access point that is down. */
#define RETRY_FIRST_MS 1000
#define RETRY_LONGEST_MS 30000

#define JOIN_TRIES 3 /* one refusal can be the radio's: a wrong password is refused every time */
#define JOIN_WAIT_MS 12000

#define NETWORKS_MAX 16

static esp_timer_handle_t retry_timer;
static uint32_t retry_ms = RETRY_FIRST_MS; /* only the default event loop's task touches it */
static bool have_ssid;
static wifi_config_t station; /* the network being joined */
static volatile bool joining;       /* wifi_join() is at it: a drop is its to deal with */
static volatile uint8_t join_reason; /* why its last attempt failed */
static SemaphoreHandle_t networks_lock;
static wifi_network_t networks[NETWORKS_MAX];
static int n_networks;

static void retry(void *arg) {
    (void)arg;
    esp_wifi_connect();
}

static bool joinable(wifi_auth_mode_t auth) {
    return auth == WIFI_AUTH_WPA2_PSK || auth == WIFI_AUTH_WPA_WPA2_PSK || auth == WIFI_AUTH_WPA3_PSK || auth == WIFI_AUTH_WPA2_WPA3_PSK;
}

/* The networks a scan heard, strongest first (the order the driver gives), each once. A scan that heard
 * nothing (or one the station made for itself) leaves the last list as it was. The lock is only ever
 * held this long, or for a copy of the list. */
static void take_scan(void) {
    static wifi_ap_record_t record; /* off the event loop's small stack */
    xSemaphoreTake(networks_lock, portMAX_DELAY);
    int n = 0;
    while (esp_wifi_scan_get_ap_record(&record) == ESP_OK) { /* each record read is freed */
        const char *name = (const char *)record.ssid;
        bool skip = !name[0] || !joinable(record.authmode); /* a hidden network has no name to offer */
        for (int i = 0; i < n && !skip; i++) skip = strcmp(networks[i].name, name) == 0;
        if (!skip && n < NETWORKS_MAX) {
            memcpy(networks[n].name, name, sizeof(networks[n].name) - 1);
            networks[n].name[sizeof(networks[n].name) - 1] = '\0';
            networks[n++].rssi = record.rssi;
        }
    }
    if (n > 0) n_networks = n; /* with none, nothing was written over the last list */
    xSemaphoreGive(networks_lock);
}

/* On the default event loop's task, which every other event waits behind: nothing here may block. */
static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        if (have_ssid) esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(events, CONNECTED_BIT);
        if (joining) {
            uint8_t reason = ((wifi_event_sta_disconnected_t *)data)->reason;
            if (reason == WIFI_REASON_ASSOC_LEAVE) return; /* the old network, left to join this one */
            join_reason = reason;
            xEventGroupSetBits(events, JOIN_FAILED_BIT);
            return;
        }
        if (!have_ssid || esp_timer_is_active(retry_timer)) return; /* nothing to join, or a retry is already due */
        ESP_LOGW(TAG, "disconnected (reason %d), retrying in %u ms", ((wifi_event_sta_disconnected_t *)data)->reason,
                 (unsigned)retry_ms);
        esp_timer_start_once(retry_timer, (uint64_t)retry_ms * 1000);
        retry_ms = retry_ms * 2 < RETRY_LONGEST_MS ? retry_ms * 2 : RETRY_LONGEST_MS;
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_SCAN_DONE) {
        take_scan();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *event = data;
        ESP_LOGI(TAG, "got ip " IPSTR, IP2STR(&event->ip_info.ip));
        retry_ms = RETRY_FIRST_MS;
        xEventGroupSetBits(events, CONNECTED_BIT | EVER_CONNECTED_BIT);
    }
}

static wifi_config_t station_config(const char *ssid, const char *password) {
    wifi_config_t cfg = {0};
    strncpy((char *)cfg.sta.ssid, ssid, sizeof(cfg.sta.ssid)); /* a name may fill all 32 bytes, with no NUL after it */
    strncpy((char *)cfg.sta.password, password, sizeof(cfg.sta.password) - 1);
    cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    cfg.sta.pmf_cfg.capable = true;
    return cfg;
}

esp_err_t wifi_start(const char *ssid, const char *password, const char *hostname) {
    events = xEventGroupCreate();
    networks_lock = xSemaphoreCreateMutex();
    have_ssid = ssid[0] != '\0';
    const esp_timer_create_args_t retry_args = {.callback = retry, .name = "wifi_retry"};
    ESP_ERROR_CHECK(esp_timer_create(&retry_args, &retry_timer));
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_t *sta = esp_netif_create_default_wifi_sta();
    ESP_ERROR_CHECK(esp_netif_set_hostname(sta, hostname));
    /* The access point's netif, idle until wifi_ap_start(): its DHCP server names the board's page as the
     * captive portal, so a phone that joins opens it (an option only settable before that server starts). */
    static const char portal[] = "http://" WIFI_AP_ADDRESS "/";
    esp_netif_t *ap = esp_netif_create_default_wifi_ap();
    esp_err_t err = esp_netif_dhcps_option(ap, ESP_NETIF_OP_SET, ESP_NETIF_CAPTIVEPORTAL_URI, (void *)portal, strlen(portal));
    if (err != ESP_OK) ESP_LOGW(TAG, "captive portal option: %s", esp_err_to_name(err));

    wifi_init_config_t init_cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init_cfg));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL));

    station = station_config(ssid, password);
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &station));
    /* No modem sleep: asleep, the radio only wakes for the access point's DTIM beacons, so every packet to the
     * board waits up to a beacon interval (~100-300 ms) — once for the TCP handshake of a tap's request, again
     * for the hub's answer, and on every long-poll reply. The board runs off USB, and its backlight draws far more. */
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    return esp_wifi_start();
}

bool wifi_connected(void) {
    return events && (xEventGroupGetBits(events) & CONNECTED_BIT);
}

bool wifi_ever_connected(void) {
    return events && (xEventGroupGetBits(events) & EVER_CONNECTED_BIT);
}

esp_err_t wifi_ap_start(const char *name) {
    wifi_config_t cfg = {.ap = {.channel = 1, .max_connection = 4, .authmode = WIFI_AUTH_OPEN}};
    size_t length = strnlen(name, sizeof(cfg.ap.ssid));
    memcpy(cfg.ap.ssid, name, length);
    cfg.ap.ssid_len = (uint8_t)length;
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_APSTA);
    if (err == ESP_OK) err = esp_wifi_set_config(WIFI_IF_AP, &cfg);
    ESP_LOGI(TAG, "access point %s: %s", name, esp_err_to_name(err));
    return err;
}

esp_err_t wifi_ap_stop(void) {
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_STA);
    ESP_LOGI(TAG, "access point stopped: %s", esp_err_to_name(err));
    return err;
}

int wifi_ap_clients(void) {
    wifi_sta_list_t list;
    return esp_wifi_ap_get_sta_list(&list) == ESP_OK ? list.num : 0;
}

void wifi_scan(void) {
    esp_err_t err = esp_wifi_scan_start(NULL, false); /* WIFI_EVENT_SCAN_DONE when it is over */
    if (err != ESP_OK) ESP_LOGI(TAG, "no scan now: %s", esp_err_to_name(err));
}

int wifi_networks(wifi_network_t *found, int max) {
    xSemaphoreTake(networks_lock, portMAX_DELAY);
    int n = n_networks < max ? n_networks : max;
    memcpy(found, networks, (size_t)n * sizeof(networks[0]));
    xSemaphoreGive(networks_lock);
    return n;
}

static wifi_join_t outcome(uint8_t reason) {
    switch (reason) {
    case WIFI_REASON_AUTH_EXPIRE:
    case WIFI_REASON_MIC_FAILURE:
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_HANDSHAKE_TIMEOUT: return WIFI_WRONG_PASSWORD;
    case WIFI_REASON_NO_AP_FOUND:
    case WIFI_REASON_NO_AP_FOUND_W_COMPATIBLE_SECURITY:
    case WIFI_REASON_NO_AP_FOUND_IN_AUTHMODE_THRESHOLD: return WIFI_NOT_FOUND;
    default: return WIFI_NOT_JOINED;
    }
}

wifi_join_t wifi_join(const char *ssid, const char *password) {
    wifi_config_t next = station_config(ssid, password);
    joining = true; /* from here no retry is set, and any that was is stopped */
    esp_timer_stop(retry_timer);
    esp_wifi_scan_stop();
    esp_wifi_disconnect();
    vTaskDelay(pdMS_TO_TICKS(300)); /* its event, if there is one, is not this attempt's */
    wifi_join_t result = WIFI_NOT_JOINED;
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &next);
    for (int i = 0; i < JOIN_TRIES && err == ESP_OK && result != WIFI_JOINED; i++) {
        xEventGroupClearBits(events, CONNECTED_BIT | JOIN_FAILED_BIT);
        err = esp_wifi_connect();
        if (err != ESP_OK) break;
        EventBits_t bits = xEventGroupWaitBits(events, CONNECTED_BIT | JOIN_FAILED_BIT, pdFALSE, pdFALSE, pdMS_TO_TICKS(JOIN_WAIT_MS));
        if (bits & CONNECTED_BIT) result = WIFI_JOINED;
        else if (bits & JOIN_FAILED_BIT) result = outcome(join_reason);
        else result = WIFI_NOT_JOINED; /* joined, perhaps, but given no address */
        ESP_LOGI(TAG, "joining %s, attempt %d: %s (reason %d)", ssid, i + 1, result == WIFI_JOINED ? "joined" : "failed",
                 bits & JOIN_FAILED_BIT ? join_reason : 0);
        if (result != WIFI_JOINED) {
            esp_wifi_disconnect(); /* also what is still under way */
            vTaskDelay(pdMS_TO_TICKS(300));
        }
    }
    if (err != ESP_OK) ESP_LOGW(TAG, "joining %s: %s", ssid, esp_err_to_name(err));
    if (result == WIFI_JOINED) {
        station = next;
        have_ssid = true;
    } else {
        esp_wifi_set_config(WIFI_IF_STA, &station);
    }
    joining = false;
    if (result == WIFI_JOINED ? !wifi_connected() : have_ssid) { /* dropped again already, or the old network's turn */
        retry_ms = RETRY_FIRST_MS;
        esp_timer_start_once(retry_timer, (uint64_t)retry_ms * 1000);
    }
    return result;
}
