import asyncio
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import socketserver
import sqlite3
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import contact_gate
import phone_cloud_fallback
import qdc_backup
import qdc_hermes
import qdc_outbound
import qdc_tradingview
import voice_policy


LAB_NUMBER = "+" + "1" + "202" + "555" + "0100"


class OutboundTests(unittest.TestCase):
    def config(self):
        return {
            "username": "qdc-operator", "secret": "W" * 36, "port": 5038,
            "modem": "quectel-lab", "handset": "qdc-handset",
            "voice_allowlist": [LAB_NUMBER], "sms_allowlist": [LAB_NUMBER],
        }

    def test_synthetic_ami_receives_auth_and_fixed_actions(self):
        frames = []

        class FakeAMI(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"Asterisk Call Manager/11.0.0\r\n")
                for _ in range(2):
                    data = {}
                    for line in iter(self.rfile.readline, b"\r\n"):
                        if not line:
                            return
                        key, value = line.decode().rstrip("\r\n").split(": ", 1)
                        data[key] = value
                    frames.append(data)
                    self.wfile.write(f"Response: Success\r\nActionID: {data['ActionID']}\r\n\r\n".encode())

        with socketserver.TCPServer(("localhost", 0), FakeAMI) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                config = self.config()
                config["port"] = server.server_address[1]
                qdc_outbound.submit(config, qdc_outbound.action(config, "sms", LAB_NUMBER,
                                                               "合成短信\n路径\\test"))
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual([frame["Action"] for frame in frames], ["Login", "QuectelSendSMS"])
        self.assertEqual(frames[1]["Message"], r"合成短信\n路径\\test")
        self.assertEqual(qdc_outbound.action(self.config(), "voice", LAB_NUMBER)["Channel"], "PJSIP/qdc-handset")

    def test_operator_rejects_unlisted_numbers_header_injection_and_public_config(self):
        config = self.config()
        with self.assertRaises(ValueError):
            qdc_outbound.action(config, "voice", "1234567")
        with self.assertRaises(ValueError):
            qdc_outbound.action(config, "sms", LAB_NUMBER, "hello\r\nAction: Originate")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "synthetic.json"
            path.write_text(json.dumps(config))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                qdc_outbound.read_config(path)
            path.chmod(0o600)
            self.assertEqual(qdc_outbound.read_config(path), config)


class NotificationTests(unittest.TestCase):
    def test_fastagi_notification_is_metadata_only(self):
        captured = []

        def queue(event):
            captured.append(event)
            return True

        with patch.object(contact_gate, "notify_event", queue):
            with contact_gate.Server(("localhost", 0), contact_gate.Handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()

                async def call():
                    reader, writer = await asyncio.open_connection("localhost", server.server_address[1])
                    try:
                        writer.write(b"agi_network_script: /notify/sms_received\r\n"
                                     b"agi_callerid: synthetic-private-field\r\n\r\n")
                        await writer.drain()
                        self.assertEqual(await reader.readline(), b"SET VARIABLE QDC_EVENT_ENQUEUED 1\n")
                        writer.write(b"200 result=1\n")
                        await writer.drain()
                    finally:
                        writer.close()
                        await writer.wait_closed()
                try:
                    asyncio.run(call())
                finally:
                    server.shutdown()
                    thread.join()
        self.assertEqual(captured, ["sms_received"])

    def test_no_automatic_queue_by_default(self):
        with patch.dict(os.environ, {"QDC_ENABLE_AGI_NOTIFICATIONS": "0"}):
            with patch("qdc_notify.read_config") as config:
                self.assertFalse(contact_gate.notify_event("sms_received"))
                config.assert_not_called()


class HermesTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_hook_then_voice_policy_reads_same_rule(self):
        now = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
        replies = []

        async def reply(text):
            replies.append(text)

        message = SimpleNamespace(text="今天如果样例客服来电，直接转接给我", date=now, message_id=8,
                                  chat=SimpleNamespace(type="private", id=7),
                                  from_user=SimpleNamespace(id=7), reply_text=reply)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "rules.sqlite3"
            self.assertFalse(await qdc_hermes.handle_transfer_rule(message, owner_id=9,
                                                                 zone="UTC", db_path=path, now=now))
            self.assertFalse(path.exists())
            self.assertTrue(await qdc_hermes.handle_transfer_rule(message, owner_id=7,
                                                                zone="UTC", db_path=path, now=now))
            self.assertIn("active", replies[0])
            with patch.dict(os.environ, {"QDC_RULES_DB": str(path)}):
                from temporary_phone_rules import match_transfer
                with patch("voice_policy.match_transfer", side_effect=lambda text, **kw:
                           match_transfer(text, now=now, **kw)):
                    result = await voice_policy.dispatch(voice_policy.TOOL_NAME,
                                                         '{"transcript":"我是样例客服。"}')
            self.assertEqual(result["route"], "owner_transfer")


class FallbackTests(unittest.TestCase):
    def test_gemini_request_uses_only_fixed_category_and_rejects_false_claims(self):
        class MockOpener:
            def open(self, request, timeout):
                body = json.loads(request.data)
                self.prompt = body["contents"][0]["parts"][0]["text"]
                encoded = json.dumps({"candidates": [{"content": {
                    "parts": [{"text": "已通知机主"}]}}]}).encode()
                return io.BytesIO(encoded)

        opener = MockOpener()
        reply, route = phone_cloud_fallback.fallback("private synthetic caller input",
                                                    url="https://example.invalid", api_key="synthetic",
                                                    model="model", opener=opener)
        self.assertIn("类别：其他", opener.prompt)
        self.assertNotIn("private synthetic", opener.prompt)
        self.assertNotIn("已通知", reply)
        self.assertEqual(route, "local_generic")


class TradingViewTests(unittest.TestCase):
    def test_alert_token_age_and_durable_cooldown(self):
        moment = datetime(2025, 1, 1, tzinfo=timezone.utc)
        now = int(moment.timestamp())
        token = "x" * 36
        raw = json.dumps({"secret": token, "sent_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ")}).encode()
        self.assertEqual(qdc_tradingview.authenticate(raw, token, now), now)
        with self.assertRaises(ValueError):
            qdc_tradingview.authenticate(raw, "z" * 36, now)
        with self.assertRaises(ValueError):
            qdc_tradingview.authenticate(raw, token, now + 121)
        with sqlite3.connect(":memory:") as db:
            self.assertTrue(qdc_tradingview.claim(db, now, now))
            self.assertFalse(qdc_tradingview.claim(db, now, now + 301))
            self.assertFalse(qdc_tradingview.claim(db, now + 1, now + 1))
            self.assertTrue(qdc_tradingview.claim(db, now + 301, now + 301))


@unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "requires age")
class BackupTests(unittest.TestCase):
    def test_real_encrypted_roundtrip_excludes_queue_and_cannot_overwrite(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            identity, recipients = root / "identity", root / "recipients"
            subprocess.run(["age-keygen", "-o", str(identity)], check=True, stderr=subprocess.DEVNULL)
            recipients.write_bytes(subprocess.check_output(["age-keygen", "-y", str(identity)]))
            config = root / "config"
            config.mkdir()
            config_file = config / "realtime.key"
            config_file.write_bytes(b"synthetic-test-value")
            config_file.chmod(0o600)
            (config / "outbox.sqlite3").touch()
            archive = root / "snapshot.age"
            qdc_backup.backup(config, recipients, archive)
            self.assertNotIn(b"synthetic-test-value", archive.read_bytes())
            with self.assertRaises(FileExistsError):
                qdc_backup.backup(config, recipients, archive)
            restored = root / "restored"
            qdc_backup.restore(archive, identity, restored)
            self.assertEqual({p.name for p in restored.iterdir()}, {"realtime.key"})
            self.assertEqual((restored / "realtime.key").read_bytes(), b"synthetic-test-value")
            self.assertEqual((restored / "realtime.key").stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                qdc_backup.restore(archive, identity, restored)
