#include "device_http.h"

#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "mdns.h"

static const char *TAG = "http";

static const char *s_bearer;

esp_err_t device_http_start(const char *bearer, const char *hostname, httpd_handle_t *server) {
    s_bearer = bearer;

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

bool device_http_authorised(httpd_req_t *req) {
    char header[160];
    if (httpd_req_get_hdr_value_str(req, "Authorization", header, sizeof(header)) != ESP_OK) return false;
    if (strncmp(header, "Bearer ", 7) != 0) return false;
    return strcmp(header + 7, s_bearer) == 0;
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
