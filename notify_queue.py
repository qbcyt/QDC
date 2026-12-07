"""Opt-in SQLite notification outbox. Only fixed event types, no caller payloads.

One worker at a time. Delivery is at-least-once: a crash after remote acceptance
but before SQLite commit can duplicate an alert. No exactly-once claim.
"""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
import uuid
import qdc_notify

MAX_ROWS=5000
MAX_ATTEMPTS=5
MAX_BATCH=20
RETENTION_SECONDS=7*86400
CHANNELS=("bark","telegram")

def checked_dir(path):
    path=Path(path)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("outbox directory missing or unsafe")
    info=path.stat()
    if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise PermissionError("outbox directory must be owned by worker with mode 0700")
    return path

@contextlib.contextmanager
def database(root):
    root=checked_dir(root)
    p=root/"outbox.sqlite3"
    fd=os.open(p,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600:
            raise PermissionError("unsafe database")
    finally:
        os.close(fd)
    conn=sqlite3.connect(p,timeout=5)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("""CREATE TABLE IF NOT EXISTS deliveries(
            event_id TEXT NOT NULL,
            event TEXT NOT NULL,
            channel TEXT NOT NULL CHECK(channel IN ('bark','telegram')),
            state TEXT NOT NULL CHECK(state IN ('pending','sent','failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL,
            due INTEGER NOT NULL,
            PRIMARY KEY(event_id,channel)
        )""")
        conn.commit()
        yield conn
    finally:
        conn.close()

def destinations(config,event):
    return tuple(name for name,_,_ in qdc_notify.requests_for(config,event))

def enqueue(conn,config,event,event_id=None,now=None):
    if event not in qdc_notify.EVENTS:
        raise ValueError("unknown event")
    if event_id is None:
        event_id=str(uuid.uuid4())
    else:
        # Only random UUIDv4 identifiers; no phone numbers or user-chosen text.
        value=uuid.UUID(event_id)
        if value.version!=4 or str(value)!=event_id:
            raise ValueError("event ID must be canonical UUIDv4")
    channels=destinations(config,event)
    if not channels:
        raise ValueError("no destinations")
    now=int(time.time() if now is None else now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM deliveries WHERE state IN ('sent','failed') AND created<?",(now-RETENTION_SECONDS,))
        prior=conn.execute("SELECT event,channel FROM deliveries WHERE event_id=?",(event_id,)).fetchall()
        if prior:
            if any(row[0]!=event for row in prior):
                raise ValueError("event ID already used")
            conn.commit()
            return event_id,False
        total=conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
        if total+len(channels)>MAX_ROWS:
            raise RuntimeError("outbox full")
        conn.executemany("INSERT INTO deliveries VALUES(?,?,?,'pending',0,?,?)",
                         [(event_id,event,c,now,now) for c in channels])
        conn.commit()
        return event_id,True
    except Exception:
        conn.rollback()
        raise

def process(conn,config,send_fn=qdc_notify.send,now=None):
    now=int(time.time() if now is None else now)
    rows=conn.execute("SELECT event_id,event,channel,attempts FROM deliveries WHERE state='pending' AND due<=? ORDER BY due,event_id,channel LIMIT ?",(now,MAX_BATCH)).fetchall()
    counts={"sent":0,"retry":0,"failed":0}
    for event_id,event,channel,attempts in rows:
        if channel not in config:
            # Removing a destination is a deliberate revocation, not a retry.
            state="failed"
            ok=False
        else:
            try:
                ok=send_fn({channel:config[channel]},event).get(channel) is True
            except (OSError,ValueError,TypeError,RuntimeError):
                ok=False
            state="sent" if ok else ("failed" if attempts+1>=MAX_ATTEMPTS else "pending")
        delay=min(3600,30*2**attempts)
        with conn:
            conn.execute("UPDATE deliveries SET state=?,attempts=?,due=? WHERE event_id=? AND channel=? AND state='pending'",
                         (state,attempts+1,now+delay,event_id,channel))
        counts["retry" if state=="pending" else state]+=1
    return counts

@contextlib.contextmanager
def worker_lock(root):
    root=checked_dir(root)
    fd=os.open(root/"worker.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600:
            raise PermissionError("unsafe worker lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)

def status(conn):
    counts={"pending":0,"sent":0,"failed":0}
    counts.update(dict(conn.execute("SELECT state,COUNT(*) FROM deliveries GROUP BY state")))
    return counts

def main():
    parser=argparse.ArgumentParser(description="Metadata-only notification outbox")
    parser.add_argument("--state-dir",default="/var/lib/qdc-notify")
    parser.add_argument("--config",default="/etc/qdc/notify.json")
    subs=parser.add_subparsers(dest="command",required=True)
    enq=subs.add_parser("enqueue")
    enq.add_argument("event",choices=sorted(qdc_notify.EVENTS))
    enq.add_argument("--event-id")
    subs.add_parser("run-once")
    subs.add_parser("status")
    args=parser.parse_args()
    try:
        if args.command=="status":
            with database(args.state_dir) as c: print(json.dumps(status(c),sort_keys=True))
        elif args.command=="enqueue":
            cfg=qdc_notify.read_config(args.config)
            with database(args.state_dir) as c:
                _,created=enqueue(c,cfg,args.event,args.event_id)
                print(json.dumps({"enqueued":created}))
        else:
            with worker_lock(args.state_dir):
                cfg=qdc_notify.read_config(args.config)
                # Validate all destination schemas before network activity.
                destinations(cfg,"service_recovered")
                with database(args.state_dir) as c:
                    print(json.dumps(process(c,cfg),sort_keys=True))
        return 0
    except (OSError,ValueError,RuntimeError,sqlite3.Error):
        print("outbox_operation_failed",file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
