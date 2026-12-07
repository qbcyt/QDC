"""Single-shot, operator-only cellular voice and SMS via loopback Asterisk AMI."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import uuid

IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
NUMBER = re.compile(r"\+?[1-9][0-9]{6,14}")
SECRET = re.compile(r"[A-Za-z0-9_-]{24,128}")
FIELDS = {"username", "secret", "port", "modem", "handset", "voice_allowlist", "sms_allowlist"}


def read_config(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe operator configuration permissions")
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("oversized operator configuration")
    config = json.loads(raw)
    if not isinstance(config, dict) or config.keys() != FIELDS:
        raise ValueError("invalid operator configuration fields")
    for name in ("username", "modem", "handset"):
        if not isinstance(config[name], str) or not IDENTIFIER.fullmatch(config[name]):
            raise ValueError("invalid operator identifier")
    if not isinstance(config["secret"], str) or not SECRET.fullmatch(config["secret"]):
        raise ValueError("invalid AMI credential format")
    if type(config["port"]) is not int or not 1024 <= config["port"] <= 65535:
        raise ValueError("invalid AMI port")
    for name in ("voice_allowlist", "sms_allowlist"):
        destinations = config[name]
        if not isinstance(destinations, list) or len(destinations) > 100:
            raise ValueError("invalid destination allowlist")
        if any(not isinstance(item, str) or not NUMBER.fullmatch(item) for item in destinations):
            raise ValueError("invalid allowlisted destination")
    return config


def action(config, operation, number, message=None):
    if operation not in {"voice", "sms"}:
        raise ValueError("unknown operator operation")
    if not NUMBER.fullmatch(number) or number not in config[operation + "_allowlist"]:
        raise ValueError("destination outside explicit allowlist")
    if operation == "voice":
        return {
            "Action": "Originate", "Channel": "PJSIP/" + config["handset"],
            "Context": "qdc-operator-outbound", "Exten": "s", "Priority": "1",
            "Timeout": "20000", "Async": "true",
            "Variable": "QDC_OUTBOUND_MODEM=" + config["modem"] + ",QDC_OUTBOUND_DEST=" + number,
        }

    # The driver decodes backslash escapes. Encode literal backslashes first.
    if (not isinstance(message, str) or not 1 <= len(message) <= 400
            or not message.strip() or message != message.strip(" \t")
            or any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in message)):
        raise ValueError("SMS requires bounded UTF-8 text without control characters")
    return {
        "Action": "QuectelSendSMS", "Device": config["modem"], "Number": number,
        "Message": message.replace("\\", "\\\\").replace("\n", "\\n"),
        "Validity": "60", "Report": "no", "Payload": uuid.uuid4().hex,
    }


class Rejected(Exception):
    """Asterisk returned an explicit rejection."""


def exchange(connection, reader, headers):
    action_id = uuid.uuid4().hex
    frame = {**headers, "ActionID": action_id}
    if any("\r" in value or "\n" in value for value in frame.values()):
        raise ValueError("invalid AMI header")
    connection.sendall(("".join(f"{key}: {value}\r\n" for key, value in frame.items())
                        + "\r\n").encode("utf-8"))
    received = {}
    for _ in range(128):
        line = reader.readline(4097)
        if not line or len(line) > 4096 or not line.endswith(b"\r\n"):
            raise OSError("invalid AMI response")
        if line == b"\r\n":
            if received.get(b"actionid") == action_id.encode("ascii"):
                if received.get(b"response") == b"Success":
                    return
                if received.get(b"response") == b"Error":
                    raise Rejected()
                raise OSError("invalid AMI response")
            received.clear()
            continue
        key, _, value = line[:-2].partition(b": ")
        received[key.lower()] = value
    raise OSError("AMI response limit")


def submit(config, request):
    with closing(socket.create_connection(("localhost", config["port"]), timeout=4)) as connection:
        with connection.makefile("rb") as reader:
            banner = reader.readline(257)
            if not banner.startswith(b"Asterisk Call Manager/") or not banner.endswith(b"\r\n"):
                raise OSError("invalid AMI greeting")
            exchange(connection, reader, {"Action": "Login", "Username": config["username"],
                                          "Secret": config["secret"], "Events": "off"})
            exchange(connection, reader, request)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--send", action="store_true", help="submit once to Asterisk")
    parser.add_argument("operation", choices=("voice", "sms"))
    args = parser.parse_args()
    # Both destination and message stay off argv and out of application logs.
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError("oversized operator request")
        number, _, body = raw.decode("utf-8").partition("\n")
        if args.operation == "voice" and body:
            raise ValueError("unexpected voice request body")
        config = read_config(args.config)
        request = action(config, args.operation, number, body)
    except (OSError, ValueError):
        print("outbound_request_invalid", file=sys.stderr)
        return 2
    if not args.send:
        print("outbound_validated")
        return 0
    try:
        submit(config, request)
    except Rejected:
        print("outbound_asterisk_rejected", file=sys.stderr)
        return 1
    except OSError:
        print("outbound_unconfirmed_check_before_retry", file=sys.stderr)
        return 1
    print("outbound_submitted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
