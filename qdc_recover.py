"""Bounded QDC hardware self-recovery with a durable operator-review boundary."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from qdc_private import atomic_json, private_directory, read_private

LIMITS = {"modem_reconnect": (3600, 3), "audio_rebind": (3600, 3),
          "modem_reboot": (86400, 2)}
REBOOT_COOLDOWN = 21600
MIN_COOLDOWN = 600
GHOST_DELAY = 120
REVIEW = "review_required"
STATE_FILE = "recovery.json"


class Deferred(Exception):
    """No new action can be taken on the available evidence."""


@dataclass(frozen=True)
class RebootConfig:
    serial: str
    kernel: str
    snapshot_helper: Path


@dataclass(frozen=True)
class Config:
    modem: str
    call_lock: Path
    reservation: Path
    usb: tuple | None
    reboot: RebootConfig | None = None


@dataclass(frozen=True)
class Observation:
    idle: bool
    disconnected: bool = False
    ghost: bool = False
    misbound: bool = False
    reboot_available: bool = False


def read_config(path):
    value = json.loads(read_private(path))
    if (not isinstance(value, dict) or not {"modem", "call_lock", "reservation"} <= value.keys()
            or value.keys() - {"modem", "call_lock", "reservation", "usb", "adb_reboot"}):
        raise ValueError("invalid recovery configuration")
    modem = value["modem"]
    if not isinstance(modem, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", modem):
        raise ValueError("invalid modem name")
    paths = [Path(value[k]) for k in ("call_lock", "reservation")]
    if any(not x.is_absolute() or ".." in x.parts for x in paths) or paths[0] == paths[1]:
        raise ValueError("invalid admission paths")
    usb = value.get("usb")
    if usb is not None:
        if (not isinstance(usb, list) or len(usb) != 2
                or any(not isinstance(x, str) or not re.fullmatch(r"[a-f0-9]{4}", x) for x in usb)):
            raise ValueError("invalid USB vendor/product selectors")
        usb = tuple(usb)
    reboot = value.get("adb_reboot")
    if reboot is not None:
        if (usb is None or not isinstance(reboot, dict)
                or reboot.keys() != {"serial", "kernel", "snapshot_helper"}
                or any(not isinstance(reboot[key], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", reboot[key])
                       for key in ("serial", "kernel"))):
            raise ValueError("invalid ADB identity")
        helper = Path(reboot["snapshot_helper"])
        if not helper.is_absolute():
            raise ValueError("snapshot helper must be an absolute path")
        reboot = RebootConfig(reboot["serial"], reboot["kernel"], helper)
    return Config(modem, *paths, usb, reboot)


def counts(text):
    values = []
    for field in ("channels", "calls"):
        found = re.findall(rf"^\s*([0-9]{{1,9}}) active {field}\s*$", text, re.M)
        if len(found) != 1:
            return None
        values.append(int(found[0]))
    return tuple(values)


def load_state(root, now):
    try:
        state = json.loads(read_private(root / STATE_FILE))
    except FileNotFoundError:
        return {"version": 1, "attempts": [], "pending": None, "review": False,
                "disconnected": 0, "ghost_since": None, "checked_at": 0}
    keys = {"version", "attempts", "pending", "review", "disconnected", "ghost_since", "checked_at"}
    if (not isinstance(state, dict) or state.keys() != keys or type(state["version"]) is not int
            or state["version"] != 1 or type(state["review"]) is not bool
            or type(state["disconnected"]) is not int or not 0 <= state["disconnected"] <= 2
            or not isinstance(state["attempts"], list) or len(state["attempts"]) > 152):
        raise ValueError("invalid recovery ledger")

    def timestamp(value):
        return type(value) is int and 0 <= value <= now

    if not timestamp(state["checked_at"]) or (state["ghost_since"] is not None
                                             and not timestamp(state["ghost_since"])):
        raise ValueError("invalid recovery clock")
    last = 0
    for item in state["attempts"]:
        if (not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                or item[0] not in LIMITS or not timestamp(item[1]) or item[1] < last):
            raise ValueError("invalid recovery attempt")
        last = item[1]
    if state["pending"] is not None and (not state["attempts"] or state["pending"] != state["attempts"][-1]):
        raise ValueError("invalid recovery intent")
    return state


def plan(observed, state, now):
    if state["pending"] is not None or state["review"]:
        return REVIEW, None
    if not observed.idle:
        return "active_reserved_or_unknown", None
    if state["attempts"] and now - state["attempts"][-1][1] < MIN_COOLDOWN:
        return "cooldown", None
    action = None
    if observed.misbound:
        action = "audio_rebind"
    elif ((observed.disconnected and state["disconnected"] >= 1)
          or (observed.ghost and state["ghost_since"] is not None
              and now - state["ghost_since"] >= GHOST_DELAY)):
        action = "modem_reconnect"
    if action is None:
        return "healthy_or_waiting", None
    recent_reconnect = any(name == "modem_reconnect" and now - instant < 900
                           for name, instant in state["attempts"])
    if (action == "modem_reconnect" and observed.reboot_available and observed.disconnected
            and state["disconnected"] >= 2 and recent_reconnect):
        action = "modem_reboot"
    if action == "modem_reboot" and any(name == action and now - instant < REBOOT_COOLDOWN
                                       for name, instant in state["attempts"]):
        return "rate_limited", None
    window, cap = LIMITS[action]
    if sum(name == action and now - instant < window for name, instant in state["attempts"]) >= cap:
        return "rate_limited", None
    return "action_required", action


@contextmanager
def admission(path):
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r+b") as lock:
        info = os.fstat(lock.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) not in (0o600, 0o660)):
            raise ValueError("unsafe shared admission lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Backend:
    def __init__(self, config):
        self.config = config
        self.usb_root = Path("/sys/bus/usb")

    def command(self, command):
        result = subprocess.run(["/usr/sbin/asterisk", "-rx", command],
                                capture_output=True, text=True, timeout=5, check=True)
        return result.stdout

    def idle(self):
        marker = self.config.reservation
        # Require a readable marker directory; an unavailable path isn't an empty reservation.
        if not marker.parent.is_dir() or not os.access(marker.parent, os.R_OK | os.X_OK):
            return False
        try:
            marker.lstat()
        except FileNotFoundError:
            return counts(self.command("core show channels count")) == (0, 0)
        return False

    def modem_status(self):
        rows = [line.split() for line in self.command("quectel show devices").splitlines()
                if line.split(maxsplit=1)[:1] == [self.config.modem]]
        if len(rows) != 1:
            raise Deferred("modem state unavailable")
        return rows[0]

    def usb_device(self):
        if self.config.usb is None:
            raise Deferred("USB adapter was not configured")
        devices = self.usb_root / "devices"
        matches = []
        for path in devices.iterdir():
            try:
                identity = tuple((path / attr).read_text().strip() for attr in ("idVendor", "idProduct"))
            except FileNotFoundError:
                continue
            if identity == self.config.usb:
                matches.append(path)
        if len(matches) != 1:
            raise Deferred("configured USB device must be unique")
        return matches[0]

    def audio_interfaces(self):
        if self.config.usb is None:
            return ()
        device = self.usb_device()
        interfaces = []
        for path in device.parent.glob(device.name + ":*"):
            if (path / "bInterfaceClass").read_text().strip() == "01":
                driver = (path / "driver").resolve(strict=True).name if (path / "driver").is_symlink() else None
                interfaces.append((path.name, driver))
        return tuple(interfaces)

    def observe(self):
        idle = self.idle()
        if not idle:
            return Observation(False)
        status = self.modem_status()
        if "Stopped" in status:
            return Observation(False)
        disconnected = "not connec" in " ".join(status).casefold()
        ghost = False
        if not disconnected and "Stopped" not in status:
            text = self.command(f"quectel show device state {self.config.modem}")
            values = [re.findall(rf"^\s*{key}\s*:\s*([0-9]{{1,9}})\s*$", text, re.M)
                      for key in ("Calls/Channels", "Incoming")]
            ghost = all(len(value) == 1 and int(value[0]) > 0 for value in values)
        audio = self.audio_interfaces()
        misbound = any(driver in ("option", None) for _, driver in audio)
        return Observation(idle, disconnected, ghost, misbound, self.config.reboot is not None)

    def wait_for(self, expected, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if expected in self.modem_status():
                return
            time.sleep(1)
        raise Deferred("modem did not reach the expected state")

    def repair_audio(self):
        drivers = self.usb_root / "drivers"
        interfaces = self.audio_interfaces()
        if not interfaces or any(driver not in (None, "option", "snd-usb-audio") for _, driver in interfaces):
            raise Deferred("unexpected USB audio ownership")
        for name, driver in interfaces:
            if driver == "snd-usb-audio":
                continue
            if not self.idle() or (name, driver) not in self.audio_interfaces():
                raise Deferred("USB identity or call state changed")
            if driver == "option":
                (drivers / "option" / "unbind").write_text(name)
            if not self.idle() or (name, None) not in self.audio_interfaces():
                raise Deferred("USB interface is no longer safe to bind")
            (drivers / "snd-usb-audio" / "bind").write_text(name)
        current = dict(self.audio_interfaces())
        if any(current.get(name) != "snd-usb-audio" for name, _ in interfaces):
            raise Deferred("USB audio ownership could not be verified")

    def adb(self, *args):
        reboot = self.config.reboot
        return subprocess.run(["/usr/bin/adb", "-s", reboot.serial, *args],
                              capture_output=True, text=True, timeout=8, check=True).stdout.strip()

    def adb_identity(self, device):
        reboot = self.config.reboot
        if (self.adb("get-devpath") != "usb:" + device
                or self.adb("shell", "uname", "-r") != reboot.kernel):
            raise Deferred("ADB and selected USB device identity differ")
        uptime = self.adb("shell", "cat", "/proc/uptime").split()
        if not uptime or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,4})?", uptime[0]):
            raise Deferred("device uptime unavailable")
        return float(uptime[0])

    def reboot_modem(self):
        reboot = self.config.reboot
        if reboot is None:
            raise Deferred("ADB reboot is disabled")
        helper = reboot.snapshot_helper
        if helper.resolve(strict=True) != helper:
            raise Deferred("snapshot helper must have a canonical path")
        for parent in helper.parents:
            info = parent.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise Deferred("snapshot helper parent directory is writable")
        info = helper.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or not info.st_mode & 0o100):
            raise Deferred("snapshot helper must be a trusted root-owned executable")
        device = self.usb_device().name
        previous_uptime = self.adb_identity(device)
        if previous_uptime < 600 or not self.idle():
            raise Deferred("ADB reboot requires a stable idle device")
        subprocess.run([str(helper)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=45, check=True)
        if not self.idle() or self.usb_device().name != device:
            raise Deferred("device or call state changed after snapshot")
        self.adb_identity(device)
        self.adb("reboot")
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            try:
                if self.usb_device().name == device and 0 < self.adb_identity(device) < previous_uptime:
                    return
            except (OSError, Deferred, subprocess.SubprocessError):
                pass
            time.sleep(1)
        raise Deferred("ADB reboot outcome could not be verified")

    def perform(self, action):
        if not self.idle():
            raise Deferred("call state changed")
        modem = self.config.modem
        if "Stopped" in self.modem_status():
            raise Deferred("modem was already stopped")
        # Every interruption after a stop request leaves an unresolved attempt.
        # Try graceful resume even if the stop command's outcome is ambiguous.
        try:
            if "Stop scheduled" not in self.command(f"quectel stop gracefully {modem}"):
                raise Deferred("graceful stop was not acknowledged")
            self.wait_for("Stopped", 10)
            if not self.idle():
                raise Deferred("call state changed after stop")
            if action == "audio_rebind":
                self.repair_audio()
            elif action == "modem_reboot":
                self.reboot_modem()
        finally:
            if "Start scheduled" not in self.command(f"quectel start {modem}"):
                raise Deferred("modem resume was not acknowledged")
        self.wait_for("Free", 20)


def tick(root, backend, now, *, apply=False, reviewed=False):
    state = load_state(root, now)
    if reviewed:
        if not backend.idle():
            raise Deferred("review requires known idle state")
        state["pending"], state["review"] = None, False
        atomic_json(root / STATE_FILE, state)
        return "review_recorded", None
    observed = backend.observe()
    reason, action = plan(observed, state, now)
    if not apply or reason == REVIEW:
        return reason, action
    state["checked_at"] = now
    state["disconnected"] = min(2, state["disconnected"] + 1) if observed.disconnected else 0
    state["ghost_since"] = (state["ghost_since"] or now) if observed.ghost and observed.idle else None
    state["attempts"] = [entry for entry in state["attempts"] if now - entry[1] < 86400]
    if action is None:
        atomic_json(root / STATE_FILE, state)
        return reason, None
    # Re-observe the exact fault under the common lock before committing the intent.
    fresh = backend.observe()
    if (not fresh.idle or (action == "audio_rebind" and not fresh.misbound)
            or (action == "modem_reconnect" and not (fresh.ghost or fresh.disconnected))
            or (action == "modem_reboot" and not (fresh.reboot_available and fresh.disconnected))):
        return "action_deferred", None
    intent = [action, now]
    state["pending"] = intent
    state["attempts"].append(intent)
    atomic_json(root / STATE_FILE, state)
    try:
        backend.perform(action)
    except (OSError, Deferred, ValueError, subprocess.SubprocessError):
        state["review"] = True
        atomic_json(root / STATE_FILE, state)
        return REVIEW, action
    state["pending"] = None
    state["disconnected"] = 0
    state["ghost_since"] = None
    atomic_json(root / STATE_FILE, state)
    return "modem_free_verified", action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--apply", action="store_true")
    operations.add_argument("--acknowledge-reviewed", action="store_true")
    args = parser.parse_args()
    try:
        root = private_directory(args.state_dir)
        config = read_config(args.config)
        backend = Backend(config)
        now = int(time.time())
        if args.apply or args.acknowledge_reviewed:
            with admission(config.call_lock):
                status, action = tick(root, backend, now, apply=args.apply, reviewed=args.acknowledge_reviewed)
        else:
            status, action = tick(root, backend, now)
    except (OSError, Deferred, ValueError, TypeError, subprocess.SubprocessError):
        print('{"status":"recovery_unavailable_or_deferred"}')
        return 75
    print(json.dumps({"status": status, "action": action}))
    return 76 if status == REVIEW else 0


if __name__ == "__main__":
    raise SystemExit(main())
