# Desktop renderer for the display's UI: the same ui.c and fleet.c as the firmware,
# drawn by LVGL into a frame buffer and saved as PNGs. `make png` writes out/*.png;
# `make gif` plays the README's demos through a simulated touch screen into out/*.gif.
#   make test        the shared code's own tests (test_shared.c, on answers the hub's
#                    fleet.py writes), and lv_conf.h checked against ../sdkconfig.defaults
#   make check-png   the screenshots' pixels checked against golden.sha256
#   make golden      golden.sha256 written afresh, after a change that is meant to show
# LVGL and cJSON are cloned at the versions the firmware is built with: LVGL at the one
# ../src/idf_component.yml pins, cJSON at the release ESP-IDF 5.5.6 carries (the ESP32
# platform platformio.ini pins). A clone left from an older pin is refused: delete it.
LVGL_VERSION := $(shell sed -nE 's|^ *lvgl/lvgl: *"([0-9.]+)" *$$|\1|p' ../src/idf_component.yml)
ifeq ($(LVGL_VERSION),)
$(error no lvgl/lvgl version found in ../src/idf_component.yml)
endif
CJSON_VERSION = 1.7.19
LVGL_DIR ?= lvgl
CJSON_DIR ?= cJSON
CC ?= gcc
CFLAGS = -O1 -g -std=gnu11 -Wall -Wno-unused-function -DLV_CONF_INCLUDE_SIMPLE \
         -I. -I$(LVGL_DIR) -I../shared -I$(CJSON_DIR) \
         -DSIM_TTF='"../shared/fonts/Antonio-Bold.ttf"'
LVGL_SRC = $(shell find $(LVGL_DIR)/src -name '*.c' 2>/dev/null)
SRC = sim_main.c ../shared/fleet.c ../shared/ui.c ../shared/ui_wifi.c ../shared/ui_rules.c $(CJSON_DIR)/cJSON.c
OBJ = $(patsubst %.c,build/%.o,$(notdir $(SRC))) $(patsubst $(LVGL_DIR)/%.c,build/lvgl/%.o,$(LVGL_SRC))
HEADERS = $(wildcard ../shared/*.h) lv_conf.h
# The tests need no LVGL; they run under the sanitizers, so an overrun fails them. The settings' bounds come
# from the header the firmware's build writes (tools/board_settings.py), here from secrets.ini.example.
SETTINGS_H = build/settings/ac_settings.h
TEST_CFLAGS = -O1 -g -std=gnu11 -Wall -Wextra -I../shared -I$(CJSON_DIR) -I$(dir $(SETTINGS_H)) \
              -fsanitize=address,undefined -fno-sanitize-recover=all
TEST_SRC = test_shared.c ../shared/fleet.c ../shared/ui_rules.c ../shared/settings_rules.c ../shared/setup_rules.c $(CJSON_DIR)/cJSON.c

# The version a clone holds, from its header's MAJOR, MINOR and PATCH.
version_of = $$(sed -nE 's/^\#define $(2)_(MAJOR|MINOR|PATCH) +([0-9]+).*/\2/p' $(1) | paste -sd. -)
check_version = @have=$(call version_of,$(1),$(2)); [ "$$have" = "$(3)" ] || \
	{ echo "$(1) is version $$have, not the $(3) the firmware builds with: delete $(dir $(1)) and make again" >&2; exit 1; }

# Clone LVGL and cJSON first, then make the binary in a second pass so their sources are found.
all: sources
	@$(MAKE) --no-print-directory build/sim

sources: | $(LVGL_DIR) $(CJSON_DIR)
	$(call check_version,$(LVGL_DIR)/lv_version.h,LVGL_VERSION,$(LVGL_VERSION))
	$(call check_version,$(CJSON_DIR)/cJSON.h,CJSON_VERSION,$(CJSON_VERSION))

$(LVGL_DIR):
	git -c advice.detachedHead=false clone -q --depth 1 --branch v$(LVGL_VERSION) https://github.com/lvgl/lvgl.git $(LVGL_DIR)

$(CJSON_DIR):
	git -c advice.detachedHead=false clone -q --depth 1 --branch v$(CJSON_VERSION) https://github.com/DaveGamble/cJSON.git $(CJSON_DIR)

build/sim: $(OBJ)
	$(CC) $(OBJ) -o $@ -lm

build/lvgl/%.o: $(LVGL_DIR)/%.c lv_conf.h
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@

build/%.o: %.c $(HEADERS)
	@mkdir -p build
	$(CC) $(CFLAGS) -c $< -o $@
build/%.o: ../shared/%.c $(HEADERS)
	@mkdir -p build
	$(CC) $(CFLAGS) -c $< -o $@
build/cJSON.o: $(CJSON_DIR)/cJSON.c
	@mkdir -p build
	$(CC) $(CFLAGS) -c $< -o $@

$(SETTINGS_H): ../tools/board_settings.py ../secrets.ini.example
	python3 ../tools/board_settings.py header $(dir $@) ../secrets.ini.example

build/test_shared: $(TEST_SRC) $(HEADERS) $(SETTINGS_H)
	@mkdir -p build
	$(CC) $(TEST_CFLAGS) $(TEST_SRC) -o $@ -lm

png: all
	python3 render.py

gif: all
	python3 render.py --gif

test: sources check-lv-conf
	@$(MAKE) --no-print-directory build/test_shared
	python3 test_fixtures.py build/fixtures
	build/test_shared build/fixtures

check-lv-conf: sources
	python3 check_lv_conf.py lv_conf.h ../sdkconfig.defaults $(LVGL_DIR)/Kconfig

# At the size and in the time zone the golden pixels were drawn in, whatever the environment says.
check-png: all
	SIM_SIZE= TZ=UTC0 python3 render.py --check golden.sha256

golden: all
	SIM_SIZE= TZ=UTC0 python3 render.py --golden golden.sha256

clean:
	rm -rf build out

.PHONY: all sources png gif test check-lv-conf check-png golden clean
