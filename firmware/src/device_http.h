/* The board's own small HTTP server, on port 80 and announced over mDNS as <hostname>.local.
 * It holds no pages itself: ota.c, pages.c and leds.c each add theirs to the handle it gives,
 * and every page that changes or shows anything checks the bearer with device_http_authorised(). */
#pragma once

#include <stdbool.h>

#include "cJSON.h"
#include "esp_err.h"
#include "esp_http_server.h"

/* The longest device key there is: tools/board_settings.py lets secrets.ini hold 1 to 128 characters.
 * Every buffer that holds the key, or an Authorization header with it, is sized from this. */
#define DEVICE_KEY_MAX 128

/* Starts mDNS and the server, checking bearers against `bearer` (the hub's device key, kept as a copy):
 * ESP_ERR_INVALID_ARG when that is empty or longer than DEVICE_KEY_MAX. */
esp_err_t device_http_start(const char *bearer, const char *hostname, httpd_handle_t *server);

/* Whether the request carries "Authorization: Bearer <the device key>". */
bool device_http_authorised(httpd_req_t *req);

/* The plain-text 401 a page answers when device_http_authorised() says no. */
esp_err_t device_http_refuse(httpd_req_t *req);

/* Answers with `json` (which it deletes) and the given status line, e.g. "200 OK". */
esp_err_t device_http_send_json(httpd_req_t *req, const char *status, cJSON *json);
