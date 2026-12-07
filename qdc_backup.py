"""Encrypt a bounded QDC configuration snapshot with age; restore to a new directory."""
import argparse
import base64
import binascii
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

CONFIG_FILES = frozenset({
    "contacts.env", "contacts.txt", "notify.json", "outbound.json",
    "realtime.key", "relay.env", "voice.env",
})
MAX_FILE = 1024 * 1024
MAX_ARCHIVE = 10 * MAX_FILE


def read_file(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o007:
            raise ValueError("snapshot inputs must be private regular files")
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("snapshot input exceeds limit")
    return data


def age(arguments, data):
    result = subprocess.run(["age", *arguments], input=data, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=30, check=True)
    if not result.stdout or len(result.stdout) > MAX_ARCHIVE:
        raise ValueError("invalid snapshot size")
    return result.stdout


def outside_git(path):
    parent = path.parent.resolve(strict=True)
    if any((directory / ".git").exists() for directory in (parent, *parent.parents)):
        raise ValueError("snapshot output must be outside Git")
    return parent / path.name


def backup(config_root, recipients, target):
    target = outside_git(target)
    if target.suffix != ".age":
        raise ValueError("encrypted output must use .age")
    contents = {}
    for name in sorted(CONFIG_FILES):
        try:
            contents[name] = base64.b64encode(read_file(config_root / name, MAX_FILE)).decode("ascii")
        except FileNotFoundError:
            continue
    if not contents:
        raise ValueError("no supported QDC configuration files found")
    ciphertext = age(["--encrypt", "--recipients-file", str(recipients.resolve(strict=True))],
                     json.dumps({"version": 1, "files": contents}).encode("utf-8"))
    # Publish the encrypted file only after a complete write, with no overwrite.
    with tempfile.NamedTemporaryFile(dir=target.parent) as stream:
        stream.write(ciphertext)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, target)


def restore(source, identity, target):
    target = outside_git(target)
    target.mkdir(mode=0o700)
    try:
        data = age(["--decrypt", "--identity", str(identity.resolve(strict=True))],
                   read_file(source, MAX_ARCHIVE))
        manifest = json.loads(data)
        if (not isinstance(manifest, dict) or set(manifest) != {"version", "files"}
                or type(manifest["version"]) is not int or manifest["version"] != 1
                or not isinstance(manifest["files"], dict) or not manifest["files"]
                or set(manifest["files"]) - CONFIG_FILES):
            raise ValueError("invalid snapshot manifest")
        for name, encoded in manifest["files"].items():
            if not isinstance(encoded, str):
                raise ValueError("invalid snapshot entry")
            contents = base64.b64decode(encoded, validate=True)
            if len(contents) > MAX_FILE:
                raise ValueError("snapshot entry exceeds limit")
            fd = os.open(target / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(contents)
    except Exception:
        shutil.rmtree(target)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("save")
    save.add_argument("config_dir", type=Path)
    save.add_argument("recipients", type=Path)
    save.add_argument("archive", type=Path)
    load = commands.add_parser("restore")
    load.add_argument("archive", type=Path)
    load.add_argument("identity", type=Path)
    load.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "save":
            backup(args.config_dir, args.recipients, args.archive)
        else:
            restore(args.archive, args.identity, args.new_directory)
    except (OSError, ValueError, binascii.Error, subprocess.SubprocessError):
        print("qdc_snapshot_failed", file=sys.stderr)
        return 1
    print("qdc_snapshot_complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
