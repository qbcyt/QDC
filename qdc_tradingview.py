"""Optional loopback TradingView webhook for one allowlisted cellular alert target."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import sqlite3
import time

from notify_queue import checked_dir
import qdc_outbound

COOLDOWN = 300
MAX_BODY = 1024


def claim(connection, when, now):
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        connection.execute("CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY CHECK(id=1),"
                           " source_time INTEGER NOT NULL, claimed INTEGER NOT NULL)")
        previous = connection.execute("SELECT source_time, claimed FROM alerts WHERE id=1").fetchone()
        if previous and (when <= previous[0] or now < previous[1] + COOLDOWN):
            return False
        connection.execute("INSERT INTO alerts VALUES (1, ?, ?) ON CONFLICT(id) "
                           "DO UPDATE SET source_time=excluded.source_time, claimed=excluded.claimed",
                           (when, now))
        return True


def authenticate(raw, token, now):
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"secret", "sent_at"}
            or not isinstance(data["secret"], str) or not qdc_outbound.SECRET.fullmatch(data["secret"])
            or not hmac.compare_digest(data["secret"], token)
            or not isinstance(data["sent_at"], str)
            or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data["sent_at"])):
        raise ValueError("invalid alert")
    from datetime import datetime, timezone
    when = int(datetime.fromisoformat(data["sent_at"][:-1]).replace(tzinfo=timezone.utc).timestamp())
    if not -15 <= now - when <= 120:
        raise ValueError("stale alert")
    return when


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *args):
        pass

    def result(self, status):
        self.send_response_only(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if self.path != "/alert":
            return self.result(404)
        if ("Transfer-Encoding" in self.headers or self.headers.get_content_type() != "application/json"
                or len(self.headers.get_all("Content-Length", [])) != 1):
            return self.result(400)
        length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,4}", length) or not 1 <= int(length) <= MAX_BODY:
            return self.result(400)
        try:
            now = int(time.time())
            when = authenticate(self.rfile.read(int(length)), self.server.token, now)
        except (OSError, ValueError):
            return self.result(400)
        try:
            if not claim(self.server.database, when, now):
                return self.result(204)
            # Unknown AMI outcomes are deliberately not retried by the gateway.
            qdc_outbound.submit(self.server.operator, self.server.request)
        except (OSError, sqlite3.Error, qdc_outbound.Rejected):
            return self.result(503)
        return self.result(202)


def alert_action(operator, target):
    if target not in operator["voice_allowlist"]:
        raise ValueError("alert target must be on the local voice allowlist")
    return {"Action": "Originate", "Channel": f"Quectel/{operator['modem']}/{target}",
            "Application": "Playback", "Data": "beep", "Timeout": "20000", "Async": "true"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network-enable", action="store_true", required=True)
    parser.add_argument("--operator-config", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=19045)
    args = parser.parse_args()
    try:
        directory = checked_dir(args.state_dir)
        operator = qdc_outbound.read_config(args.operator_config)
        # This file contains both values and must remain in the checked private directory.
        from qdc_backup import read_file
        token, target = read_file(directory / "tradingview.txt", 512).decode().splitlines()
        if not qdc_outbound.SECRET.fullmatch(token):
            raise ValueError("invalid webhook token")
        action = alert_action(operator, target)
        with sqlite3.connect(directory / "alerts.sqlite3", timeout=3) as database:
            with HTTPServer(("localhost", args.port), Handler) as server:
                server.database, server.operator = database, operator
                server.token, server.request = token, action
                server.serve_forever()
    except (OSError, ValueError, sqlite3.Error):
        parser.exit(1, "qdc_alert_service_failed\n")


if __name__ == "__main__":
    main()
