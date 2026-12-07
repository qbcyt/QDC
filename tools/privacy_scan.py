"""Check QDC text sources and optional Git history without printing matched values."""
import argparse
import hashlib
import ipaddress
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "numeric address": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    "phone-like": r"(?<![A-Za-z0-9])(?:\+?\d[ -]?){9,15}(?![A-Za-z0-9])",
    "user path": r"/(?:Users|home)/[^/\s]+|(?<![\w/])/(?:root)/",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "credential": r"(?i)\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})",
    "Telegram token": r"(?<![\d:])\d{6,12}:[A-Za-z0-9_-]{30,}",
    "mac address": r"(?i)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}",
    "email": r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
}
V6_CANDIDATE = re.compile(r"(?<![\w:])[\da-fA-F:]*:[\da-fA-F:]*:[\da-fA-F:]+(?![\w:])")
PROHIBITED_NAMES = {"notify.json", "contacts.txt", "outbound.json", "tradingview.txt",
                    "sipis.json", "history.json", "recovery.json", "binding.json",
                    "register-order.json", "stun-mapping.json"}
PROHIBITED_SUFFIXES = {
    ".age", ".bak", ".csv", ".db", ".env", ".gz", ".key", ".log", ".mp3",
    ".pcm", ".pem", ".pub", ".so", ".sqlite", ".sqlite3", ".tar", ".wav", ".zip",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def findings(name, data):
    path = Path(name)
    if (path.name in PROHIBITED_NAMES or path.suffix in PROHIBITED_SUFFIXES
            or path.name.startswith(".env") and path.name != ".env.example"
            or any(part in {"backups", "recordings", "contacts"} for part in path.parts[:-1])):
        yield "prohibited file"
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        yield "non-UTF-8 text"
        return
    if "\0" in text:
        yield "binary content"
    upstream_license = (
        name == "third_party/chan_quectel/LICENSE.txt"
        and hashlib.sha256(data).hexdigest() == "596a342c351aba5e6fdcb1c573db044563e932a2bd5d3ae666873455a77ec7dd"
    )
    for category, pattern in PATTERNS.items():
        # The verified upstream license includes a public postal ZIP+4.
        if category == "phone-like" and upstream_license:
            continue
        if re.search(pattern, text):
            yield category
    for match in V6_CANDIDATE.finditer(text):
        try:
            address = ipaddress.IPv6Address(match[0])
        except ValueError:
            continue
        if not address.is_unspecified and not address.is_loopback:
            yield "IPv6 address"
            break


def names_at(tree):
    for record in git("ls-tree", "-r", "-z", tree).split(b"\0"):
        if record:
            metadata, _, name = record.partition(b"\t")
            mode, kind, sha = metadata.decode("ascii").split()
            yield name.decode("utf-8"), mode, kind, sha


def scan(history=False, staged=False):
    errors = set()
    blobs = {}
    if history or staged:
        trees = git("rev-list", "--all").decode("ascii").split() if history else [git("write-tree").decode().strip()]
        for tree in trees:
            for name, mode, kind, sha in names_at(tree):
                if kind != "blob" or mode == "120000":
                    errors.add((name, "non-regular tree entry"))
                    continue
                blobs.setdefault(sha, set()).add(name)
        for sha, names in blobs.items():
            data = git("cat-file", "blob", sha)
            errors.update((name, category) for name in names for category in findings(name, data))
        print(f"Trees reviewed: {len(trees)}; unique text/blob objects reviewed: {len(blobs)}")
    else:
        for name in git("ls-files", "-z").decode("utf-8").split("\0"):
            if not name:
                continue
            path = ROOT / name
            if path.is_symlink() or not path.is_file():
                errors.add((name, "non-regular tracked file"))
                continue
            errors.update((name, category) for category in findings(name, path.read_bytes()))
    for name, category in sorted(errors):
        print(name, category)
    print(f"Privacy pattern scan: {len(errors)} findings")
    return bool(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history", action="store_true")
    mode.add_argument("--staged", action="store_true")
    args = parser.parse_args()
    return scan(args.history, args.staged)


if __name__ == "__main__":
    sys.exit(main())
