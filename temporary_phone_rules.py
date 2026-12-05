#!/usr/bin/env python3
"""Owner-authenticated, expiring call rules. Caller speech can only read active rules."""

import argparse
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

DB = Path(__file__).resolve().parents[1] / "data" / "temporary_phone_rules.sqlite3"
TOPIC = re.compile(r"(?P<name>[A-Za-z0-9\u4e00-\u9fff]{2,16}?)(?:的)?(?:官方)?客服")
PUNCTUATION = r"[\s，,。！？!?、：:]*"
CREATE = re.compile(
    r"(?:临时规则[：:]?)?\s*(?:今天|今日)(?:(?P<day>\d{1,2})[号日])?[\s，,]*(?:如果|若)?"
    r"(?:是)?(?P<topic>[A-Za-z0-9\u4e00-\u9fff]{2,20}?客服|闲鱼)\s*(?:给我)?(?:打电话(?:来)?|来电)[\s，,]*"
    r"(?:就)?(?:请)?(?:直接)?(?:转接给我|转给我|转人工)[。！!\s]*"
)
CANCEL = re.compile(r"(?:撤销|取消)(?:电话)?临时规则[\s：:]+([1-9]\d{0,15})[。！!\s]*")
LIST = re.compile(r"(?:查看|列出)(?:电话)?临时规则[。！!\s]*")
INTRO = re.compile(
    rf"(?:(?:喂|你好|您好){PUNCTUATION}){{0,2}}"
    r"(?:我是|这里是|这边是)(?P<topic>[A-Za-z0-9\u4e00-\u9fff]{2,20}?客服)(?:中心|团队)?"
    r"(?=$|[，,。！!、：:\s])"
    r"(?![\s，,]*(?:吗|么|不是|不对|才怪))"
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS transfer_rules (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    topic TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    cancelled INTEGER NOT NULL DEFAULT 0 CHECK(cancelled IN (0, 1))
)
"""


def canonical_topic(topic):
    if not isinstance(topic, str):
        return None
    if topic == "闲鱼":
        return "闲鱼客服"
    match = TOPIC.fullmatch(topic)
    if not match:
        return None
    name = match["name"].casefold()
    return ("闲鱼" if name == "咸鱼" else name) + "客服"


def parse_instruction(text, *, local_date: date):
    if not isinstance(text, str) or len(text) > 200:
        return None
    text = text.strip()
    if LIST.fullmatch(text):
        return {"action": "list"}
    if match := CANCEL.fullmatch(text):
        return {"action": "cancel", "id": int(match[1])}
    match = CREATE.fullmatch(text)
    if not match:
        return None
    if match["day"] and int(match["day"]) != local_date.day:
        raise ValueError("今天与指定日期不一致")
    topic = canonical_topic(match["topic"])
    return {"action": "create", "topic": topic} if topic else None


def _connect(path):
    db = sqlite3.connect(path, timeout=2)
    try:
        db.execute(SCHEMA)
    except BaseException:
        db.close()
        raise
    return db


def _receipt(row, now):
    rule_id, topic, expiry, cancelled = row
    state = "cancelled" if cancelled else "active" if expiry > now else "expired"
    return {"id": rule_id, "topic": topic, "state": state, "expires_at": expiry}


def apply(request, *, path=DB, now=None):
    """Apply a structured request from the trusted owner ingress."""
    now = now or datetime.now(timezone.utc)
    now_seconds = int(now.timestamp())
    action = request.get("action")
    if action not in ("create", "cancel", "list"):
        raise ValueError("unsupported action")
    if action == "create":
        topic = request["topic"]
        request_id = request["request_id"]
        expiry = request["expires_at"]
        if not topic or canonical_topic(topic) != topic or not re.fullmatch(r"tg:\d{1,20}:\d{1,20}", request_id):
            raise ValueError("invalid rule")
        if type(expiry) is not int or not now_seconds < expiry <= now_seconds + 86400:
            raise ValueError("invalid expiry")
    if action == "cancel" and (type(request["id"]) is not int or request["id"] < 1):
        raise ValueError("invalid rule id")

    with closing(_connect(path)) as db, db:
        if action == "list":
            rows = db.execute(
                "SELECT id, topic, expires_at, cancelled FROM transfer_rules "
                "WHERE cancelled = 0 AND expires_at > ? ORDER BY id DESC LIMIT 20",
                (now_seconds,),
            )
            return {"rules": [_receipt(row, now_seconds) for row in rows]}
        if action == "cancel":
            return {"cancelled": bool(db.execute(
                "UPDATE transfer_rules SET cancelled = 1 WHERE id = ? AND cancelled = 0 AND expires_at > ?",
                (request["id"], now_seconds),
            ).rowcount)}
        db.execute(
            "INSERT INTO transfer_rules(request_id, topic, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT(request_id) DO NOTHING",
            (request_id, topic, expiry),
        )
        row = db.execute(
            "SELECT id, topic, expires_at, cancelled FROM transfer_rules WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if row[1:3] != (topic, expiry):
            raise ValueError("request ID conflict")
        return _receipt(row, now_seconds)


def owner_request(msg, zone, *, now=None):
    tz = ZoneInfo(zone)
    current = (now or datetime.now(timezone.utc)).astimezone(tz)
    # A Telegram message posted before midnight keeps its original meaning.
    sent = msg.date.astimezone(tz)
    request = parse_instruction(msg.text, local_date=sent.date())
    if request and request["action"] == "create":
        end = datetime.combine(sent.date() + timedelta(days=1), time.min, tzinfo=tz)
        if current >= end:
            raise ValueError("今天的规则已过期")
        request.update(request_id=f"tg:{msg.chat.id}:{msg.message_id}", expires_at=int(end.timestamp()))
    return request


def match_transfer(transcript, *, path=DB, now=None):
    if not isinstance(transcript, str) or not 1 <= len(transcript) <= 180:
        return None
    transcript = transcript.strip()
    introduction = INTRO.match(transcript)
    if not introduction:
        return None
    topic = canonical_topic(introduction["topic"])
    if topic is None or not path.is_file():
        return None
    seconds = int((now or datetime.now(timezone.utc)).timestamp())
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
        row = db.execute(
            "SELECT id FROM transfer_rules WHERE topic = ? AND cancelled = 0 AND expires_at > ? "
            "ORDER BY id DESC LIMIT 1",
            (topic, seconds),
        ).fetchone()
    return row[0] if row else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DB)
    args = parser.parse_args()
    request = json.loads(sys.stdin.buffer.read(1025))
    if not isinstance(request, dict):
        raise ValueError("invalid request")
    print(json.dumps(apply(request, path=args.db), ensure_ascii=False))


if __name__ == "__main__":
    main()
