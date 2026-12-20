"""Opt-in maintenance for a dedicated directory of finalized QDC recordings."""
import argparse
import json
import os
import shutil
import stat
import time

from qdc_call_history import UID
from qdc_private import private_directory


def plan(root, now, free, days, cap, reserve):
    items = []
    for p in root.iterdir():
        if p.suffix != ".wav" or not UID.fullmatch(p.stem):
            continue
        info = p.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.geteuid()):
            continue
        items.append((info.st_mtime, p, info))
    total = sum(i.st_size for _, _, i in items)
    selected = []
    for stamp, p, info in sorted(items):
        if now - stamp < 3600:
            continue
        if now - stamp >= days * 86400 or total > cap or free < reserve:
            selected.append((p, info))
            total -= info.st_size
            free += info.st_blocks * 512
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--max-mib", type=int, required=True)
    parser.add_argument("--reserve-mib", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--ready", action="store_true")
    a = parser.parse_args()
    if min(a.days, a.max_mib, a.reserve_mib) < 1 or (a.ready and a.apply):
        parser.error("positive limits required and ready is read-only")
    root = private_directory(a.directory)
    free = shutil.disk_usage(root).free
    reserve = a.reserve_mib * 1024**2
    if a.ready:
        return int(free < reserve or not os.access(root, os.W_OK))
    selected = plan(root, time.time(), free, a.days, a.max_mib * 1024**2, reserve)
    removed = 0
    if a.apply:
        for p, info in selected:
            current = p.lstat()
            if (os.path.samestat(info, current) and current.st_nlink == 1
                    and current.st_mtime_ns == info.st_mtime_ns and current.st_size == info.st_size):
                p.unlink()
                removed += 1
    print(json.dumps(dict(selected=len(selected), removed=removed)))
    return int(a.apply and removed != len(selected))


if __name__ == "__main__":
    raise SystemExit(main())
