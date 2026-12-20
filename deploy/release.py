"""Install, upgrade or roll back QDC components on a dedicated Debian host."""
import argparse
from contextlib import ExitStack
import fcntl
import grp
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent.parent
ACTIVE = Path("/opt/qdc")
RELEASES = Path("/opt/qdc-releases")
CONFIG = Path("/etc/qdc")
STATE = Path("/var/lib/qdc")
OUTBOX = Path("/var/lib/qdc-notify")
SYSTEMD = Path("/etc/systemd/system")
UNITS = ("qdc-voice.service", "qdc-contacts.service", "qdc-relay.service",
         "qdc-notify.service", "qdc-notify.timer")
SAMPLE_UNITS = ("qdc-sip-splitdns.service", "qdc-sipis.service", "qdc-history.service", "qdc-recover.service", "qdc-recover.timer")
SAMPLE_CONFIGS = ("sipis.json", "history.json", "recovery.json")
MODULES = (
    "asterisk_preflight.py", "audio_relay.py", "contact_gate.py", "dtmf_inband.py",
    "notify_queue.py", "phone_cloud_fallback.py", "phone_delivery_policy.py",
    "qdc_backup.py", "qdc_call_history.py", "qdc_health.py", "qdc_hermes.py",
    "qdc_history_web.py", "qdc_notify.py", "qdc_private.py", "qdc_recover.py",
    "qdc_outbound.py", "qdc_tradingview.py", "requirements.txt", "sip_setup.py", "sms_agi.py",
    "sipis_config.py", "sipis_relay.py", "sms_codec.py", "temporary_phone_rules.py", "voice_bridge.py",
    "voice_config.py",
    "human_transfer_intent.py", "phone_handoff_offer.py", "phone_dialogue_guard.py",
    "qdc_splitdns.py", "voice_policy.py", "qdc_watch.py", "qdc_recordings.py",
)
LOCAL_ENV = ("voice.env", "contacts.env", "relay.env")
VALID_RELEASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}")


def run(arguments):
    subprocess.run(arguments, check=True)


def current():
    if not os.path.lexists(ACTIVE):
        return None
    if not ACTIVE.is_symlink():
        raise ValueError("legacy installation found at /opt/qdc")
    dest = ACTIVE.readlink()
    if dest.parent != RELEASES or not VALID_RELEASE.fullmatch(dest.name) or not ready(dest):
        raise ValueError("active release is invalid")
    return dest


def ready(path):
    return path.is_dir() and not path.is_symlink() and (path / ".qdc-ready").is_file()


def activate(release):
    temp = ACTIVE.with_name(".qdc-active-" + secrets.token_hex(8))
    temp.symlink_to(release)
    try:
        temp.replace(ACTIVE)
    finally:
        temp.unlink(missing_ok=True)


def ensure_stopped():
    units = (*UNITS, *(name for name in SAMPLE_UNITS if (SYSTEMD / name).exists()))
    response = subprocess.check_output(["systemctl", "show", "--property=ActiveState", "--value",
                                        *units], text=True)
    states = response.split()
    if len(states) != len(units) or set(states) - {"inactive", "failed"}:
        raise ValueError("stop the QDC services and timer before switching releases")


def copy_file(source, target, mode=0o644):
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"invalid release file {source.name}")
    shutil.copyfile(source, target)
    target.chmod(mode)


def stage_release(target):
    target.mkdir(mode=0o755)
    try:
        for name in MODULES:
            copy_file(SOURCE / name, target / name, 0o755 if name == "sms_agi.py" else 0o644)
        (target / "deploy").mkdir()
        for suffix in ("", "-handset", "-modem", "-operator", "-sipis", "-sms", "-owner"):
            sample = SOURCE / "deploy" / f"extensions.qdc{suffix}.example.conf"
            copy_file(sample, target / "deploy" / sample.name)
        for name in UNITS:
            copy_file(SOURCE / "deploy" / name, target / "deploy" / name)
        for name in (*SAMPLE_UNITS, *SAMPLE_CONFIGS):
            example = name + ".example"
            copy_file(SOURCE / "deploy" / example, target / "deploy" / example)
        run([sys.executable, "-m", "venv", str(target / ".venv")])
        python = str(target / ".venv" / "bin" / "python")
        run([python, "-m", "pip", "install", "--requirement", str(target / "requirements.txt")])
        run([python, "-m", "compileall", "-q", *[str(target / name) for name in MODULES
                                                if name.endswith(".py")]])
        (target / ".qdc-ready").touch(exist_ok=False)
    except BaseException:
        shutil.rmtree(target)
        raise


def initialize(cleanup):
    paths = [CONFIG, STATE, OUTBOX, *(SYSTEMD / name for name in UNITS)]
    if any(os.path.lexists(path) for path in paths):
        raise ValueError("existing QDC configuration, unit or state directory found")
    try:
        account = pwd.getpwnam("qdc")
    except KeyError:
        run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", "qdc"])
        account = pwd.getpwnam("qdc")
    group = grp.getgrnam("qdc")
    for directory, mode, user in ((CONFIG, 0o750, 0), (STATE, 0o700, account.pw_uid),
                                  (OUTBOX, 0o700, account.pw_uid)):
        directory.mkdir(mode=mode)
        cleanup.callback(shutil.rmtree, directory)
        os.chown(directory, user, group.gr_gid)
    for name in LOCAL_ENV:
        dest = CONFIG / name
        copy_file(SOURCE / "deploy" / (name + ".example"), dest, 0o640)
        os.chown(dest, 0, group.gr_gid)
    key = CONFIG / "realtime.key"
    key.touch(mode=0o600, exist_ok=False)
    os.chown(key, account.pw_uid, group.gr_gid)
    for name in UNITS:
        unit = SYSTEMD / name
        unit.symlink_to(ACTIVE / "deploy" / name)
        cleanup.callback(unit.unlink)


def apply_release(command, release, reload_manager):
    previous = current()
    target = RELEASES / release
    if (command == "install") != (previous is None):
        raise ValueError("choose install for a fresh host and upgrade/rollback for a managed host")
    if reload_manager and previous is not None:
        ensure_stopped()
    with ExitStack() as cleanup:
        if command == "install":
            initialize(cleanup)
        if command == "rollback":
            if not ready(target):
                raise ValueError("rollback target is incomplete or missing")
        else:
            stage_release(target)
            cleanup.callback(shutil.rmtree, target)
        if target != previous:
            activate(target)
            if previous is None:
                cleanup.callback(ACTIVE.unlink)
            else:
                cleanup.callback(activate, previous)
        if reload_manager:
            run(["systemctl", "daemon-reload"])
        cleanup.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "upgrade", "rollback"))
    parser.add_argument("release", nargs="?", default="initial")
    parser.add_argument("--no-daemon-reload", action="store_true",
                        help="only for a rootfs without a running systemd")
    args = parser.parse_args()
    if os.geteuid() != 0 or not VALID_RELEASE.fullmatch(args.release) or sys.version_info < (3, 10):
        parser.error("requires root, Python 3.10 or higher and a valid release name")
    try:
        if args.no_daemon_reload and Path("/proc/1/comm").read_text().strip() == "systemd":
            raise ValueError("--no-daemon-reload is for an offline rootfs only")
        os.umask(0o022)
        RELEASES.mkdir(mode=0o755, exist_ok=True)
        if RELEASES.is_symlink() or RELEASES.stat().st_uid != 0 or RELEASES.stat().st_mode & 0o022:
            raise ValueError("invalid release directory permissions")
        fd = os.open(RELEASES / ".deploy.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            apply_release(args.command, args.release, not args.no_daemon_reload)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"QDC release operation failed ({type(exc).__name__}): "
              f"{exc if isinstance(exc, ValueError) else 'inspect local deployment state'}",
              file=sys.stderr)
        return 1
    print(f"QDC {args.command}: {args.release}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
