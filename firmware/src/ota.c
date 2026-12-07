#include "ota.h"

#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "device_http.h"
#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"

static const char *TAG = "ota";

#define CHUNK 4096
#define APP_DESC_OFFSET (sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t))
#define APP_DESC_END (APP_DESC_OFFSET + sizeof(esp_app_desc_t))
#define RECV_TIMEOUT_RETRIES 5

static volatile bool s_in_progress;
static esp_timer_handle_t s_rollback_timer;
static esp_timer_handle_t s_restart_timer;

const char *ota_state_name(void) {
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) != ESP_OK) return "unknown";
    switch (state) {
        case ESP_OTA_IMG_NEW: return "new";
        case ESP_OTA_IMG_PENDING_VERIFY: return "pending_verify";
        case ESP_OTA_IMG_VALID: return "valid";
        case ESP_OTA_IMG_INVALID: return "invalid";
        case ESP_OTA_IMG_ABORTED: return "aborted";
        default: return "undefined"; /* flashed over USB, never went through OTA */
    }
}

void ota_sha_hex(const uint8_t sha[32], char out[65]) {
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < 32; i++) {
        out[2 * i] = hex[sha[i] >> 4];
        out[2 * i + 1] = hex[sha[i] & 0xf];
    }
    out[64] = '\0';
}

bool ota_in_progress(void) { return s_in_progress; }

/* Whether the first `length` bytes of an upload are an app image built from this same project (the
 * project() name in CMakeLists.txt), read from the image's own app description: it sits after the
 * image header and the first segment's header. A firmware.bin from another project would be booted
 * as this board's firmware, and whether it ever hands the board back (by rollback) would be up to it;
 * it is refused before any of it is written. When it is refused, `why` says why. */
static bool same_project(const char *image, size_t length, char *why, size_t why_len) {
    const esp_image_header_t *header = (const esp_image_header_t *)image;
    esp_app_desc_t desc;
    if (length < APP_DESC_END || header->magic != ESP_IMAGE_HEADER_MAGIC) {
        snprintf(why, why_len, "not an ESP-IDF app image");
        return false;
    }
    memcpy(&desc, image + APP_DESC_OFFSET, sizeof(desc)); /* the buffer's offset need not suit its alignment */
    if (desc.magic_word != ESP_APP_DESC_MAGIC_WORD) {
        snprintf(why, why_len, "not an ESP-IDF app image (no app description)");
        return false;
    }
    const char *mine = esp_app_get_description()->project_name;
    if (strncmp(desc.project_name, mine, sizeof(desc.project_name)) != 0) {
        snprintf(why, why_len, "image is project \"%.32s\", this board runs \"%.32s\"", desc.project_name, mine);
        return false;
    }
    return true;
}

static esp_err_t send_error(httpd_req_t *req, const char *status, const char *detail) {
    cJSON *json = cJSON_CreateObject();
    cJSON_AddStringToObject(json, "error", detail);
    return device_http_send_json(req, status, json);
}

static void restart_cb(void *arg) {
    (void)arg;
    ESP_LOGI(TAG, "restarting into the new image");
    esp_restart();
}

static esp_err_t ota_handler(httpd_req_t *req) {
    if (!device_http_authorised(req)) return send_error(req, "401 Unauthorized", "bad or missing bearer token");
    if (s_in_progress) return send_error(req, "409 Conflict", "an update is already in progress");

    const esp_partition_t *target = esp_ota_get_next_update_partition(NULL);
    if (!target) return send_error(req, "500 Internal Server Error", "no OTA partition");
    if (req->content_len <= 0) return send_error(req, "400 Bad Request", "empty body");
    if ((uint32_t)req->content_len > target->size) return send_error(req, "413 Payload Too Large", "image larger than the slot");

    char *buf = malloc(CHUNK);
    if (!buf) return send_error(req, "500 Internal Server Error", "out of memory");

    s_in_progress = true;
    ESP_LOGI(TAG, "receiving %d bytes into %s", req->content_len, target->label);
    esp_ota_handle_t handle = 0;
    esp_err_t err = esp_ota_begin(target, OTA_WITH_SEQUENTIAL_WRITES, &handle);
    size_t received = 0, held = 0; /* held: received into buf, not yet written */
    bool checked = false;
    char foreign[128] = ""; /* why the image is not this firmware's, once that is known */
    int timeouts = 0;
    while (err == ESP_OK && received < (size_t)req->content_len) {
        int n = httpd_req_recv(req, buf + held, CHUNK - held);
        if (n == HTTPD_SOCK_ERR_TIMEOUT && ++timeouts <= RECV_TIMEOUT_RETRIES) continue;
        if (n <= 0) {
            ESP_LOGW(TAG, "receive failed at %u bytes (%d)", (unsigned)received, n);
            err = ESP_FAIL;
            break;
        }
        timeouts = 0;
        received += n;
        held += n;
        if (!checked) { /* nothing reaches the slot until the image's own description has been read */
            if (held < APP_DESC_END && received < (size_t)req->content_len) continue;
            if (!same_project(buf, held, foreign, sizeof(foreign))) break;
            checked = true;
        }
        err = esp_ota_write(handle, buf, held);
        held = 0;
    }
    free(buf);

    if (err == ESP_OK && foreign[0]) {
        esp_ota_abort(handle);
        s_in_progress = false;
        ESP_LOGE(TAG, "refused: %s", foreign);
        return send_error(req, "400 Bad Request", foreign);
    }
    if (err == ESP_OK) err = esp_ota_end(handle);
    else if (handle) esp_ota_abort(handle);
    if (err == ESP_OK) err = esp_ota_set_boot_partition(target);
    s_in_progress = false;

    if (err != ESP_OK) {
        ESP_LOGE(TAG, "update failed: %s", esp_err_to_name(err));
        const char *status = err == ESP_ERR_OTA_VALIDATE_FAILED ? "400 Bad Request" : "500 Internal Server Error";
        return send_error(req, status, esp_err_to_name(err));
    }

    esp_app_desc_t next;
    char sha[65] = "";
    cJSON *json = cJSON_CreateObject();
    cJSON_AddStringToObject(json, "slot", target->label);
    cJSON_AddNumberToObject(json, "bytes", (double)received);
    if (esp_ota_get_partition_description(target, &next) == ESP_OK) {
        ota_sha_hex(next.app_elf_sha256, sha);
        cJSON_AddStringToObject(json, "version", next.version);
        cJSON_AddStringToObject(json, "elf_sha256", sha);
    }
    ESP_LOGI(TAG, "wrote %u bytes to %s (%s); rebooting", (unsigned)received, target->label, next.version);
    esp_err_t sent = device_http_send_json(req, "200 OK", json);
    esp_timer_start_once(s_restart_timer, 700 * 1000); /* let the reply leave first */
    return sent;
}

static void rollback_cb(void *arg) {
    (void)arg;
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
        state == ESP_OTA_IMG_PENDING_VERIFY) {
        ESP_LOGE(TAG, "new image never confirmed itself; rolling back");
        esp_ota_mark_app_invalid_rollback_and_reboot();
    }
}

void ota_confirm(void) {
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) != ESP_OK) return;
    if (state != ESP_OTA_IMG_PENDING_VERIFY) return;
    ESP_ERROR_CHECK(esp_ota_mark_app_valid_cancel_rollback());
    if (s_rollback_timer) esp_timer_stop(s_rollback_timer);
    ESP_LOGI(TAG, "new image confirmed (%s)", esp_ota_get_running_partition()->label);
}

esp_err_t ota_start(httpd_handle_t server, uint32_t confirm_timeout_s) {
    const esp_timer_create_args_t restart_args = {.callback = restart_cb, .name = "ota_restart"};
    ESP_ERROR_CHECK(esp_timer_create(&restart_args, &s_restart_timer));
    const esp_timer_create_args_t rollback_args = {.callback = rollback_cb, .name = "ota_rollback"};
    ESP_ERROR_CHECK(esp_timer_create(&rollback_args, &s_rollback_timer));
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
        state == ESP_OTA_IMG_PENDING_VERIFY) {
        ESP_LOGW(TAG, "running an unconfirmed image; %u s to confirm itself or roll back", (unsigned)confirm_timeout_s);
        ESP_ERROR_CHECK(esp_timer_start_once(s_rollback_timer, (uint64_t)confirm_timeout_s * 1000000));
    }

    const httpd_uri_t ota_uri = {.uri = "/ota", .method = HTTP_POST, .handler = ota_handler};
    return httpd_register_uri_handler(server, &ota_uri);
}
