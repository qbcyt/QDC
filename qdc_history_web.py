"""Local, authenticated QDC call history and authorized recording playback."""
import argparse
from collections import deque
import hmac
from html import escape
import ipaddress
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from qdc_call_history import History, UID
from qdc_private import private_directory, read_private

TTL = 3600 * 8
COOKIE = "qdc_history"
LOGIN = ('<form method="post" action="/login"><label>访问密钥 '
         '<input name="password" type="password" required autocomplete="current-password"></label>'
         '<button>登录</button></form>')
STYLE = ("body{max-width:58rem;margin:2rem auto;padding:0 1rem;font:1rem/1.6 system-ui;"
         "color:#17252b;background:#f4f7f8}header,main,article{margin-bottom:1rem}"
         "article,main{background:white;border:1px solid #d8e4e7;border-radius:.6rem;padding:1rem}"
         "a{color:#075881}label{display:inline-block}button,input{font:inherit;padding:.3em;margin:.3em}"
         "audio{width:100%}p.turn{white-space:pre-wrap;overflow-wrap:anywhere}")


def html_page(title, body):
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)}</title><style>{STYLE}</style><header><h1>{escape(title)}</h1>'
            f'</header><main>{body}</main></html>').encode("utf-8")


class Sessions:
    def __init__(self, credential):
        self.credential = credential
        self.tokens = {}
        self.failures = deque()
        self.lock = threading.Lock()

    def login(self, password):
        now = time.monotonic()
        with self.lock:
            while self.failures and now - self.failures[0] >= 900:
                self.failures.popleft()
            if len(self.failures) >= 8:
                return 429, None
            if not hmac.compare_digest(self.credential, password.encode()):
                self.failures.append(now)
                return 401, None
            self.failures.clear()
            self.tokens = {key: item for key, item in self.tokens.items() if item[0] > now}
            if len(self.tokens) >= 32:
                del self.tokens[next(iter(self.tokens))]
            token = secrets.token_urlsafe(32)
            self.tokens[token] = (now + TTL, secrets.token_urlsafe(24))
            return 303, token

    def csrf(self, token):
        with self.lock:
            record = self.tokens.get(token)
            return record[1] if record and record[0] > time.monotonic() else None

    def logout(self, token):
        with self.lock:
            self.tokens.pop(token, None)


class LocalHistoryServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Default HTTP server tracebacks include the caller's network address.
        print("history_request_failed", flush=True)


def byte_range(header, size):
    if header is None:
        return 0, size - 1
    matched = re.fullmatch(r"bytes=([0-9]{0,10})-([0-9]{0,10})", header)
    if not matched or not any(matched.groups()):
        raise ValueError("invalid range")
    start, end = matched.groups()
    if not start:
        if int(end) == 0:
            raise ValueError("invalid suffix")
        return max(0, size - int(end)), size - 1
    first = int(start)
    last = size - 1 if not end else min(int(end), size - 1)
    if first > last:
        raise ValueError("invalid range")
    return first, last


def number_label(value, show):
    if not value:
        return "未知号码"
    return value if show else "•••• " + value[-4:]


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def safe_request(self):
        values = self.headers.get_all("Host", [])
        return len(values) == 1 and values[0].lower() == self.server.host

    def session(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None, None
        cookie = cookies.get(COOKIE)
        token = cookie.value if cookie else None
        return token, self.server.sessions.csrf(token)

    def common(self, code, length, content_type):
        self.send_response_only(code)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def page(self, code, title, body=""):
        data = html_page(title, body)
        self.common(code, len(data), "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, path, token=None):
        self.common(303, 0, "text/plain")
        self.send_header("Location", path)
        if token is not None:
            cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={TTL if token else 0}"
            if self.server.secure:
                cookie += "; Secure"
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def form(self, token, target, label, uid=None):
        fields = f'<input type="hidden" name="csrf" value="{escape(token)}">'
        if uid:
            fields += f'<input type="hidden" name="uid" value="{escape(uid)}">'
        return f'<form method="post" action="{target}">{fields}<button>{label}</button></form>'

    def listing(self, query, csrf):
        rows = self.server.history.calls()
        content = [self.form(csrf, "/logout", "退出"),
                   '<form action="/calls"><label>搜索记录 <input name="q" maxlength="48"></label><button>搜索</button></form>']
        for row in rows:
            number = number_label(row["number"], self.server.show_numbers)
            if query and not any(query.casefold() in item.casefold() for item in
                                 (number, row["date"], row["route"])):
                continue
            content.append(f'<article><a href="/call/{row["uid"]}">{escape(number)}</a>'
                           f' · {escape(row["date"])} · {escape(row["route"])}'
                           f' · {row["duration"]} 秒</article>')
        if len(content) == 2:
            content.append("<p>没有匹配的通话。</p>")
        return self.page(200, "蜂窝通话记录", "".join(content))

    def details(self, row, csrf):
        uid = row["uid"]
        label = number_label(row["number"], self.server.show_numbers)
        content = [f'<p><a href="/calls">返回记录</a></p><p>{escape(label)} · {escape(row["date"])}'
                   f' · {escape(row["route"])} · 通话 {row["talk"]} 秒</p>']
        status, transcript = self.server.history.transcript(row)
        if status is not None:
            content.append(f'<p>通知状态：{escape(status)}</p>')
        for role, text in transcript:
            name = "来电人" if role == "caller" else "电话助理"
            content.append(f'<article><strong>{name}</strong><p class="turn">{escape(str(text))}</p></article>')
        try:
            with self.server.history.recording(uid):
                content.append(f'<audio controls preload="none" src="/recording/{uid}"></audio>')
        except (OSError, ValueError):
            pass
        if self.server.history.hidden is not None:
            content.append(self.form(csrf, "/hide", "从后台列表隐藏", uid))
        return self.page(200, "通话详情", "".join(content))

    def stream_audio(self, uid):
        history = self.server.history
        if not UID.fullmatch(uid) or history.get(uid) is None:
            return self.page(404, "录音不存在")
        with history.recording(uid) as (stream, size):
            header = self.headers.get("Range")
            try:
                start, end = byte_range(header, size)
            except ValueError:
                self.common(416, 0, "text/plain")
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            stream.seek(start)
            remaining = end - start + 1
            self.common(206 if header else 200, remaining, "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            if header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            while remaining:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    return
                try:
                    self.wfile.write(chunk)
                except OSError:
                    return
                remaining -= len(chunk)

    def do_GET(self):
        if not self.safe_request():
            return self.page(421, "未经配置的访问地址")
        _, csrf = self.session()
        route = urlsplit(self.path)
        if route.path == "/login":
            return self.redirect("/calls") if csrf else self.page(200, "登录通话后台", LOGIN)
        if not csrf:
            return self.redirect("/login")
        try:
            if route.path in ("/", "/calls"):
                query = parse_qs(route.query, max_num_fields=8).get("q", [""])[0][:48]
                return self.listing(query, csrf)
            if route.path.startswith("/call/"):
                row = self.server.history.get(route.path.removeprefix("/call/"))
                return self.details(row, csrf) if row else self.page(404, "通话不存在")
            if route.path.startswith("/recording/"):
                return self.stream_audio(route.path.removeprefix("/recording/"))
        except (FileNotFoundError, ValueError):
            return self.page(404, "资源不可用")
        except (OSError, sqlite3.Error, OverflowError):
            return self.page(503, "暂时无法读取通话记录")
        return self.page(404, "页面不存在")

    def request_form(self):
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                or self.headers.get_content_type() != "application/x-www-form-urlencoded"):
            raise ValueError("invalid form")
        length = int(lengths[0])
        if not 1 <= length <= 4096:
            raise ValueError("invalid form length")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("incomplete form")
        return {key: values[0] for key, values in parse_qs(raw.decode(), max_num_fields=8).items()
                if len(values) == 1}

    def do_POST(self):
        if not self.safe_request() or self.headers.get_all("Origin", []) != [self.server.origin]:
            return self.page(403, "请求来源无效")
        try:
            fields = self.request_form()
            if self.path == "/login":
                status, token = self.server.sessions.login(fields.get("password", ""))
                if token:
                    return self.redirect("/calls", token)
                return self.page(status, "登录暂不可用" if status == 429 else "访问密钥不正确", LOGIN)
            token, csrf = self.session()
            if not csrf or not hmac.compare_digest(csrf.encode(), fields.get("csrf", "").encode()):
                return self.page(403, "请重新登录")
            if self.path == "/logout":
                self.server.sessions.logout(token)
                return self.redirect("/login", "")
            if self.path == "/hide":
                self.server.history.hide(fields.get("uid", ""))
                return self.redirect("/calls")
        except (OSError, ValueError, sqlite3.Error):
            return self.page(400, "请求无法完成")
        return self.page(404, "页面不存在")


def load_config(path):
    data = json.loads(read_private(path))
    required = {"cdr", "context", "password_file"}
    allowed = required | {"timezone", "routes", "conversations", "recordings", "state_dir", "show_numbers",
                          "origin", "cert_file", "key_file"}
    if not isinstance(data, dict) or required - data.keys() or data.keys() - allowed:
        raise ValueError("invalid history configuration")
    for key in ("cdr", "password_file", "routes", "conversations", "recordings", "state_dir", "cert_file", "key_file"):
        if key in data:
            data[key] = Path(data[key])
            if not data[key].is_absolute():
                raise ValueError("expected absolute history paths")
    if (not isinstance(data["context"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", data["context"])
            or type(data.get("show_numbers", False)) is not bool
            or ("cert_file" in data) != ("key_file" in data)):
        raise ValueError("invalid history configuration")
    return data


def run(data, port):
    loopback = socket.gethostbyname("localhost")
    if not ipaddress.ip_address(loopback).is_loopback:
        raise ValueError("localhost must resolve to loopback")
    host = f"localhost:{port}"
    origin = data.get("origin", f"http://{host}")
    parsed = urlsplit(origin)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query
            or parsed.fragment or origin != f"{parsed.scheme}://{parsed.netloc}"
            or parsed.scheme not in ("http", "https")
            or (parsed.scheme == "http" and origin != f"http://{host}")):
        raise ValueError("expected exact local or HTTPS origin")
    password = read_private(data["password_file"], 512).strip()
    if len(password) < 24 or not re.fullmatch(rb"[A-Za-z0-9_-]+", password):
        raise ValueError("expected a long URL-safe access key")
    state = private_directory(data["state_dir"]) if data.get("state_dir") else None
    history = History(data["cdr"], data["context"], ZoneInfo(data.get("timezone", "UTC")),
                      routes=data.get("routes"), conversations=data.get("conversations"),
                      recordings=data.get("recordings"), state=state)
    with LocalHistoryServer((loopback, port), Handler) as server:
        server.history, server.sessions = history, Sessions(password)
        server.host, server.origin = parsed.netloc.lower(), origin
        server.show_numbers, server.secure = data.get("show_numbers", False), parsed.scheme == "https"
        if "cert_file" in data:
            if not server.secure:
                raise ValueError("certificate requires HTTPS origin")
            read_private(data["key_file"])
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(data["cert_file"], data["key_file"])
            server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=19038)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("invalid port")
    try:
        os.umask(0o077)
        run(load_config(args.config), args.port)
    except (OSError, ValueError, TypeError, KeyError):
        print("history_service_unavailable")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
