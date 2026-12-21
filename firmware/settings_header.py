# PlatformIO extra script, run before each build: checks secrets.ini and writes it out
# as ac_settings.h in the build directory, which the sources include. The values go
# from the file to the compiler as C strings, so any character in a Wi-Fi name or
# password arrives as it was typed. tools/board_settings.py has the rules.
import os
import subprocess
import sys

Import("env")

project = env.subst("$PROJECT_DIR")
sys.path.insert(0, os.path.join(project, "tools"))
import board_settings

# sdkconfig.<env> is made from sdkconfig.defaults by the first build and then kept, so
# it goes stale when the defaults change (a git pull): it is made again from them.
sdkconfig = os.path.join(project, "sdkconfig." + env.subst("$PIOENV"))
defaults = os.path.join(project, "sdkconfig.defaults")
if os.path.isfile(sdkconfig) and os.path.getmtime(defaults) > os.path.getmtime(sdkconfig):
    print("sdkconfig.defaults has changed: making %s from it again" % os.path.basename(sdkconfig))
    os.remove(sdkconfig)

# The firmware's version is what git describe says when CMake configures, which PlatformIO has it do again
# only when a build file changes: after a git pull that changes none, the new build would carry the old
# version. Without its cache, CMake configures again.
build = env.subst("$BUILD_DIR")
try:
    version = subprocess.run(["git", "describe", "--always", "--tags", "--dirty"], cwd=project,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True).stdout.strip()
except OSError:
    version = ""  # no git: ESP-IDF calls it version 1
stamp = os.path.join(build, "git_version")
cache = os.path.join(build, "CMakeCache.txt")
if not env.IsCleanTarget():
    if os.path.isfile(cache) and (not os.path.isfile(stamp) or open(stamp).read() != version):
        os.remove(cache)
    os.makedirs(build, exist_ok=True)
    with open(stamp, "w") as f:
        f.write(version)

directory = os.path.join(build, "settings")
env.Append(CPPPATH=[directory])
if not env.IsCleanTarget():
    try:
        board_settings.write_header(board_settings.read(os.path.join(project, "secrets.ini")), directory)
    except board_settings.SettingsError as error:
        sys.stderr.write("\nThe board's settings:\n%s\n\n" % error)
        env.Exit(1)
