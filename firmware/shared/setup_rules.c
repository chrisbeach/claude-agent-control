#include "setup_rules.h"

#include <string.h>

int network_add(wifi_network_t *list, int n, int max, const char *name, int8_t rssi) {
    for (int i = 0; i < n; i++) {
        if (strcmp(list[i].name, name) != 0) continue;
        if (list[i].rssi >= rssi) return n;
        memmove(&list[i], &list[i + 1], (size_t)(--n - i) * sizeof(list[0])); /* another access point of the same network, nearer */
        break;
    }
    int at = n;
    while (at > 0 && list[at - 1].rssi < rssi) at--;
    if (at == max) return n;
    if (n == max) n--;
    memmove(&list[at + 1], &list[at], (size_t)(n - at) * sizeof(list[0]));
    memset(&list[at], 0, sizeof(list[at]));
    strncpy(list[at].name, name, sizeof(list[at].name) - 1);
    list[at].rssi = rssi;
    return n + 1;
}

static int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

form_result_t form_value(const char *body, const char *name, char *out, size_t size) {
    size_t name_len = strlen(name);
    for (const char *field = body; *field; field += strcspn(field, "&"), field += *field == '&') {
        if (strncmp(field, name, name_len) != 0 || field[name_len] != '=') continue;
        size_t n = 0;
        for (const char *c = field + name_len + 1; *c && *c != '&'; c++) {
            int byte = (unsigned char)*c;
            if (*c == '+') {
                byte = ' ';
            } else if (*c == '%') {
                int high = hex_digit(c[1]), low = high < 0 ? -1 : hex_digit(c[2]);
                if (low < 0 || (byte = high * 16 + low) == 0) return FORM_BAD;
                c += 2;
            }
            if (n + 1 >= size) return FORM_BAD;
            out[n++] = (char)byte;
        }
        out[n] = '\0';
        return FORM_FOUND;
    }
    return FORM_ABSENT;
}

size_t html_escape(const char *text, char *out, size_t size) {
    size_t n = 0;
    if (size == 0) return 0;
    for (const char *c = text; *c; c++) {
        const char *ref = *c == '&' ? "&amp;" : *c == '<' ? "&lt;" : *c == '>' ? "&gt;" : *c == '"' ? "&quot;" : *c == '\'' ? "&#39;" : NULL;
        size_t len = ref ? strlen(ref) : 1;
        if (n + len >= size) break;
        memcpy(out + n, ref ? ref : c, len);
        n += len;
    }
    out[n] = '\0';
    return n;
}

#define DNS_HEADER 12
#define DNS_TYPE_A 1
#define DNS_CLASS_IN 1
#define DNS_ANSWER_TTL 60 /* seconds: a phone soon asks again once the board is back on its own network */

size_t dns_answer(const uint8_t *query, size_t length, uint32_t address, uint8_t *out, size_t size) {
    if (length < DNS_HEADER) return 0;
    bool response = query[2] & 0x80;
    int opcode = (query[2] >> 3) & 0x0f;
    unsigned questions = (unsigned)query[4] << 8 | query[5];
    if (response || opcode != 0 || questions != 1) return 0;
    size_t at = DNS_HEADER; /* the question's name: labels, each its length first, to a zero */
    while (at < length && query[at] != 0) {
        if (query[at] & 0xc0) return 0; /* a pointer, or a label type nobody sends in a question */
        at += 1 + query[at];
    }
    if (at + 1 + 4 > length) return 0; /* the zero, then the type and class */
    size_t question_end = at + 1 + 4;
    unsigned type = (unsigned)query[at + 1] << 8 | query[at + 2];
    unsigned qclass = ((unsigned)query[at + 3] << 8 | query[at + 4]) & 0x7fff; /* the top bit: mDNS's unicast-response ask */
    bool answer = type == DNS_TYPE_A && qclass == DNS_CLASS_IN;
    size_t total = question_end + (answer ? 16 : 0);
    if (total > size) return 0;

    memcpy(out, query, question_end); /* the id, the question */
    out[2] = 0x84 | (query[2] & 0x01); /* a response, authoritative, the recursion-desired bit kept */
    out[3] = 0x00;                     /* no recursion available, no error */
    out[6] = 0x00, out[7] = answer;    /* answers */
    memset(out + 8, 0, 4);             /* no authority or additional records */
    if (answer) {
        uint8_t *a = out + question_end;
        const uint8_t *ip = (const uint8_t *)&address;
        const uint8_t record[16] = {0xc0, DNS_HEADER, 0, DNS_TYPE_A, 0, DNS_CLASS_IN, 0, 0, 0, DNS_ANSWER_TTL, 0, 4,
                                    ip[0], ip[1], ip[2], ip[3]}; /* the name: a pointer back to the question's */
        memcpy(a, record, sizeof(record));
    }
    return total;
}
