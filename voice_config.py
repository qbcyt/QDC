"""Runtime-only configuration; never log endpoint or credentials."""
import os
import pathlib
import stat
from urllib.parse import urlsplit

def endpoint():
    value = os.environ.get("QDC_REALTIME_URL", "")
    parsed = urlsplit(value)
    if parsed.scheme != "wss" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("QDC_REALTIME_URL must be a TLS WebSocket endpoint")
    return value

def credential():
    path = pathlib.Path(os.environ["QDC_REALTIME_KEY_FILE"])
    if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise PermissionError("credential file must be a regular file with mode 0600")
    key = path.read_text().strip()
    if not key or len(key) > 512 or any(c.isspace() for c in key):
        raise ValueError("invalid credential")
    return key

def greeting():
    path = os.environ.get("QDC_GREETING_PCM")
    if not path:
        return b""
    with open(path, "rb") as stream:
        value = stream.read(48001)
    if len(value) > 48000 or len(value) % 320:
        raise ValueError("greeting must be 8 kHz mono PCM16LE, 20 ms aligned, at most 3 seconds")
    return value
