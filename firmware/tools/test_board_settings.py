"""Tests for board_settings.py: python3 -m unittest test_board_settings (stdlib only, Python 3.8 on)."""
import contextlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import board_settings

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.join(HERE, "..", "shared")
EXAMPLE = os.path.join(HERE, "..", "secrets.ini.example")
AWKWARD = "p w;x#y&|<>(){}\"q'\\ $HOME `x` %d%% ??/ café ☕"
GOOD = """[secrets]
wifi_ssid = My Network
wifi_password = %s
hub_url = http://192.0.2.10:8767
device_key = abc123
"""


class BoardSettingsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "secrets.ini")

    def read(self, text):
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return board_settings.read(self.path)

    def problems(self, text):
        with self.assertRaises(board_settings.SettingsError) as raised:
            self.read(text)
        return str(raised.exception)

    def test_the_example_makes_a_generic_image(self):
        with open(EXAMPLE, encoding="utf-8") as f:
            values = self.read(f.read())
        self.assertEqual(set(values), set(board_settings.SETTINGS))
        for name in board_settings.MAY_BE_EMPTY:
            self.assertEqual(values[name], "", name)
        self.assertEqual(values["timezone"], "auto")

    def test_an_empty_time_zone_is_the_hubs(self):
        self.assertEqual(self.read((GOOD % "12345678") + "timezone =\n")["timezone"], "auto")

    def test_the_wifi_name_and_password_go_together(self):
        self.assertIn("go together", self.problems("wifi_ssid = My Network\n"))
        self.assertIn("go together", self.problems("wifi_password = 12345678\n"))
        self.assertEqual(self.read("hub_url = http://192.0.2.10:8767\n")["wifi_ssid"], "")

    def test_only_the_wifi_hub_and_key_may_be_empty(self):
        text = self.problems("hostname =\nleds_gpio =\n")
        self.assertIn("line 1: hostname must be", text)
        self.assertIn("line 2: leds_gpio must be", text)

    def test_a_value_is_read_as_it_is_written(self):
        values = self.read(GOOD % AWKWARD)
        self.assertEqual(values["wifi_password"], AWKWARD)
        self.assertEqual(values["wifi_ssid"], "My Network")

    def test_what_is_left_out_gets_its_default(self):
        values = self.read(GOOD % "12345678")
        self.assertEqual((values["hostname"], values["timezone"], values["leds_gpio"]), ("agent-display", "auto", "-1"))

    def test_windows_line_ends_and_a_byte_order_mark(self):
        values = self.read("﻿" + (GOOD % "12345678").replace("\n", "\r\n"))
        self.assertEqual(values["wifi_password"], "12345678")

    def test_every_problem_is_reported_with_its_line(self):
        text = self.problems(
            "wifi_ssid = a\nwifi_ssid = b\nbogus = 1\nnonsense\nwifi_password = short\n"
            "hub_url = 192.0.2.10:8767\nleds_gpio = 99\nhostname = -x\ntimezone = Europe London\n")
        for expected in ("line 2: wifi_ssid is set twice", "line 3: there is no setting called 'bogus'",
                         "line 4: not a comment", "line 5: wifi_password is 5 bytes long", "line 6: hub_url must be",
                         "line 7: leds_gpio must be", "line 8: hostname must be", "line 9: timezone must be"):
            self.assertIn(expected, text)

    def test_a_missing_file_says_what_to_do(self):
        with self.assertRaises(board_settings.SettingsError) as raised:
            board_settings.read(os.path.join(self.dir, "none.ini"))
        self.assertIn("install.sh firmware", str(raised.exception))

    def test_lengths_are_counted_in_bytes(self):
        self.assertIsNone(board_settings.problem("wifi_ssid", "x" * 32))
        self.assertIsNotNone(board_settings.problem("wifi_ssid", "x" * 33))
        self.assertIsNotNone(board_settings.problem("wifi_ssid", "é" * 17))
        self.assertIsNone(board_settings.problem("wifi_password", "x" * 63))
        self.assertIsNotNone(board_settings.problem("wifi_password", "x" * 64))

    def test_a_quoted_time_zone_name_is_allowed(self):
        self.assertIsNone(board_settings.problem("timezone", "<+04>-4"))

    def test_the_header_is_only_rewritten_when_it_changes(self):
        values = self.read(GOOD % AWKWARD)
        path = board_settings.write_header(values, os.path.join(self.dir, "out"))
        os.utime(path, (1, 1))
        board_settings.write_header(values, os.path.join(self.dir, "out"))
        self.assertEqual(os.path.getmtime(path), 1)
        values["hostname"] = "other"
        board_settings.write_header(values, os.path.join(self.dir, "out"))
        self.assertNotEqual(os.path.getmtime(path), 1)

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_a_c_compiler_reads_the_header_back_as_it_was_written(self):
        values = self.read((GOOD % AWKWARD) + "leds_gpio = 6\n")
        board_settings.write_header(values, self.dir)
        source = os.path.join(self.dir, "t.c")
        with open(source, "w") as f:
            f.write('#include <stdio.h>\n#include "ac_settings.h"\n'
                    '_Static_assert(AC_DEVICE_KEY_MAX == %d && AC_WIFI_PASSWORD_MIN == 8 && AC_LEDS_GPIO_MIN == -1, "bounds");\n'
                    'int main(void) { fputs(AC_WIFI_PASSWORD, stdout); return AC_LEDS_GPIO + AC_ROTATE_180; }\n'
                    % board_settings.DEVICE_KEY_MAX)
        program = os.path.join(self.dir, "t")
        subprocess.check_call(["cc", "-Wall", "-Werror", "-o", program, source])
        result = subprocess.run([program], stdout=subprocess.PIPE)
        self.assertEqual(result.stdout.decode("utf-8"), AWKWARD)
        self.assertEqual(result.returncode, 6)

    def test_the_command_line(self):
        self.read(GOOD % AWKWARD)
        script = os.path.join(HERE, "board_settings.py")
        run = lambda *args, **kw: subprocess.run([sys.executable, script] + list(args), stdout=subprocess.PIPE,
                                                 stderr=subprocess.PIPE, **kw)
        self.assertEqual(run("check", self.path).returncode, 0)
        self.assertEqual(run("get", "wifi_password", self.path).stdout.decode("utf-8").rstrip("\n"), AWKWARD)
        self.assertEqual(run("value", "wifi_password", input=AWKWARD.encode("utf-8")).returncode, 0)
        short = run("value", "wifi_password", input=b"short")
        self.assertEqual(short.returncode, 1)
        self.assertIn(b"5 bytes long", short.stderr)
        self.assertEqual(run("header", os.path.join(self.dir, "h"), self.path).returncode, 0)
        with open(os.path.join(self.dir, "h", board_settings.HEADER_NAME), encoding="utf-8") as f:
            self.assertIn("#define AC_DEVICE_KEY_MAX %d\n" % board_settings.DEVICE_KEY_MAX, f.read())

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_the_firmware_checks_values_as_this_does(self):
        """../shared/settings_rules.c, which checks what reaches the board over the network, says yes and no to
        the same values as problem() does, for every setting: the rules are written twice, and kept in step here."""
        board_settings.write_header(self.read(GOOD % "12345678"), self.dir)
        source, program = os.path.join(self.dir, "rules.c"), os.path.join(self.dir, "rules")
        with open(source, "w") as f:
            f.write('#include <stdio.h>\n#include <string.h>\n#include "settings_rules.h"\n'
                    'int main(void) {\n'
                    '    static char in[1 << 20], why[256];\n'
                    '    size_t n = fread(in, 1, sizeof(in) - 1, stdin);\n'
                    '    for (char *c = in; c < in + n; c += strlen(c) + 1) {\n'  # name NUL value NUL ...
                    '        int s = setting_find(c);\n'
                    '        c += strlen(c) + 1;\n'
                    '        putchar(s < 0 ? \'?\' : setting_check(s, c, why, sizeof(why)) ? \'1\' : \'0\');\n'
                    '    }\n'
                    '    return 0;\n'
                    '}\n')
        subprocess.check_call(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-I", SHARED, "-I", self.dir, "-o", program,
                               source, os.path.join(SHARED, "settings_rules.c")])
        values = ["", "a", "0", "1", "-1", "-0", "00", "007", "+1", " 1", "1 ", "1.0", "48", "49", "-2", "\u0663",
                  "99999999999999999999", "-99999999999999999999", "--1", "-", "auto", "UTC0", "<+04>-4", "CET-1CEST,M3.5.0,M10.5.0/3",
                  "Europe London", "agent-display", "-x", "x-", "a--b", "a_b", "a.b", "\u00e9", "caf\u00e9", "\u2615",
                  "http://192.0.2.10:8767", "https://hub.example:443", "http://", "https://", "http:/x", "ftp://x", "http://a/b",
                  "http://a b", "http://\u00e9", "HTTP://x", "http://x.local:8767", "http://x?y#z", "http://x\\y",
                  AWKWARD, "\x01", "\x7f", "a\tb", "~", "a b", "\u00a0"]
        for size in (1, 7, 8, 31, 32, 33, 62, 63, 64, 99, 100, 101, 127, 128, 129):
            values += ["x" * size, "\u00e9" * (size // 2) + "x" * (size % 2), "http://" + "x" * (size - 7)]
            values += ["a" + "-" * (size - 2) + "b" if size > 1 else "a", "1" * size, "0" * (size - 1) + "1"]
        cases = [(name, value) for name in board_settings.SETTINGS for value in values]
        data = b"".join(name.encode() + b"\0" + value.encode("utf-8") + b"\0" for name, value in cases)
        verdicts = subprocess.run([program], input=data, stdout=subprocess.PIPE, check=True).stdout.decode()
        self.assertEqual(len(verdicts), len(cases))
        differ = [(name, value, "C says " + ("yes" if c == "1" else "no"))
                  for (name, value), c in zip(cases, verdicts) if (c == "1") != (board_settings.problem(name, value) is None)]
        self.assertEqual(differ, [])



class Board(http.server.BaseHTTPRequestHandler):
    """A board's POST /settings: keeps what it was sent, answers what the test says."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Content-Type"),
                                     json.loads(body.decode("utf-8"))))
        status, answer = self.server.answer
        data = json.dumps(answer).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class PushTest(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Board)
        self.server.requests = []
        self.server.answer = (200, {"changed": ["hub_url"], "restart_needed": True, "restarting": False})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host = "127.0.0.1:%d" % self.server.server_address[1]
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        # no secrets.ini, and no DEVICE_KEY, unless a test gives one
        patches = [mock.patch.object(board_settings, "DEFAULT_PATH", os.path.join(self.dir, "secrets.ini")),
                   mock.patch.dict(os.environ)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("DEVICE_KEY", None)

    def push(self, *args):
        """What `board_settings.py push ARGS` prints, or raises SystemExit with what it says is wrong."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            board_settings.main(["board_settings.py", "push", "--host", self.host] + list(args))
        return out.getvalue()

    def refused(self, *args):
        with self.assertRaises(SystemExit) as raised:
            self.push(*args)
        return str(raised.exception.code)

    def test_the_values_go_as_json_with_the_key(self):
        said = self.push("--key", "k3y", "hub_url=http://my-hub.local:8767", "timezone=<+04>-4", "device_key=a=b")
        path, auth, kind, body = self.server.requests[0]
        self.assertEqual((path, auth, kind), ("/settings", "Bearer k3y", "application/json"))
        self.assertEqual(body, {"hub_url": "http://my-hub.local:8767", "timezone": "<+04>-4", "device_key": "a=b"})
        self.assertIn("changed hub_url", said)
        self.assertIn("next restart", said)

    def test_restart(self):
        self.server.answer = (200, {"changed": [], "restart_needed": False, "restarting": True})
        said = self.push("--key", "k", "--restart", "rotate_180=1")
        self.assertEqual(self.server.requests[0][0], "/settings?restart=1")
        self.assertIn("nothing changed", said)
        self.assertIn("restarting", said)

    def test_the_key_from_the_environment_then_secrets_ini(self):
        with open(board_settings.DEFAULT_PATH, "w", encoding="utf-8") as f:
            f.write(GOOD % "12345678")
        self.push("hostname=lounge")
        os.environ["DEVICE_KEY"] = "from-env"
        self.push("hostname=lounge")
        self.assertEqual([r[1] for r in self.server.requests], ["Bearer abc123", "Bearer from-env"])

    def test_no_key_at_all_for_a_board_that_has_none(self):
        self.push("wifi_ssid=My Network", "wifi_password=12345678")
        self.assertIsNone(self.server.requests[0][1])
        self.assertEqual(self.server.requests[0][3], {"wifi_ssid": "My Network", "wifi_password": "12345678"})

    def test_every_value_is_checked_here_first(self):
        said = self.refused("--key", "k", "wifi_password=short", "bogus=1", "nonsense", "leds_gpio=6", "leds_gpio=7")
        for expected in ("wifi_password is 5 bytes long", "no setting called 'bogus'", "'nonsense' is not NAME=VALUE",
                         "leds_gpio is given twice"):
            self.assertIn(expected, said)
        self.assertEqual(self.server.requests, [])

    def test_what_the_board_says_is_wrong(self):
        self.server.answer = (401, {"error": "bad or missing bearer token"})
        self.assertIn("refuses the device key", self.refused("--key", "wrong", "hostname=x"))
        self.server.answer = (400, {"setting": "hub_url", "error": "must be http://address:port"})
        self.assertIn("answered 400", self.refused("--key", "k", "hostname=x"))

    def test_no_board_there(self):
        self.server.shutdown()
        self.server.server_close()
        self.assertIn("no answer from", self.refused("--key", "k", "hostname=x"))


if __name__ == "__main__":
    unittest.main()
