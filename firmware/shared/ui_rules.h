/* What the screen decides about sessions, apart from LVGL: which rows are dimmed, what a row's
 * second line says, how long a state has lasted, and whether anything wants the person's
 * attention. Plain C, so the simulator's tests (../sim/test_shared.c) run it on its own. */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model.h"

/* DONE sessions with something left for the person to check: those not shown dimmed. */
int ac_done_to_check(const ac_model_t *m);

/* True while any session is working, running or needs input, or has finished and has a result
 * waiting to be looked at (done, failed): the backlight follows it (ui_attention). */
bool ac_wants_attention(const ac_model_t *m);

/* A row with nothing the person can do about it, drawn dimmed: finished with nothing asked of
 * them (`quiet`), or still working. */
bool ui_row_dimmed(const ac_session_t *s);

/* Under a row's title: what is left for the person to do, once the session has stopped; failing
 * that, what it waits for; else nothing. */
const char *ui_sub_text(const ac_session_t *s);

/* How long a state has lasted, compact, to share the line under the pill with the session's
 * cost: "0M", "34M", "2H", "2H4M", "1D4H", "3D". A negative span counts as none. */
void ui_format_elapsed(int64_t seconds, char *out, size_t n);
