#!/usr/bin/env python3
"""Release: packages the firmware that `install.sh firmware --no-flash` has just built, as
.github/workflows/release.yml does it. Run with PlatformIO's own Python, whose esptool is the
one the build used:

    "$PIO_HOME/penv/bin/python" .github/scripts/package_release.py VERSION OUT_DIR

It writes
    OUT_DIR/release/agent-control-VERSION-factory.bin   bootloader, partition table, otadata and
                                                        app in one, for a fresh board, at offset 0
    OUT_DIR/release/agent-control-VERSION-ota.bin       the app alone: firmware.bin, for OTA
    OUT_DIR/release/SHA256SUMS                          both, as sha256sum -c reads them
    OUT_DIR/pages/flash/                                the browser flasher (docs/flash) with its
                                                        manifest filled in and the factory image

Where each part goes is the build's own flasher_args.json (what idf.py flash would write), checked
against the partition table the build made. Its file names are CMake's, which PlatformIO does not
produce, so each part is taken by its role from the file PlatformIO made for it. The merged image
is then checked part by part against the files it was made from.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD = os.path.join(ROOT, "firmware", ".pio", "build", "waveshare7")
FLASHER = os.path.join(ROOT, "docs", "flash")

# flasher_args.json's role -> the file PlatformIO built for it
PARTS = {
    "bootloader": "bootloader.bin",
    "partition-table": "partitions.bin",
    "otadata": "ota_data_initial.bin",
    "app": "firmware.bin",
}


# esptool's chip name -> ESP Web Tools' chipFamily
CHIP_FAMILY = {"esp32s3": "ESP32-S3"}


def fail(message):
    sys.exit("package_release: " + message)


def esptool(*args):
    command = [sys.executable, "-m", "esptool", *args]
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def partition_table(path):
    """The entries of a binary partition table: (type, subtype, offset, size, name)."""
    data = open(path, "rb").read()
    entries = []
    for at in range(0, len(data), 32):
        entry = data[at:at + 32]
        if entry[:2] != b"\xaa\x50":  # anything else (the MD5 entry, 0xff padding) ends the table
            break
        _, kind, subtype, offset, size, name, _ = struct.unpack("<2sBBII16sI", entry)
        entries.append((kind, subtype, offset, size, name.rstrip(b"\0").decode()))
    if not entries:
        fail("%s holds no partitions" % path)
    return entries


def layout():
    """[(offset, role, path)] in flash order, and the esptool flash settings."""
    args = json.load(open(os.path.join(BUILD, "flasher_args.json")))
    parts = []
    for role, name in PARTS.items():
        if role not in args:
            fail("flasher_args.json has no %s" % role)
        if args[role].get("encrypted") != "false":
            fail("flasher_args.json's %s is encrypted" % role)
        path = os.path.join(BUILD, name)
        if not os.path.isfile(path):
            fail("the build made no %s" % name)
        parts.append((int(args[role]["offset"], 16), role, path))
    parts.sort()
    listed = sorted(int(offset, 16) for offset in args["flash_files"])
    if listed != [offset for offset, _, _ in parts]:
        fail("flasher_args.json writes at %s, and this packs %s: a part was added to the build"
             % ([hex(o) for o in listed], [hex(o) for o, _, _ in parts]))

    # The partition table the build made must agree: otadata where it says, the app in the
    # first app slot (where otadata_initial boots from), and with room for it there.
    where = {role: (offset, path) for offset, role, path in parts}
    table = partition_table(where["partition-table"][1])
    otadata = [e for e in table if e[0] == 0x01 and e[1] == 0x00]
    apps = sorted((e for e in table if e[0] == 0x00), key=lambda e: e[2])
    if [e[2] for e in otadata] != [where["otadata"][0]]:
        fail("otadata is at %s in the partition table" % [hex(e[2]) for e in otadata])
    if not apps or apps[0][2] != where["app"][0]:
        fail("the first app slot is not at %#x, where the app goes" % where["app"][0])
    slot = apps[0]
    if os.path.getsize(where["app"][1]) > slot[3]:
        fail("the app is larger than its slot %s" % slot[4])
    if os.path.getsize(where["otadata"][1]) > otadata[0][3]:
        fail("ota_data_initial.bin is larger than the otadata partition")

    chip = args["extra_esptool_args"]["chip"]
    settings = args["flash_settings"]
    flash = ["--flash-mode", settings["flash_mode"], "--flash-freq", settings["flash_freq"],
             "--flash-size", settings["flash_size"]]
    return parts, chip, flash


def check_merged(merged, parts):
    """Each part is in the merged image at its offset, byte for byte, and it ends with the app."""
    data = open(merged, "rb").read()
    for offset, role, path in parts:
        part = open(path, "rb").read()
        if data[offset:offset + len(part)] != part:
            fail("the merged image's %s at %#x differs from %s" % (role, offset, os.path.basename(path)))
        print("  %-15s at %#08x, %8d bytes: identical to %s" % (role, offset, len(part), os.path.basename(path)))
    end = max(offset + os.path.getsize(path) for offset, _, path in parts)
    if len(data) != end:
        fail("the merged image is %d bytes, and its last part ends at %d" % (len(data), end))


def app_version(path):
    """The version in an app image's ESP-IDF app description (esp_app_desc_t), which the board
    reports and ota_push.py compares: git describe's, at the build."""
    with open(path, "rb") as f:
        f.seek(0x20)  # the image header (24 bytes) and the first segment's header (8)
        desc = f.read(48)
    magic, _, _, version = struct.unpack("<II8s32s", desc)
    if magic != 0xABCD5432:
        fail("%s has no app description" % path)
    return version.split(b"\0")[0].decode()


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main(version, out):
    if not version or "/" in version or version.startswith("."):
        fail("not a version: %r" % version)
    parts, chip, flash = layout()
    app = dict((role, path) for _, role, path in parts)["app"]
    if app_version(app) != version:
        fail("the app was built as version %r, and this is %r" % (app_version(app), version))
    release = os.path.join(out, "release")
    site = os.path.join(out, "pages", "flash")
    for directory in (release, site):
        shutil.rmtree(directory, ignore_errors=True)
        os.makedirs(directory)

    factory_name = "agent-control-%s-factory.bin" % version
    ota_name = "agent-control-%s-ota.bin" % version
    factory = os.path.join(release, factory_name)
    ota = os.path.join(release, ota_name)
    merge = []
    for offset, _, path in parts:
        merge += ["%#x" % offset, path]
    esptool("--chip", chip, "merge-bin", "-o", factory, *flash, *merge)
    shutil.copyfile(app, ota)

    print("Checking %s:" % factory_name)
    check_merged(factory, parts)
    esptool("--chip", chip, "image-info", factory)  # the bootloader's header, as the ROM reads it at 0
    esptool("--chip", chip, "image-info", ota)

    with open(os.path.join(release, "SHA256SUMS"), "w") as f:
        for name in (factory_name, ota_name):
            f.write("%s  %s\n" % (sha256(os.path.join(release, name)), name))

    # The flasher: its page, its manifest with this release in it, and the image beside them,
    # since the page cannot fetch a release asset (no CORS headers there).
    shutil.copyfile(os.path.join(FLASHER, "index.html"), os.path.join(site, "index.html"))
    shutil.copyfile(factory, os.path.join(site, factory_name))
    template = open(os.path.join(FLASHER, "manifest.json"), encoding="utf-8").read()
    text = template.replace("@VERSION@", version).replace("@FACTORY_BIN@", factory_name)
    if "@" in text:
        fail("docs/flash/manifest.json has a placeholder this does not fill")
    manifest = json.loads(text)
    [build] = manifest["builds"]
    if build["chipFamily"] != CHIP_FAMILY.get(chip) or build["parts"] != [{"path": factory_name, "offset": 0}]:
        fail("docs/flash/manifest.json does not flash the factory image at 0 on an %s" % chip)
    with open(os.path.join(site, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")

    print("\n" + open(os.path.join(release, "SHA256SUMS")).read(), end="")
    for directory in (release, site):
        for name in sorted(os.listdir(directory)):
            print("%-60s %9d bytes" % (os.path.relpath(os.path.join(directory, name), out),
                                       os.path.getsize(os.path.join(directory, name))))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__.strip())
    main(sys.argv[1], sys.argv[2])
