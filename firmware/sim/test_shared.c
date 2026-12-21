/* Tests of the shared code LVGL has no part in: fleet.c's parse of the hub's /api/fleet answer,
 * ui_rules.c, and settings_rules.c and setup_rules.c (the board's settings, its setup page, its captive DNS). Built with the address and undefined-behaviour sanitizers, so a write past a buffer
 * fails here rather than on the board.
 *   test_shared DIR    DIR holds test_fixtures.py's <name>.json and <name>.expect pairs
 * Run via `make test`. */
#include <dirent.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fleet.h"
#include "settings_rules.h"
#include "setup_rules.h"
#include "ui_rules.h"

static int failures;

static void fail(const char *where, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "FAIL %s: ", where);
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
    failures++;
}

#define CHECK(cond) \
    do { \
        if (!(cond)) fail(__func__, "%s (line %d)", #cond, __LINE__); \
    } while (0)
#define CHECK_STR(got, want) \
    do { \
        if (strcmp((got), (want)) != 0) fail(__func__, "%s is \"%s\", not \"%s\" (line %d)", #got, (got), (want), __LINE__); \
    } while (0)

static ac_model_t model; /* ~7 KB: not on the stack, as on the board */

static bool parse(const char *json, char *err, size_t err_len) { return ac_fleet_parse(json, strlen(json), &model, err, err_len); }

/* ---- the hub's own answers, at its limits --------------------------------------- */

/* The model, a line per field, as test_fixtures.py writes what it must be. */
static char *dump(const ac_model_t *m) {
    static char out[64 * 1024];
    size_t n = 0;
#define OUT(...) n += (size_t)snprintf(out + n, sizeof(out) - n, __VA_ARGS__)
    OUT("rev=%s\nnow=%lld\ntz=%s\ncounts=%d %d %d\n", m->rev, (long long)m->now, m->tz, m->working, m->waiting, m->done);
    for (int i = 0; i < m->n_usage; i++) OUT("usage.%d=%s %d\n", i, m->usage[i].label, m->usage[i].percent);
    for (int i = 0; i < m->n_hosts; i++) {
        const ac_host_t *h = &m->hosts[i];
        OUT("host.%d=%s up=%d sessions=%d waiting=%d\n", i, h->name, h->up, h->sessions, h->waiting);
    }
    for (int i = 0; i < m->n_sessions; i++) {
        const ac_session_t *s = &m->sessions[i];
        OUT("session.%d.key=%s\nsession.%d.host=%s\nsession.%d.status=%s\n", i, s->key, i, s->host, i, ac_status_name(s->status));
        OUT("session.%d.title=%s\nsession.%d.detail=%s\nsession.%d.todo=%s\n", i, s->title, i, s->detail, i, s->todo);
        OUT("session.%d.quiet=%d\nsession.%d.since=%lld\nsession.%d.tokens=%s\n", i, s->quiet, i, (long long)s->since, i, s->tokens);
    }
#undef OUT
    return out;
}

static char *read_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buf = malloc((size_t)n + 1);
    if (fread(buf, 1, (size_t)n, f) != (size_t)n) n = 0;
    buf[n] = '\0';
    fclose(f);
    return buf;
}

/* The first line where two dumps part, for the failure message. */
static void first_difference(const char *where, const char *got, const char *want) {
    for (int line = 1;; line++) {
        size_t g = strcspn(got, "\n"), w = strcspn(want, "\n");
        if (g != w || strncmp(got, want, g) != 0) {
            fail(where, "line %d is \"%.*s\", not \"%.*s\"", line, (int)g, got, (int)w, want);
            return;
        }
        if (!got[g] || !want[w]) return;
        got += g + 1;
        want += w + 1;
    }
}

static void test_hub_answers(const char *dir) {
    DIR *d = opendir(dir);
    if (!d) {
        fail(__func__, "no fixtures in %s (test_fixtures.py writes them)", dir);
        return;
    }
    int n = 0;
    for (struct dirent *e; (e = readdir(d));) {
        size_t len = strlen(e->d_name);
        if (len < 6 || strcmp(e->d_name + len - 5, ".json") != 0) continue;
        char path[1024], where[300];
        snprintf(path, sizeof(path), "%s/%.*s", dir, (int)(len - 5), e->d_name);
        snprintf(where, sizeof(where), "%s", e->d_name);
        char json_path[1100], expect_path[1100];
        snprintf(json_path, sizeof(json_path), "%s.json", path);
        snprintf(expect_path, sizeof(expect_path), "%s.expect", path);
        char *json = read_file(json_path), *expect = read_file(expect_path), err[64] = "";
        if (!json || !expect) {
            fail(where, "cannot read %s or %s", json_path, expect_path);
        } else if (!ac_fleet_parse(json, strlen(json), &model, err, sizeof(err))) {
            fail(where, "not parsed: %s", err);
        } else {
            const char *got = dump(&model);
            if (strcmp(got, expect) != 0) first_difference(where, got, expect);
        }
        free(json);
        free(expect);
        n++;
    }
    closedir(d);
    if (n == 0) fail(__func__, "no fixtures in %s", dir);
}

/* ---- what the hub never sends, but the parse must survive ---------------------- */

static void test_malformed(void) {
    static const char *const BAD[] = {"", "{", "[]", "null", "{\"now\": 1}", "{\"now\": 1, \"counts\": {}, \"hosts\": [], \"sessions\": {}}",
                                      "{\"now\": \"1\", \"counts\": {}, \"hosts\": [], \"sessions\": []}", "{\"sessions\": [}"};
    for (size_t i = 0; i < sizeof(BAD) / sizeof(BAD[0]); i++) {
        char err[40] = "";
        if (parse(BAD[i], err, sizeof(err))) fail(__func__, "parsed: %s", BAD[i]);
        else if (!err[0]) fail(__func__, "no reason given for: %s", BAD[i]);
    }
    /* cut off part-way, as a dropped connection would leave it */
    const char *whole = "{\"now\": 1, \"counts\": {}, \"hosts\": [], \"sessions\": []}";
    char err[8]; /* a short buffer: the reason is cut, not overrun */
    CHECK(!ac_fleet_parse(whole, strlen(whole) - 1, &model, err, sizeof(err)));
    CHECK(strlen(err) < sizeof(err));
}

static void test_unknown_status(void) {
    char err[64];
    CHECK(parse("{\"now\": 1, \"counts\": {}, \"hosts\": [], \"sessions\": ["
                "{\"key\": \"a\", \"status\": \"working\"}, {\"key\": \"b\", \"status\": \"something-new\"},"
                "{\"key\": \"c\"}, {\"key\": \"d\", \"status\": 3}, {\"key\": \"e\", \"status\": \"done\"}]}",
                err, sizeof(err)));
    CHECK(model.n_sessions == 2);
    CHECK_STR(model.sessions[0].key, "a");
    CHECK(model.sessions[0].status == AC_WORKING);
    CHECK_STR(model.sessions[1].key, "e"); /* the rows the build does not know are left out, the rest kept in order */
    CHECK(model.sessions[1].status == AC_DONE);
    CHECK_STR(model.sessions[1].title, ""); /* fields that are missing are empty */
    CHECK(model.sessions[1].since == 0);
}

/* A field longer than its buffer is cut to fill it, and stays terminated. */
#define CHECK_CUT(field, src) \
    do { \
        CHECK(strlen(field) == sizeof(field) - 1); \
        CHECK(strncmp((field), (src), sizeof(field) - 1) == 0); \
    } while (0)

static void test_over_long(void) {
    static char json[128 * 1024];
    char text[300], err[64];
    for (int i = 0; i < (int)sizeof(text) - 1; i++) text[i] = (char)('A' + i % 26);
    text[sizeof(text) - 1] = '\0';
    int n = snprintf(json, sizeof(json), "{\"rev\": \"%s\", \"now\": 1, \"counts\": {}, \"usage\": [", text);
    for (int i = 0; i < AC_MAX_USAGE + 2; i++) n += snprintf(json + n, sizeof(json) - n, "%s{\"label\": \"%s\", \"percent\": %d}", i ? "," : "", text, i);
    n += snprintf(json + n, sizeof(json) - n, "], \"hosts\": [");
    for (int i = 0; i < AC_MAX_HOSTS + 2; i++) n += snprintf(json + n, sizeof(json) - n, "%s{\"name\": \"%s\", \"up\": true}", i ? "," : "", text);
    n += snprintf(json + n, sizeof(json) - n, "], \"sessions\": [");
    for (int i = 0; i < AC_MAX_SESSIONS + 6; i++)
        n += snprintf(json + n, sizeof(json) - n,
                      "%s{\"key\": \"%s\", \"host\": \"%s\", \"title\": \"%s\", \"detail\": \"%s\", \"todo\": \"%s\", \"tokens\": \"%s\", \"status\": \"waiting\"}",
                      i ? "," : "", text, text, text, text, text, text);
    snprintf(json + n, sizeof(json) - n, "]}");
    CHECK((size_t)n < sizeof(json) - 4);
    CHECK(parse(json, err, sizeof(err)));
    CHECK(model.n_usage == AC_MAX_USAGE);
    CHECK(model.n_hosts == AC_MAX_HOSTS);
    CHECK(model.n_sessions == AC_MAX_SESSIONS);
    CHECK_CUT(model.rev, text);
    CHECK_CUT(model.usage[AC_MAX_USAGE - 1].label, text);
    CHECK_CUT(model.hosts[AC_MAX_HOSTS - 1].name, text);
    const ac_session_t *s = &model.sessions[AC_MAX_SESSIONS - 1];
    CHECK_CUT(s->key, text);
    CHECK_CUT(s->host, text);
    CHECK_CUT(s->title, text);
    CHECK_CUT(s->detail, text);
    CHECK_CUT(s->todo, text);
    CHECK_CUT(s->tokens, text);
}

static void test_wrong_types(void) {
    char err[64];
    CHECK(parse("{\"now\": 1795049400, \"counts\": {\"working\": \"2\", \"done\": 4}, \"usage\": null, \"hosts\": [{\"name\": 7, \"up\": 1}],"
                "\"sessions\": [{\"key\": \"a\", \"status\": \"waiting\", \"title\": 5, \"since\": \"x\", \"quiet\": 1}]}",
                err, sizeof(err)));
    CHECK(model.now == 1795049400);
    CHECK(model.working == 0 && model.done == 4);
    CHECK(model.n_usage == 0);
    CHECK(model.n_hosts == 1);
    CHECK_STR(model.hosts[0].name, "");
    CHECK(!model.hosts[0].up); /* only JSON true is up */
    CHECK_STR(model.sessions[0].title, "");
    CHECK(model.sessions[0].since == 0);
    CHECK(!model.sessions[0].quiet);
    CHECK(parse("{\"now\": 1, \"counts\": {}, \"hosts\": [], \"sessions\": [], \"usage\": [{\"label\": \"WEEK\"}, {\"percent\": 5}, {\"label\": \"5H\", \"percent\": 9}]}",
                err, sizeof(err)));
    CHECK(model.n_usage == 1); /* a window without both its label and its figure is left out */
    CHECK_STR(model.usage[0].label, "5H");
}

static void test_time_zone(void) {
    char err[64], json[256], tz[80];
    CHECK(parse("{\"now\": 1, \"tz\": \"CET-1CEST,M3.5.0,M10.5.0/3\", \"counts\": {}, \"hosts\": [], \"sessions\": []}", err, sizeof(err)));
    CHECK_STR(model.tz, "CET-1CEST,M3.5.0,M10.5.0/3");
    CHECK(parse("{\"now\": 1, \"tz\": 0, \"counts\": {}, \"hosts\": [], \"sessions\": []}", err, sizeof(err)));
    CHECK_STR(model.tz, "");
    memset(tz, 'A', sizeof(model.tz)); /* one longer than fits: left out, not cut into another zone */
    tz[sizeof(model.tz)] = '\0';
    snprintf(json, sizeof(json), "{\"now\": 1, \"tz\": \"%s\", \"counts\": {}, \"hosts\": [], \"sessions\": []}", tz);
    CHECK(parse(json, err, sizeof(err)));
    CHECK_STR(model.tz, "");
    tz[sizeof(model.tz) - 1] = '\0';
    snprintf(json, sizeof(json), "{\"now\": 1, \"tz\": \"%s\", \"counts\": {}, \"hosts\": [], \"sessions\": []}", tz);
    CHECK(parse(json, err, sizeof(err)));
    CHECK_STR(model.tz, tz);
}

/* ---- ui_rules.c ---------------------------------------------------------------- */

static ac_session_t make_session(ac_status_t status, bool quiet, const char *detail, const char *todo) {
    ac_session_t s = {.status = status, .quiet = quiet};
    snprintf(s.detail, sizeof(s.detail), "%s", detail);
    snprintf(s.todo, sizeof(s.todo), "%s", todo);
    return s;
}

static void test_attention(void) {
    memset(&model, 0, sizeof(model));
    CHECK(!ac_wants_attention(&model));
    CHECK(!ac_wants_attention(NULL));
    CHECK(ac_done_to_check(NULL) == 0);
    for (int st = 0; st < AC_STATUS_COUNT; st++) {
        model.n_sessions = 1;
        model.sessions[0] = make_session((ac_status_t)st, false, "", "");
        bool want = st == AC_WORKING || st == AC_WAITING || st == AC_RUNNING || st == AC_DONE || st == AC_FAILED;
        if (ac_wants_attention(&model) != want) fail(__func__, "%s alone: attention %d", ac_status_name((ac_status_t)st), !want);
    }
    /* idle and stopped are nothing to light the screen for, whatever else is there */
    model.n_sessions = 2;
    model.sessions[0] = make_session(AC_IDLE, false, "", "");
    model.sessions[1] = make_session(AC_STOPPED, false, "", "");
    CHECK(!ac_wants_attention(&model));
    model.sessions[1] = make_session(AC_DONE, true, "", "NOTHING - ALL DONE"); /* a quiet DONE still has a result */
    CHECK(ac_wants_attention(&model));
}

static void test_done_to_check(void) {
    model.n_sessions = 4;
    model.sessions[0] = make_session(AC_DONE, false, "", "");
    model.sessions[1] = make_session(AC_DONE, true, "", "NOTHING - TESTS PASS");
    model.sessions[2] = make_session(AC_FAILED, false, "", "");
    model.sessions[3] = make_session(AC_DONE, false, "", "REVIEW THE DIFF");
    CHECK(ac_done_to_check(&model) == 2);
}

static void test_dimmed(void) {
    for (int st = 0; st < AC_STATUS_COUNT; st++) {
        ac_session_t s = make_session((ac_status_t)st, false, "", "");
        bool want = st == AC_WORKING || st == AC_RUNNING; /* moving along: nothing for the person to do yet */
        if (ui_row_dimmed(&s) != want) fail(__func__, "%s: dimmed %d", ac_status_name((ac_status_t)st), !want);
        s.quiet = true;
        if (!ui_row_dimmed(&s)) fail(__func__, "%s, quiet: not dimmed", ac_status_name((ac_status_t)st));
    }
}

static void test_sub_text(void) {
    ac_session_t s = make_session(AC_WAITING, false, "PERMISSION PROMPT", "");
    CHECK_STR(ui_sub_text(&s), "PERMISSION PROMPT");
    s = make_session(AC_WAITING, false, "PERMISSION PROMPT", "APPROVE THE PUSH");
    CHECK_STR(ui_sub_text(&s), "APPROVE THE PUSH"); /* what to do beats what it waits for */
    s = make_session(AC_DONE, false, "PERMISSION PROMPT", "");
    CHECK_STR(ui_sub_text(&s), ""); /* a reason to wait is only shown while waiting */
    s = make_session(AC_DONE, false, "", "REVIEW THE DIFF");
    CHECK_STR(ui_sub_text(&s), "REVIEW THE DIFF");
}

static void test_elapsed(void) {
    static const struct {
        long long seconds;
        const char *text;
    } CASES[] = {
        {-5, "0M"},         {0, "0M"},          {59, "0M"},         {60, "1M"},         {3599, "59M"},
        {3600, "1H"},       {3659, "1H"},       {3660, "1H1M"},     {7440, "2H4M"},     {86399, "23H59M"},
        {86400, "1D0H"},    {100800, "1D4H"},   {172799, "1D23H"},  {172800, "2D"},     {30 * 86400, "30D"},
    };
    char out[16];
    for (size_t i = 0; i < sizeof(CASES) / sizeof(CASES[0]); i++) {
        ui_format_elapsed(CASES[i].seconds, out, sizeof(out));
        if (strcmp(out, CASES[i].text) != 0) fail(__func__, "%lld s is \"%s\", not \"%s\"", CASES[i].seconds, out, CASES[i].text);
    }
    char small[3];
    ui_format_elapsed(86399, small, sizeof(small));
    CHECK_STR(small, "23"); /* cut to the buffer, not past it */
}

/* ---- settings_rules.c: the values (tools/test_board_settings.py checks the rules against board_settings.py's) */

static void test_settings(void) {
    char why[128], text[SETTING_TEXT_MAX];
    static settings_t settings;
    for (int i = 0; i < SETTING_COUNT; i++) CHECK(setting_find(setting_name(i)) == i);
    CHECK(setting_find("wifi") == -1);
    CHECK(setting_secret(SETTING_WIFI_PASSWORD) && setting_secret(SETTING_DEVICE_KEY) && !setting_secret(SETTING_WIFI_SSID));
    char longest[AC_DEVICE_KEY_MAX + 2];
    memset(longest, 'k', AC_DEVICE_KEY_MAX);
    longest[AC_DEVICE_KEY_MAX] = '\0';
    CHECK(setting_check(SETTING_DEVICE_KEY, longest, why, sizeof(why)));
    setting_put(&settings, SETTING_DEVICE_KEY, longest);
    CHECK_STR(setting_get(&settings, SETTING_DEVICE_KEY, text), longest); /* the longest key fits its field */
    strcat(longest, "k");
    CHECK(!setting_check(SETTING_DEVICE_KEY, longest, why, sizeof(why)));
    CHECK(setting_check(SETTING_LEDS_GPIO, "-1", why, sizeof(why)));
    setting_put(&settings, SETTING_LEDS_GPIO, "-1");
    CHECK(settings.leds_gpio == -1);
    CHECK_STR(setting_get(&settings, SETTING_LEDS_GPIO, text), "-1");
    setting_put(&settings, SETTING_ROTATE_180, "001");
    CHECK(settings.rotate_180 == 1);
    CHECK(!setting_check(SETTING_LEDS_GPIO, "99999999999999999999", why, sizeof(why)));
    CHECK(strstr(why, "-1 to 48") != NULL);
    CHECK(!setting_check(SETTING_WIFI_SSID, "", why, sizeof(why))); /* empty is never a value: only not set */
    CHECK(setting_check(SETTING_TIMEZONE, "auto", why, sizeof(why)));
    char small[8];
    CHECK(!setting_check(SETTING_HUB_URL, "ftp://x", small, sizeof(small)));
    CHECK(strlen(small) == sizeof(small) - 1); /* the reason is cut to its buffer */
}

/* ---- setup_rules.c ----------------------------------------------------------------- */

static void test_networks(void) {
    static const struct { const char *name; int8_t rssi; } HEARD[] = {
        {"far", -80}, {"near", -40}, {"mesh", -75}, {"middle", -60}, {"mesh", -50}, {"near", -90}, {"middle too", -60}, {"", -95}};
    wifi_network_t list[5]; /* one past the four it may use: the sanitizers and the check below see a write there */
    memset(list, 'x', sizeof(list));
    int n = 0;
    for (size_t i = 0; i < sizeof(HEARD) / sizeof(HEARD[0]); i++) n = network_add(list, n, 4, HEARD[i].name, HEARD[i].rssi);
    CHECK(n == 4);
    CHECK_STR(list[0].name, "near"); /* at -40, not the -90 it was heard at later */
    CHECK_STR(list[1].name, "mesh");
    CHECK(list[1].rssi == -50);
    CHECK_STR(list[2].name, "middle"); /* as strong as the next, and heard first */
    CHECK_STR(list[3].name, "middle too"); /* "far" gave way */
    CHECK(list[4].name[0] == 'x');
    CHECK(network_add(list, n, 4, "faint", -90) == 4);
    CHECK_STR(list[3].name, "middle too");
    CHECK(network_add(list, n, 4, "a name that is exactly 32 bytes.", -1) == 4);
    CHECK_STR(list[0].name, "a name that is exactly 32 bytes.");
}

static void test_form(void) {
    char out[16];
    const char *body = "wifi_ssid=My+Net%21&wifi_password=&ab=1&a=2&a=3&pct=%41%4a%6b&bad=%4&nul=%00&cut=%";
    CHECK(form_value(body, "wifi_ssid", out, sizeof(out)) == FORM_FOUND);
    CHECK_STR(out, "My Net!");
    CHECK(form_value(body, "wifi_password", out, sizeof(out)) == FORM_FOUND);
    CHECK_STR(out, "");
    CHECK(form_value(body, "a", out, sizeof(out)) == FORM_FOUND); /* not "ab", and the first of two */
    CHECK_STR(out, "2");
    CHECK(form_value(body, "pct", out, sizeof(out)) == FORM_FOUND);
    CHECK_STR(out, "AJk");
    CHECK(form_value(body, "hub_url", out, sizeof(out)) == FORM_ABSENT);
    CHECK(form_value(body, "wifi", out, sizeof(out)) == FORM_ABSENT);
    CHECK(form_value(body, "bad", out, sizeof(out)) == FORM_BAD);
    CHECK(form_value(body, "nul", out, sizeof(out)) == FORM_BAD); /* a NUL would cut the value short unseen */
    CHECK(form_value(body, "cut", out, sizeof(out)) == FORM_BAD);
    char fits[4];
    CHECK(form_value("k=abc&l=abcd", "k", fits, sizeof(fits)) == FORM_FOUND);
    CHECK_STR(fits, "abc");
    CHECK(form_value("k=abc&l=abcd", "l", fits, sizeof(fits)) == FORM_BAD); /* too long is not cut */
    CHECK(form_value("", "k", fits, sizeof(fits)) == FORM_ABSENT);
    CHECK(form_value("k", "k", fits, sizeof(fits)) == FORM_ABSENT);
    CHECK(form_value("&&k=1", "k", fits, sizeof(fits)) == FORM_FOUND);
}

static void test_html_escape(void) {
    char out[64];
    CHECK(html_escape("a<b>&\"c'd", out, sizeof(out)) == strlen("a&lt;b&gt;&amp;&quot;c&#39;d"));
    CHECK_STR(out, "a&lt;b&gt;&amp;&quot;c&#39;d");
    char small[8];
    html_escape("ab<cd", small, sizeof(small)); /* "ab&lt;" fits 6 + NUL; "c" too, then the end */
    CHECK_STR(small, "ab&lt;c");
    html_escape("abcde<", small, sizeof(small)); /* a reference is left out whole, not cut */
    CHECK_STR(small, "abcde");
    CHECK(html_escape("x", small, 0) == 0);
}

/* A query as a phone sends it: id 0x1234, recursion desired, one question. */
static size_t make_query(uint8_t *q, const char *name, unsigned type) {
    static const uint8_t header[12] = {0x12, 0x34, 0x01, 0x00, 0, 1, 0, 0, 0, 0, 0, 0};
    memcpy(q, header, sizeof(header));
    size_t at = sizeof(header);
    for (const char *label = name; *label;) {
        size_t n = strcspn(label, ".");
        q[at++] = (uint8_t)n;
        memcpy(q + at, label, n);
        at += n;
        label += n + (label[n] == '.');
    }
    q[at++] = 0;
    q[at++] = 0, q[at++] = (uint8_t)type, q[at++] = 0, q[at++] = 1;
    return at;
}

static void test_dns_answer(void) {
    uint8_t q[128], a[160];
    const uint8_t ip[4] = {192, 168, 4, 1};
    uint32_t address;
    memcpy(&address, ip, 4); /* network order: as inet_addr() gives it */
    size_t n = make_query(q, "captive.apple.com", 1), got = dns_answer(q, n, address, a, sizeof(a));
    CHECK(got == n + 16);
    CHECK(a[0] == 0x12 && a[1] == 0x34);         /* its id */
    CHECK(a[2] == 0x85 && a[3] == 0x00);         /* a response, authoritative, recursion desired kept; no error */
    CHECK(a[5] == 1 && a[7] == 1 && a[9] == 0 && a[11] == 0);
    CHECK(memcmp(a + 12, q + 12, n - 12) == 0);  /* the question */
    CHECK(a[n] == 0xc0 && a[n + 1] == 12);       /* the answer's name: the question's */
    CHECK(a[n + 3] == 1 && a[n + 5] == 1 && a[n + 11] == 4);
    CHECK(memcmp(a + n + 12, ip, 4) == 0);
    n = make_query(q, "connectivitycheck.gstatic.com", 28); /* AAAA: no answer, and no error */
    CHECK(dns_answer(q, n, address, a, sizeof(a)) == n);
    CHECK(a[7] == 0 && (a[3] & 0x0f) == 0);
    n = make_query(q, "x.local", 1);
    CHECK(dns_answer(q, n - 1, address, a, sizeof(a)) == 0); /* cut short */
    CHECK(dns_answer(q, n, address, a, n + 15) == 0);       /* no room for the answer */
    q[2] |= 0x80;
    CHECK(dns_answer(q, n, address, a, sizeof(a)) == 0);    /* a response, not a query */
    n = make_query(q, "x.local", 1);
    q[5] = 2;
    CHECK(dns_answer(q, n, address, a, sizeof(a)) == 0);    /* two questions */
    n = make_query(q, "x.local", 1);
    q[12] = 0xc0;
    CHECK(dns_answer(q, n, address, a, sizeof(a)) == 0);    /* a pointer in a question */
    CHECK(dns_answer(q, 5, address, a, sizeof(a)) == 0);
    q[12] = 60; /* a label running past the end */
    CHECK(dns_answer(q, n, address, a, sizeof(a)) == 0);
}

int main(int argc, char **argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: %s FIXTURE_DIR\n", argv[0]);
        return 2;
    }
    test_hub_answers(argv[1]);
    test_malformed();
    test_unknown_status();
    test_over_long();
    test_wrong_types();
    test_time_zone();
    test_attention();
    test_done_to_check();
    test_dimmed();
    test_sub_text();
    test_elapsed();
    test_settings();
    test_networks();
    test_form();
    test_html_escape();
    test_dns_answer();
    if (failures) {
        fprintf(stderr, "%d failed\n", failures);
        return 1;
    }
    printf("shared code: all tests pass\n");
    return 0;
}
