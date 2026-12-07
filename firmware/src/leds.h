#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_http_server.h"

/* Lights the optional LEDs (WS2812B on `gpio`; `reversed`: LED 0 is the right band) and adds POST /leds
 * to the given server. */
esp_err_t leds_start(httpd_handle_t server, int gpio, bool reversed);

/* One colour per band, 0xRRGGBB as on the screen, left band first; 0 = dark. Scaled to the strip's cap,
 * then to the band's `levels` (of 255: full). Bit b of `pulsing` set: band b pulses as a pulsing pill does
 * (ui.h), though never darker than LEDS_PULSE_FLOOR (leds.c). Does nothing until leds_start(). */
void leds_set(const uint32_t colours[3], const uint8_t levels[3], uint8_t pulsing);

/* true: every band dark, whatever leds_set() says, until false. For when the screen is switched off. */
void leds_dark(bool on);
