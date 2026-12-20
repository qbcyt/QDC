"""Loopback FastAGI; exact contact match; fail to human on invalid data."""
from contextlib import closing
import os
import pathlib
import re
import socketserver
import sqlite3
import stat

import notify_queue
import qdc_notify
from qdc_private import private_directory
from qdc_call_history import LABELS, UID, valid_uuid

NUMBER=re.compile(r"^\+?[0-9]{7,15}$")
def normalize(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    value=re.sub(r"[ ()-]","",value)
    return value if NUMBER.fullmatch(value) else None

def decision(caller, path):
    try:
        path=pathlib.Path(path)
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode)&0o077:
            return 1
        with path.open("r",encoding="utf-8") as f:
            text=f.read(1048577)
        if len(text)>1048576:
            return 1
        numbers=set()
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            n=normalize(line.strip())
            if n is None:
                return 1
            numbers.add(n)
        n=normalize(caller)
        return int(n in numbers) if n else 1
    except (OSError,ValueError,UnicodeError,TypeError):
        return 1

NOTIFY_EVENTS = {"notify/sms_received": "sms_received", "notify/missed_call": "missed_call"}


for outcome in ("ai_answer", "human_answer", "ai_transfer", "ai_transfer_failed", "owner_takeover"):
    NOTIFY_EVENTS["notify/" + outcome] = outcome


def notify_event(event):
    if os.getenv("QDC_ENABLE_AGI_NOTIFICATIONS") != "1":
        return False
    try:
        config = qdc_notify.read_config("/etc/qdc/notify.json")
        with notify_queue.database("/var/lib/qdc-notify") as database:
            notify_queue.enqueue(database, config, event)
        return True
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return False


def save_route(uid, ai_id, status):
    root = os.getenv("QDC_ROUTE_DIR")
    if not root or not UID.fullmatch(uid) or not valid_uuid(ai_id) or status not in LABELS:
        return False
    try:
        path = private_directory(root) / "routes.sqlite3"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                return False
        finally:
            os.close(fd)
        with closing(sqlite3.connect(path, timeout=0.3)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS routes(uid TEXT PRIMARY KEY, ai_uuid TEXT, status TEXT)")
            row = db.execute("""INSERT INTO routes VALUES (?,?,?)
                ON CONFLICT(uid) DO UPDATE SET status=excluded.status
                WHERE routes.ai_uuid=excluded.ai_uuid""", (uid, ai_id, status))
            return row.rowcount == 1
    except (OSError, ValueError, sqlite3.Error):
        return False


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        variable = "QDC_CONTACT_HUMAN"
        flag = 1
        headers = {}
        try:
            for _ in range(100):
                line=self.rfile.readline(4097)
                if line in (b"\n",b"\r\n"):
                    script = headers.get("agi_network_script", "").lstrip("/")
                    if script == "route":
                        variable = "QDC_ROUTE_SAVED"
                        flag = int(save_route(headers.get("agi_uniqueid", ""), headers.get("agi_arg_1", ""),
                                              headers.get("agi_arg_2", "")))
                    elif script in NOTIFY_EVENTS:
                        variable = "QDC_EVENT_ENQUEUED"
                        flag = int(notify_event(NOTIFY_EVENTS[script]))
                    else:
                        flag = decision(headers.get("agi_callerid"), os.getenv("QDC_CONTACTS_FILE", ""))
                    break
                if not line or len(line)>4096:
                    raise ValueError()
                key,sep,value=line.partition(b":")
                if not sep or len(key)>60:
                    raise ValueError()
                name=key.decode("ascii")
                if name in headers:
                    raise ValueError()
                headers[name]=value.strip().decode("utf-8")
        except (OSError,ValueError,UnicodeError):
            flag=1
        try:
            self.wfile.write(f"SET VARIABLE {variable} {flag}\n".encode("ascii"))
            self.wfile.flush()
            self.rfile.readline(4097)
        except OSError:
            pass

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True
    request_queue_size=24

if __name__=="__main__":
    with Server(("localhost",int(os.getenv("QDC_CONTACT_PORT","19040"))),Handler) as server:
        server.serve_forever()
