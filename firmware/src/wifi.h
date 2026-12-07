#pragma once

#include <stdbool.h>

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

/* Looks for networks in the background; wifi_networks() then lists the names it heard, strongest
 * first, up to `max` of them, each in 33 bytes. A scan cannot start while the station is joining:
 * the list is then the last scan's. */
void wifi_scan(void);
int wifi_networks(char names[][33], int max);
