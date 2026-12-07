/* The board's own small HTTP server, on port 80 and announced over mDNS as <hostname>.local.
 * It holds no pages itself: ota.c, pages.c, leds.c, settings.c and setup.c each add theirs to the
 * handle it gives, and every page that changes or shows anything checks the bearer with
 * device_http_authorised(). */
#pragma once

#include <stdbool.h>

#include "ac_settings.h" /* AC_DEVICE_KEY_MAX: tools/board_settings.py's, which sizes every buffer that holds the key */
#include "cJSON.h"
#include "esp_err.h"
#include "esp_http_server.h"

/* Starts mDNS and the server. Until device_http_set_key() gives it a key, every bearer is refused. */
esp_err_t device_http_start(const char *hostname, httpd_handle_t *server);

/* The key bearers are checked against (kept as a copy); "" for none, when every one is refused.
 * Only from the server's own task (its pages) or before it starts: the pages read it unlocked. */
void device_http_set_key(const char *key);
bool device_http_has_key(void);

/* Whether `given` is the key, in a time that says nothing about how much of it was right. False with no key. */
bool device_http_key_matches(const char *given);

/* Whether the request carries "Authorization: Bearer <the device key>". */
bool device_http_authorised(httpd_req_t *req);

/* The plain-text 401 a page answers when device_http_authorised() says no. */
esp_err_t device_http_refuse(httpd_req_t *req);

/* Answers with `json` (which it deletes) and the given status line, e.g. "200 OK". */
esp_err_t device_http_send_json(httpd_req_t *req, const char *status, cJSON *json);

/* The request's body, NUL-terminated, in `*body` (malloc'd: free() it). ESP_ERR_INVALID_SIZE for one over
 * `max` bytes, which is not read; ESP_FAIL when the client stops sending. */
esp_err_t device_http_read_body(httpd_req_t *req, size_t max, char **body);

/* Restarts the board in a moment, once the answer being sent has left. */
void device_http_restart_soon(void);
