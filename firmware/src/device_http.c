#include "device_http.h"

#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "mdns.h"

static const char *TAG = "http";

#define BEARER_PREFIX "Bearer "
#define PREFIX_LEN (sizeof(BEARER_PREFIX) - 1)

static char s_bearer[AC_DEVICE_KEY_MAX + 1]; /* NUL-padded to the end, as a key that is checked is */
static esp_timer_handle_t s_restart_timer;

static void restart(void *arg) {
    (void)arg;
    ESP_LOGI(TAG, "restarting");
    esp_restart();
}

esp_err_t device_http_start(const char *hostname, httpd_handle_t *server) {
    const esp_timer_create_args_t restart_args = {.callback = restart, .name = "restart"};
    ESP_ERROR_CHECK(esp_timer_create(&restart_args, &s_restart_timer));
    ESP_ERROR_CHECK(mdns_init());
    ESP_ERROR_CHECK(mdns_hostname_set(hostname));
    mdns_instance_name_set("Agent Control display");
    mdns_service_add(NULL, "_http", "_tcp", 80, NULL, 0);

    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.stack_size = 8 * 1024;
    cfg.max_uri_handlers = 16; /* the default is 8: /ota, pages.c's five, /leds and settings.c's two, with room to spare */
    cfg.recv_wait_timeout = 15;
    cfg.lru_purge_enable = true;
    esp_err_t err = httpd_start(server, &cfg);
    if (err != ESP_OK) return err;
    ESP_LOGI(TAG, "listening on http://%s.local/", hostname);
    return ESP_OK;
}

void device_http_set_key(const char *key) {
    memset(s_bearer, 0, sizeof(s_bearer));
    strncpy(s_bearer, key, sizeof(s_bearer) - 1);
}

bool device_http_has_key(void) { return s_bearer[0] != '\0'; }

/* Compares every byte of the key's whole buffer whatever it holds, so how long the check takes says nothing
 * about how much of a guess was right. A guess longer than any key fills the last byte, which no key does. */
bool device_http_key_matches(const char *given) {
    char padded[sizeof(s_bearer)] = {0};
    memcpy(padded, given, strnlen(given, sizeof(padded)));
    unsigned char differ = 0;
    for (size_t i = 0; i < sizeof(s_bearer); i++) differ |= (unsigned char)(padded[i] ^ s_bearer[i]);
    return device_http_has_key() && differ == 0;
}

/* The header buffer has a byte more than the longest right answer needs: httpd_req_get_hdr_value_str() says
 * ESP_OK for a value that only just did not fit (cut one short), and that cut must still be too long a key. */
bool device_http_authorised(httpd_req_t *req) {
    char header[PREFIX_LEN + AC_DEVICE_KEY_MAX + 2] = {0};
    if (httpd_req_get_hdr_value_str(req, "Authorization", header, sizeof(header)) != ESP_OK) return false;
    if (strncmp(header, BEARER_PREFIX, PREFIX_LEN) != 0) return false;
    return device_http_key_matches(header + PREFIX_LEN);
}

esp_err_t device_http_refuse(httpd_req_t *req) {
    httpd_resp_set_status(req, "401 Unauthorized");
    return httpd_resp_sendstr(req, device_http_has_key() ? "bad or missing bearer token\n"
                                                         : "this board has no device key yet: give it one on its page, /\n");
}

esp_err_t device_http_send_json(httpd_req_t *req, const char *status, cJSON *json) {
    char *text = cJSON_PrintUnformatted(json);
    cJSON_Delete(json);
    if (!text) return httpd_resp_send_500(req);
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "application/json");
    esp_err_t err = httpd_resp_send(req, text, HTTPD_RESP_USE_STRLEN);
    free(text);
    return err;
}

esp_err_t device_http_read_body(httpd_req_t *req, size_t max, char **body) {
    if (req->content_len > max) return ESP_ERR_INVALID_SIZE;
    char *buf = malloc(req->content_len + 1);
    if (!buf) return ESP_ERR_NO_MEM;
    size_t got = 0;
    for (int timeouts = 0; got < req->content_len && timeouts < 3;) { /* each wait is recv_wait_timeout long */
        int n = httpd_req_recv(req, buf + got, req->content_len - got);
        if (n == HTTPD_SOCK_ERR_TIMEOUT) timeouts++;
        else if (n <= 0) break;
        else got += (size_t)n;
    }
    if (got < req->content_len) {
        free(buf);
        return ESP_FAIL;
    }
    buf[got] = '\0';
    *body = buf;
    return ESP_OK;
}

void device_http_restart_soon(void) {
    esp_timer_start_once(s_restart_timer, 700 * 1000); /* let the answer leave first */
}
