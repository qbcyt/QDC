"""Join Asterisk cellular CDRs to local route and conversation records."""
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid

UID = re.compile(r"[0-9]{8,15}\.[0-9]{1,8}")
NUMBER = re.compile(r"\+?[0-9]{3,22}")
MAX_CDR_BYTES = 16 * 1024 * 1024
MAX_RECORDING_BYTES = 120 * 1024 * 1024
LABELS = {"OWNER_TAKEOVER": "机主主动接管", "AI_ANSWER": "AI 接听", "HUMAN_ANSWER": "人工接听",
          "AI_TRANSFER": "AI 转人工", "AI_TRANSFER_FAILED": "AI 转人工未接通"}


def valid_uuid(value):
    try:
        return len(value) == 36 and str(uuid.UUID(value)) == value
    except (TypeError, ValueError):
        return False


@contextmanager
def regular_file(path, **kwargs):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, **kwargs)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("unsupported data input")
        yield stream


def read_only(path):
    if path.is_symlink() or not path.is_file():
        raise OSError("invalid history database")
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2))


def cdr_rows(path, context, zone, max_rows=500):
    import io

    rows = {}
    with regular_file(path) as source:
        size = os.fstat(source.fileno()).st_size
        if size > MAX_CDR_BYTES:
            source.seek(size - MAX_CDR_BYTES)
            source.readline(MAX_CDR_BYTES)
        content = source.read(MAX_CDR_BYTES)
    # Ignore a final row that the Asterisk writer may still be appending.
    content = content[:content.rfind(b"\n") + 1]
    for fields in csv.reader(io.StringIO(content.decode("utf-8", "replace"), newline="")):
        if (len(fields) < 17 or fields[3] != context or not fields[5].startswith("Quectel/")
                or not UID.fullmatch(fields[16])):
            continue
        try:
            start = datetime.strptime(fields[9], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        uid = fields[16]
        ai_id = fields[8].split(",", 1)[0] if fields[7] == "AudioSocket" else ""
        duration = int(fields[12]) if re.fullmatch(r"[0-9]{1,9}", fields[12]) else 0
        talk = int(fields[13]) if re.fullmatch(r"[0-9]{1,9}", fields[13]) else 0
        row = {"uid": uid, "ai_id": ai_id if valid_uuid(ai_id) else None,
               "date": start.astimezone(zone).isoformat(timespec="seconds"),
               "sort": start.timestamp(), "duration": duration, "talk": talk,
               "number": fields[1] if NUMBER.fullmatch(fields[1]) else "",
               "disposition": fields[14][:32]}
        previous = rows.get(uid)
        if previous is None or (row["ai_id"] is not None, talk) >= (previous["ai_id"] is not None, previous["talk"]):
            rows[uid] = row
    return sorted(rows.values(), key=lambda item: (item["sort"], item["uid"]), reverse=True)[:max_rows]


class History:
    def __init__(self, cdr, context, zone, *, routes=None, conversations=None,
                 recordings=None, state=None):
        self.cdr, self.context, self.zone = cdr, context, zone
        self.routes, self.conversations, self.recordings = routes, conversations, recordings
        self.hidden = state / "hidden.sqlite3" if state else None

    def calls(self):
        rows = cdr_rows(self.cdr, self.context, self.zone)
        if rows and self.hidden is not None and self.hidden.exists():
            with read_only(self.hidden) as db:
                ids = ",".join("?" for _ in rows)
                hidden = {item[0] for item in db.execute(
                    f"SELECT uid FROM hidden WHERE uid IN ({ids})", [row["uid"] for row in rows])}
            rows = [row for row in rows if row["uid"] not in hidden]
        for row in rows:
            row["route"] = "AI 接听" if row["ai_id"] else (
                "人工接听" if row["disposition"] == "ANSWERED" else "未接听")
        if rows and self.routes is not None:
            ids = ",".join("?" for _ in rows)
            with read_only(self.routes) as db:
                found = {row[0]: row[1:] for row in db.execute(
                    f"SELECT uid,ai_uuid,status FROM routes WHERE uid IN ({ids})",
                    [row["uid"] for row in rows])}
            for row in rows:
                if row["uid"] in found:
                    ai_id, status = found[row["uid"]]
                    row["route"] = LABELS.get(status, row["route"])
                    if not row["ai_id"] and valid_uuid(ai_id):
                        row["ai_id"] = ai_id
        return rows

    def get(self, key):
        if not (UID.fullmatch(key) or valid_uuid(key)):
            return None
        return next((row for row in self.calls() if key in (row["uid"], row["ai_id"])), None)

    def transcript(self, row):
        if self.conversations is None or not row["ai_id"]:
            return None, []
        with read_only(self.conversations) as db:
            result = db.execute("SELECT notification_status FROM calls WHERE call_id=?",
                                (row["ai_id"],)).fetchone()
            if result is None:
                return None, []
            turns = db.execute("SELECT role, substr(text,1,2000) FROM turns WHERE call_id=?"
                               " ORDER BY turn_no,event_time LIMIT 80", (row["ai_id"],)).fetchall()
            return str(result[0])[:32], turns

    def hide(self, uid):
        if self.hidden is None or not UID.fullmatch(uid) or not self.get(uid):
            raise ValueError("call cannot be hidden")
        # The private directory is created and permission-checked at server startup.
        fd = os.open(self.hidden, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("invalid hidden-record store")
        with closing(sqlite3.connect(self.hidden, timeout=2)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS hidden (uid TEXT PRIMARY KEY)")
            db.execute("INSERT OR IGNORE INTO hidden(uid) VALUES (?)", (uid,))

    @contextmanager
    def recording(self, uid):
        if self.recordings is None or not UID.fullmatch(uid):
            raise FileNotFoundError()
        fd = os.open(self.recordings, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with regular_file(uid + ".wav", dir_fd=fd) as stream:
                size = os.fstat(stream.fileno()).st_size
                head = stream.read(12)
                if (not 44 <= size <= MAX_RECORDING_BYTES
                        or head[:4] != b"RIFF" or head[8:] != b"WAVE"):
                    raise FileNotFoundError()
                stream.seek(0)
                yield stream, size
        finally:
            os.close(fd)
