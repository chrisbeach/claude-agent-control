/* The parts of the board's setup page and its captive-portal DNS that are plain C: reading a form as a
 * browser posts it, writing text into HTML, and answering a DNS query with the board's own address.
 * The simulator's tests (../sim/test_shared.c) run them on their own. */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum {
    FORM_ABSENT,  /* no such field */
    FORM_FOUND,   /* in `out`, decoded */
    FORM_BAD,     /* there, but too long for `out`, or not decodable (a stray %, a %00) */
} form_result_t;

/* Field `name` of an application/x-www-form-urlencoded `body` ("a=1&b=x+y%21"), decoded into `out`
 * (`size` bytes, NUL included): + as a space, %XX as that byte. The first, if it is there twice. */
form_result_t form_value(const char *body, const char *name, char *out, size_t size);

/* `text` with & < > " ' as character references, so that it is only ever text in an element or a
 * quoted attribute. Cut short (whole references only) to fit `size` bytes; returns the length written. */
size_t html_escape(const char *text, char *out, size_t size);

/* The answer to the DNS query in `query` (`length` bytes) that a captive portal gives: for a question
 * about an address (A), `address` (in network order), whatever name was asked; for any other type, no
 * answer, so that a phone asking for an IPv6 address goes on to ask for the other. Returns its length,
 * or 0 for a packet to ignore (not a single standard query, cut short, or too long for `out`). */
size_t dns_answer(const uint8_t *query, size_t length, uint32_t address, uint8_t *out, size_t size);
