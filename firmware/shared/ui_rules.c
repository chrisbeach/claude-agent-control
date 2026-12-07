#include "ui_rules.h"

#include <stdio.h>

int ac_done_to_check(const ac_model_t *m) {
    int n = 0;
    for (int i = 0; m && i < m->n_sessions; i++) n += m->sessions[i].status == AC_DONE && !m->sessions[i].quiet;
    return n;
}

bool ac_wants_attention(const ac_model_t *m) {
    for (int i = 0; m && i < m->n_sessions; i++) {
        ac_status_t s = m->sessions[i].status;
        if (s == AC_WORKING || s == AC_WAITING || s == AC_RUNNING || s == AC_DONE || s == AC_FAILED) return true;
    }
    return false;
}

bool ui_row_dimmed(const ac_session_t *s) { return s->quiet || s->status == AC_WORKING || s->status == AC_RUNNING; }

const char *ui_sub_text(const ac_session_t *s) {
    if (s->todo[0]) return s->todo;
    return s->status == AC_WAITING ? s->detail : "";
}

void ui_format_elapsed(int64_t seconds, char *out, size_t n) {
    if (seconds < 0) seconds = 0;
    if (seconds < 3600) snprintf(out, n, "%dM", (int)(seconds / 60));
    else if (seconds < 86400 && seconds % 3600 < 60) snprintf(out, n, "%dH", (int)(seconds / 3600));
    else if (seconds < 86400) snprintf(out, n, "%dH%dM", (int)(seconds / 3600), (int)(seconds % 3600 / 60));
    else if (seconds < 2 * 86400) snprintf(out, n, "1D%dH", (int)(seconds % 86400 / 3600));
    else snprintf(out, n, "%dD", (int)(seconds / 86400));
}
