#include "device_http.h"

#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "mdns.h"

static const char *TAG = "http";

#define BEARER_PREFIX "Bearer "
#define PREFIX_LEN (sizeof(BEARER_PREFIX) - 1)

static char s_bearer[DEVICE_KEY_MAX + 1]; /* NUL-padded to the end, as the key from a request is */

esp_err_t device_http_start(const char *bearer, const char *hostname, httpd_handle_t *server) {
    size_t length = strlen(bearer);
    if (length == 0 || length > DEVICE_KEY_MAX) return ESP_ERR_INVALID_ARG;
    memcpy(s_bearer, bearer, length);

    ESP_ERROR_CHECK(mdns_init());
    ESP_ERROR_CHECK(mdns_hostname_set(hostname));
    mdns_instance_name_set("Agent Control display");
    mdns_service_add(NULL, "_http", "_tcp", 80, NULL, 0);

    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.stack_size = 8 * 1024;
    cfg.max_uri_handlers = 12; /* the default is 8: /ota, the five pages.c adds and /leds, with room to spare */
    cfg.recv_wait_timeout = 15;
    cfg.lru_purge_enable = true;
    esp_err_t err = httpd_start(server, &cfg);
    if (err != ESP_OK) return err;
    ESP_LOGI(TAG, "listening on http://%s.local/", hostname);
    return ESP_OK;
}

/* Compares every byte of the key's whole buffer whatever it holds, so how long the check takes says nothing
 * about how much of a guess was right. The header buffer has a byte more than the longest right answer
 * needs: httpd_req_get_hdr_value_str() says ESP_OK for a value that only just did not fit (cut one short),
 * and that cut must still leave a byte past DEVICE_KEY_MAX to differ. */
bool device_http_authorised(httpd_req_t *req) {
    char header[PREFIX_LEN + DEVICE_KEY_MAX + 2] = {0};
    if (httpd_req_get_hdr_value_str(req, "Authorization", header, sizeof(header)) != ESP_OK) return false;
    if (strncmp(header, BEARER_PREFIX, PREFIX_LEN) != 0) return false;
    const char *given = header + PREFIX_LEN; /* NUL from the key's end on */
    unsigned char differ = 0;
    for (size_t i = 0; i < sizeof(s_bearer); i++) differ |= (unsigned char)(given[i] ^ s_bearer[i]);
    return differ == 0;
}

esp_err_t device_http_refuse(httpd_req_t *req) {
    httpd_resp_set_status(req, "401 Unauthorized");
    return httpd_resp_sendstr(req, "bad or missing bearer token\n");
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
