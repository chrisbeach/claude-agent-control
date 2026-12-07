/* Over-the-air updates, on device_http's server:
 *
 *   POST /ota     -> body = firmware.bin, Authorization: Bearer <device key>;
 *                    writes the other slot, replies, reboots into it
 *
 * The bootloader's rollback is enabled, so a new image runs "pending verify"
 * until ota_confirm() is called. main.c calls it after the first good answer
 * from the hub; if that has not happened within `confirm_timeout_s` the device marks
 * the image bad and reboots into the previous one. `tools/ota_push.py` (run as
 * `pio run -t ota`) does the upload and watches GET /status (pages.c) for the outcome. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_http_server.h"

/* Arms the rollback timer if the running image is unconfirmed, and adds POST /ota to `server`. */
esp_err_t ota_start(httpd_handle_t server, uint32_t confirm_timeout_s);

/* Keep the running image (no-op unless it is pending verification). */
void ota_confirm(void);

/* For GET /status: the running image's state ("pending_verify", "valid", ...; "undefined" when it
 * was flashed over USB) and whether an upload is under way. */
const char *ota_state_name(void);
bool ota_in_progress(void);

/* A SHA-256 (an app description's app_elf_sha256) as 64 hex digits and a NUL. */
void ota_sha_hex(const uint8_t sha[32], char out[65]);
