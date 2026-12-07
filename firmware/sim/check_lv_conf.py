#!/usr/bin/env python3
"""Checks that the simulator's lv_conf.h agrees with the firmware's sdkconfig.defaults on every LVGL
option both of them set, so that the screenshots are drawn by the LVGL the board runs.
    check_lv_conf.py lv_conf.h sdkconfig.defaults LVGL_DIR/Kconfig
Run via `make check-lv-conf` (and `make test`).

sdkconfig.defaults sets CONFIG_LV_<NAME>=y/n/<value>, which stands for LV_<NAME> 1/0/<value>; but an
option of a Kconfig choice is set by naming the one chosen (CONFIG_LV_COLOR_DEPTH_16=y), and stands for
a value of another option (LV_COLOR_DEPTH 16). CHOICES says which, as LVGL's Kconfig and its
src/lv_conf_kconfig.h do; a choice sdkconfig.defaults makes that is not in it fails the check, so none
is passed over."""
import re
import sys

CHOICES = {
    "LV_COLOR_DEPTH_16": ("LV_COLOR_DEPTH", "16"),
    "LV_LOG_LEVEL_WARN": ("LV_LOG_LEVEL", "LV_LOG_LEVEL_WARN"),
    "LV_FONT_DEFAULT_MONTSERRAT_14": ("LV_FONT_DEFAULT", "&lv_font_montserrat_14"),
    "LV_USE_CLIB_SPRINTF": ("LV_USE_STDLIB_SPRINTF", "LV_STDLIB_CLIB"),
    "LV_USE_CLIB_STRING": ("LV_USE_STDLIB_STRING", "LV_STDLIB_CLIB"),
    "LV_USE_CUSTOM_MALLOC": ("LV_USE_STDLIB_MALLOC", "LV_STDLIB_CUSTOM"),
}
# Where the two differ on purpose, and why no pixel depends on it.
DIFFER = {
    "LV_USE_STDLIB_MALLOC": "the firmware's LVGL heap is in PSRAM (src/lv_mem_psram.c); the simulator's is the C library's",
}
# Options that say how LVGL is configured, not what it does.
ABOUT_CONFIG = {"LV_CONF_SKIP"}


def lv_conf(path):
    """{LV_NAME: value} for each #define in lv_conf.h."""
    return dict(re.findall(r"^#define (LV_\w+) +(.+?)\s*$", open(path).read(), re.M))


def sdkconfig(path):
    """{LV_NAME: "y" | "n" | value} for each CONFIG_LV_ line."""
    return dict(re.findall(r"^CONFIG_(LV_\w+)=(.*?)\s*$", open(path).read(), re.M))


def kconfig_choice_options(path):
    """The names of the options inside LVGL's Kconfig choices."""
    names, depth = set(), 0
    for line in open(path):
        word = line.split()[:2]
        if word[:1] == ["choice"]:
            depth += 1
        elif word[:1] == ["endchoice"]:
            depth -= 1
        elif depth and len(word) == 2 and word[0] == "config":
            names.add(word[1])
    return names


def main():
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    sim, firmware, choices = lv_conf(sys.argv[1]), sdkconfig(sys.argv[2]), kconfig_choice_options(sys.argv[3])
    problems, compared, firmware_only = [], [], []
    for name, value in firmware.items():
        if name in ABOUT_CONFIG:
            continue
        if name in choices:
            if name not in CHOICES:
                problems.append(f"CONFIG_{name} is a Kconfig choice this script does not know: add it to CHOICES")
                continue
            if value != "y":
                continue  # a choice not taken says nothing
            option, want = CHOICES[name]
        else:
            option, want = name, {"y": "1", "n": "0"}.get(value, value)
        if option not in sim:
            firmware_only.append(option)
            continue
        compared.append(option)
        if (sim[option] != want) != (option in DIFFER):
            problems.append(f"{option}: lv_conf.h has {sim[option]}, sdkconfig.defaults has {want} (CONFIG_{name}={value})"
                            + (": no longer different, take it out of DIFFER" if option in DIFFER else ""))
    for option in DIFFER:
        if option not in compared:
            problems.append(f"{option} is in DIFFER but no longer set by both: take it out")
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print(f"lv_conf.h agrees with sdkconfig.defaults on the {len(compared)} options both set "
          f"({', '.join(sorted(DIFFER))} differ on purpose); the firmware alone sets {', '.join(sorted(firmware_only)) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
