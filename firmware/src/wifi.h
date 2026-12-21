#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

/* Joins the configured network and keeps re-joining whenever it drops, waiting 1 s after a drop
 * and twice as long after each failed attempt, up to 30 s. An empty `ssid` joins nothing (a board
 * not set up yet). `hostname` is what the router (DHCP) and mDNS see. */
esp_err_t wifi_start(const char *ssid, const char *password, const char *hostname);
bool wifi_connected(void);
bool wifi_ever_connected(void); /* since this boot */

/* An open access point called `name` beside the station, which goes on trying its own network
 * meanwhile: the board at WIFI_AP_ADDRESS, handing out addresses (and itself as the DNS server,
 * and as the captive portal, RFC 8910) to whoever joins. Stopped again by wifi_ap_stop(). */
#define WIFI_AP_ADDRESS "192.168.4.1" /* ESP-IDF's default for its access point's netif */
esp_err_t wifi_ap_start(const char *name);
esp_err_t wifi_ap_stop(void);

int wifi_ap_clients(void); /* how many have joined it */

/* Looks for networks in the background; wifi_networks() then gives those it heard that this board can
 * join (a WPA2 or WPA3 password: not open ones, nor a company's with user names), strongest first, up to
 * `max` of them. A scan cannot start while the station is joining: the list is then the last scan's. */
typedef struct {
    char name[33];
    int8_t rssi; /* dBm */
} wifi_network_t;
void wifi_scan(void);
int wifi_networks(wifi_network_t *found, int max);

/* Joins another network now, in place of the one wifi_start() was given, and stays on it. When that fails
 * the board goes back to trying the old one. Waits for the outcome, up to JOIN_TRIES * JOIN_WAIT_MS. */
typedef enum {
    WIFI_JOINED,
    WIFI_WRONG_PASSWORD,
    WIFI_NOT_FOUND, /* not heard, or not with a WPA2 or WPA3 password */
    WIFI_NOT_JOINED, /* anything else: no address from the router, say */
} wifi_join_t;
wifi_join_t wifi_join(const char *ssid, const char *password);
