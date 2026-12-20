"""One local check per invocation. Only transition events leave the process."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import stat
import subprocess
import time

import notify_queue
import qdc_notify
from qdc_private import private_directory, atomic_json, read_private


def mapping_ok(path, now):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                return False
            data = json.loads(stream.read(4097))
        ip = ipaddress.IPv4Address(str(data["ip"]))
        port, stamp = data["port"], data["verified_at"]
        return (not ip.is_unspecified and not ip.is_multicast and not ip.is_loopback
                and type(port) is int and 1 <= port <= 65535
                and type(stamp) is int and 0 <= now - stamp <= 90)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def service_ok(unit):
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", unit],
                              timeout=3, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def advance(previous, ok):
    alert = previous.get("alert", False)
    count = previous.get("count", 0) + 1 if previous.get("ok") is ok else 1
    event = None
    if not ok and count >= 3 and not alert:
        alert, event = True, "service_unavailable"
    elif ok and count >= 2 and alert:
        alert, event = False, "service_recovered"
    return dict(ok=ok, count=min(count, 3), alert=alert), event


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--unit", action="append", choices=[
        "asterisk.service", "qdc-sipis.service", "qdc-sip-splitdns.service",
        "qdc-relay.service", "qdc-voice.service", "qdc-contacts.service"], default=[])
    parser.add_argument("--notify-config")
    parser.add_argument("--outbox")
    args = parser.parse_args()
    if not (args.unit or args.mapping) or bool(args.notify_config) != bool(args.outbox):
        parser.error("select checks and supply both notification options or neither")
    root = private_directory(args.state_dir)
    path = root / "watch.json"
    with os.fdopen(os.open(root / "watch.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(read_private(path)) if path.exists() else {}
        checks = {unit: service_ok(unit) for unit in args.unit}
        if args.mapping:
            checks["mapping"] = mapping_ok(args.mapping, int(time.time()))
        result = {}
        for key, ok in checks.items():
            state[key], event = advance(state.get(key, {}), ok)
            if event and args.outbox:
                with notify_queue.database(args.outbox) as db:
                    notify_queue.enqueue(db, qdc_notify.read_config(args.notify_config), event)
            result[key] = dict(ok=ok, event=event)
        atomic_json(path, state)
    print(json.dumps(result))
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
