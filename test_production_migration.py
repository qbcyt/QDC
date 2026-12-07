"""Isolated regression coverage for migrated production components."""
from contextlib import closing
import csv
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import uuid
import wave

from qdc_call_history import History
from qdc_history_web import Handler, LocalHistoryServer, Sessions
import qdc_recover
import sipis_config
import sipis_relay

LO = str(ipaddress.IPv4Address(0x7f000001))
LO6 = str(ipaddress.IPv6Address(1))
SIP_HOST = "example.invalid"
SIP_URI = f"sip:qdc-test@{SIP_HOST}"


def private_json(path, config):
    path.write_text(json.dumps(config))
    path.chmod(0o600)


def sip_packet(start, via, *, user="qdc-test", cseq="1 REGISTER",
               callid="synthetic-call", contact=None, agent=False, body=""):
    fields = [start, *via, f"From: <sip:{user}@example.invalid>;tag=synthetic",
              f"To: <sip:{user}@example.invalid>", f"Call-ID: {callid}", f"CSeq: {cseq}"]
    if contact:
        fields.append(f"Contact: {contact}")
    if agent:
        fields.append("User-Agent: Acrobits SIPIS synthetic")
    return ("\r\n".join([*fields, f"Content-Length: {len(body.encode())}", "", body])).encode()


def relay_config(v4_port, v6_port, asterisk_port, **options):
    return {"listen_v4": [LO, v4_port], "listen_v6": [LO6, v6_port],
            "asterisk": [LO, asterisk_port], "account": "qdc-test",
            "sipis_sources": [LO6 + "/128"], **options}


class SipisTests(unittest.TestCase):
    def test_config_refuses_wildcard_sources_and_unsafe_shared_state(self):
        with self.assertRaises(ValueError):
            sipis_config.from_dict(relay_config(5065, 5060, 45060, sipis_sources=["::/0"]))
        cfg = sipis_config.from_dict(relay_config(5065, 5060, 45060))
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            (root / "unexpected.json").write_text("{}")
            with self.assertRaises(ValueError):
                sipis_relay.claim_state(root, cfg)
            (root / "unexpected.json").unlink()
            sipis_relay.claim_state(root, cfg)
            sipis_relay.claim_state(root, cfg)
            changed = sipis_config.from_dict(relay_config(5065, 5061, 45060))
            with self.assertRaises(ValueError):
                sipis_relay.claim_state(root, changed)

    def test_loopback_register_401_transaction_and_2xx_binding(self):
        try:
            sipis = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        except OSError:
            self.skipTest("IPv6 required for SIPIS loopback test")
        with sipis, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as asterisk, tempfile.TemporaryDirectory() as tmp:
            sipis.bind((LO6, 0))
            asterisk.bind((LO, 0))
            sipis.settimeout(2)
            asterisk.settimeout(2)
            sockets = [(socket.AF_INET, LO), (socket.AF_INET6, LO6)]
            ports = []
            for family, host in sockets:
                with socket.socket(family, socket.SOCK_DGRAM) as candidate:
                    candidate.bind((host, 0))
                    ports.append(candidate.getsockname()[1])
            root = Path(tmp)
            state = root / "state"
            state.mkdir(mode=0o700)
            cfg = root / "relay-input.json"
            private_json(cfg, relay_config(ports[0], ports[1], asterisk.getsockname()[1]))
            with (root / "synthetic.log").open("w+") as logs:
                program = Path(sipis_relay.__file__)
                process = subprocess.Popen([sys.executable, "-B", str(program), "--config", str(cfg),
                                            "--state-dir", str(state), "--listen"], stdout=logs, stderr=logs)
                try:
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and process.poll() is None:
                        logs.seek(0)
                        if "RELAY_READY" in logs.read():
                            break
                        time.sleep(0.02)
                    else:
                        self.fail("isolated relay did not initialize")
                    self._register(sipis, asterisk, state, ports[1], 1, "401 Unauthorized")
                    self.assertFalse((state / "binding.json").exists())
                    self._register(sipis, asterisk, state, ports[1], 2, "200 OK")
                    binding = json.loads((state / "binding.json").read_text())
                    self.assertEqual(binding["binding_callid"], "synthetic-call")
                    self.assertGreater(binding["expires_at"], time.time())
                    self.assertEqual((state / "binding.json").stat().st_mode & 0o777, 0o600)
                    self._voice(sipis, asterisk, ports[0])
                    # Outbound SMS is rejected before the outbox or body is persisted.
                    asterisk.sendto(sip_packet(f"MESSAGE {SIP_URI} SIP/2.0",
                                              ["Via: SIP/2.0/UDP example.invalid;branch=z9hG4bKmsg"],
                                              cseq="3 MESSAGE", body="synthetic body"), (LO, ports[0]))
                    self.assertTrue(asterisk.recv(4096).startswith(b"SIP/2.0 403"))
                    self.assertFalse((state / "message-queue.sqlite3").exists())
                finally:
                    process.terminate()
                    process.wait(timeout=5)
                logs.seek(0)
                log_text = logs.read()
                for value in ("synthetic-call", "example.invalid", "synthetic body"):
                    self.assertNotIn(value, log_text)

    def test_message_queue_deduplicates_and_quarantines_interrupted_delivery(self):
        cfg = sipis_config.from_dict(relay_config(5065, 5060, 45060, message_queue=True))
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            sipis_relay, message_db=None, sipis_addr=(LO6, 5060, 0, 0),
            sipis_contact=SIP_URI, sipis_generation=1,
        ):
            sipis_relay.configure(cfg, Path(tmp))
            packet = sip_packet(f"MESSAGE {SIP_URI} SIP/2.0",
                                ["Via: SIP/2.0/UDP example.invalid;branch=z9hG4bKmsg",
                                 "Authorization: Synthetic test-value"],
                                cseq="3 MESSAGE", body="synthetic body")
            head, body = sipis_relay.split_msg(packet)
            db = None
            try:
                job, created, accepted = sipis_relay.accept_async_message(head, body)
                self.assertTrue(created)
                self.assertTrue(accepted.startswith(b"SIP/2.0 202"))
                self.assertEqual(sipis_relay.accept_async_message(head, body)[:2], (job, False))
                db = sipis_relay.init_message_db_safe()
                stored = db.execute("SELECT request_head FROM message_jobs WHERE id=?", (job,)).fetchone()[0]
                self.assertNotIn("Authorization", stored)
                with db:
                    sipis_relay.create_message_attempt(db, job, stored, body, 0, time.time())
                db.close()
                sipis_relay.message_db = None
                db = sipis_relay.init_message_db_safe()
                self.assertEqual(db.execute("SELECT state FROM message_jobs").fetchone()[0], "REVIEW_REQUIRED")
                self.assertEqual(db.execute("SELECT status FROM message_attempts").fetchone()[0], "REVIEW_REQUIRED")
                self.assertEqual(db.execute("SELECT count(*) FROM message_review_events").fetchone()[0], 1)
            finally:
                if db is not None:
                    db.close()

    def _voice(self, sipis, asterisk, relay_port):
        invite = sip_packet(f"INVITE {SIP_URI} SIP/2.0",
                            [f"Via: SIP/2.0/UDP {SIP_HOST};branch=z9hG4bKvoice"],
                            cseq="4 INVITE", callid="synthetic-voice",
                            body="v=0\r\nm=audio 12000 RTP/AVP 0\r\n")
        asterisk.sendto(invite, (LO, relay_port))
        forwarded, addr = sipis.recvfrom(8192)
        self.assertTrue(forwarded.startswith(b"INVITE "))
        self.assertIn(b"m=audio 12000 RTP/AVP 0", forwarded)
        vias = [line for line in forwarded.decode().split("\r\n") if line.startswith("Via:")]
        reply = sip_packet("SIP/2.0 180 Ringing", vias, cseq="4 INVITE", callid="synthetic-voice")
        sipis.sendto(reply, addr)
        self.assertTrue(asterisk.recv(8192).startswith(b"SIP/2.0 180"))

    def _register(self, sipis, asterisk, state, relay_port, cseq, status):
        request = sip_packet("REGISTER sip:example.invalid SIP/2.0",
                             [f"Via: SIP/2.0/UDP [::1]:{sipis.getsockname()[1]};branch=z9hG4bKclient{cseq}"],
                             cseq=f"{cseq} REGISTER", contact="<sip:qdc-test@[::1]>;expires=240", agent=True)
        sipis.sendto(request, (LO6, relay_port))
        forwarded, addr = asterisk.recvfrom(8192)
        fields = forwarded.decode().split("\r\n")
        vias = [line for line in fields if line.startswith("Via:")]
        rewritten = next(line.split(": ", 1)[1] for line in fields if line.startswith("Contact:"))
        if cseq == 2:
            wrong = sip_packet(f"SIP/2.0 {status}", vias, cseq=f"{cseq} INVITE",
                               contact=rewritten + ";expires=180")
            asterisk.sendto(wrong, addr)
            sipis.settimeout(0.12)
            try:
                with self.assertRaises(TimeoutError):
                    sipis.recv(8192)
            finally:
                sipis.settimeout(2)
            self.assertFalse((state / "binding.json").exists())
        reply = sip_packet(f"SIP/2.0 {status}", vias, cseq=f"{cseq} REGISTER",
                           contact=rewritten + ";expires=180")
        asterisk.sendto(reply, addr)
        self.assertTrue(sipis.recv(8192).startswith(f"SIP/2.0 {status}".encode()))

    def test_stun_mapping_rejects_wrong_peer_and_replay(self):
        dst = (LO, 3478)
        cfg = sipis_config.from_dict(relay_config(5065, 5060, 45060, stun=list(dst), rtp_interface="lab0"))
        with tempfile.TemporaryDirectory() as tmp:
            sipis_relay.configure(cfg, Path(tmp))
            with patch.multiple(sipis_relay, rtp_stun_pending={}, rtp_maps={}, rtp_map_deadlines={},
                                rtp_stun_generation={}):
                import struct
                transaction = b"r" * 12
                generation = sipis_relay.begin_rtp_stun(12000)
                now = time.monotonic()
                sipis_relay.note_rtp_stun(12000, transaction, dst, now, generation)
                attribute = struct.pack("!HHBBH4s", 1, 8, 0, 1, 12000, ipaddress.IPv4Address(0x55667788).packed)
                packet = struct.pack("!HHI12s", 0x0101, len(attribute), sipis_relay.STUN_COOKIE,
                                     transaction) + attribute
                self.assertFalse(sipis_relay.accept_rtp_stun(packet, (LO, 3479), 12000))
                self.assertTrue(sipis_relay.accept_rtp_stun(packet, dst, 12000))
                self.assertFalse(sipis_relay.accept_rtp_stun(packet, dst, 12000))


class RecoveryTests(unittest.TestCase):
    class Fake:
        def __init__(self):
            self.observed = qdc_recover.Observation(True, disconnected=True)
            self.calls = []
            self.failure = None

        def observe(self):
            return self.observed

        def idle(self):
            return self.observed.idle

        def perform(self, action):
            self.calls.append(action)
            if self.failure:
                raise self.failure

    def test_recovery_observations_cooldown_and_unknown_outcome(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self.Fake()
            reason, _ = qdc_recover.tick(root, backend, 1000)
            self.assertEqual(reason, "healthy_or_waiting")
            self.assertFalse((root / qdc_recover.STATE_FILE).exists())
            qdc_recover.tick(root, backend, 1000, apply=True)
            backend.failure = subprocess.TimeoutExpired("synthetic", 5)
            result = qdc_recover.tick(root, backend, 1060, apply=True)
            self.assertEqual(result, (qdc_recover.REVIEW, "modem_reconnect"))
            qdc_recover.tick(root, backend, 1080, apply=True)
            self.assertEqual(backend.calls, ["modem_reconnect"])
            qdc_recover.tick(root, backend, 1090, reviewed=True)
            self.assertEqual(qdc_recover.tick(root, backend, 1120)[0], "cooldown")

    def test_crash_leaves_durable_intent_and_cannot_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self.Fake()
            qdc_recover.tick(root, backend, 1000, apply=True)
            backend.failure = KeyboardInterrupt()
            with self.assertRaises(KeyboardInterrupt):
                qdc_recover.tick(root, backend, 1060, apply=True)
            self.assertIsNotNone(qdc_recover.load_state(root, 2000)["pending"])
            self.assertEqual(qdc_recover.tick(root, backend, 2000, apply=True)[0], qdc_recover.REVIEW)
            self.assertEqual(len(backend.calls), 1)

    def test_busy_and_fresh_snapshot_prevent_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self.Fake()
            qdc_recover.tick(root, backend, 1000, apply=True)
            with patch.object(backend, "observe", side_effect=[backend.observed, qdc_recover.Observation(False)]):
                self.assertEqual(qdc_recover.tick(root, backend, 1060, apply=True)[0], "action_deferred")
            self.assertEqual(backend.calls, [])
            self.assertIsNone(qdc_recover.counts("0 active channels\n0 active calls\n1 active calls"))

    def test_reboot_escalation_requires_observation_opt_in_and_has_long_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = qdc_recover.load_state(root, 2000)
            state.update(disconnected=2, attempts=[["modem_reconnect", 1200]])
            recoverable = qdc_recover.Observation(True, disconnected=True, reboot_available=True)
            self.assertEqual(qdc_recover.plan(recoverable, state, 2000)[1], "modem_reboot")
            self.assertEqual(qdc_recover.plan(self.Fake().observed, state, 2000)[1], "modem_reconnect")
            state["attempts"].insert(0, ["modem_reboot", 1000])
            self.assertEqual(qdc_recover.plan(recoverable, state, 2000), ("rate_limited", None))
            reserved = qdc_recover.Observation(False, disconnected=True, reboot_available=True)
            self.assertIsNone(qdc_recover.plan(reserved, state, 2000)[1])

    def test_wrong_adb_transport_prevents_reboot(self):
        target = qdc_recover.RebootConfig("synthetic", "lab-kernel", Path("/opt/qdc/snapshot"))
        backend = qdc_recover.Backend(qdc_recover.Config("quectel-lab", Path("/run/lock"),
                                                         Path("/run/reserved"), ("0001", "0002"), target))
        with patch.object(backend, "adb", return_value="usb:2-3") as adb:
            with self.assertRaises(qdc_recover.Deferred):
                backend.adb_identity("1-2")
        adb.assert_called_once_with("get-devpath")

    def test_graceful_stop_timeout_cannot_rebind(self):
        backend = qdc_recover.Backend(qdc_recover.Config("quectel-lab", Path("/run/lock"), Path("/run/reserved"), None))
        with patch.object(backend, "idle", return_value=True), patch.object(backend, "modem_status", return_value=["Free"]), \
                patch.object(backend, "command", side_effect=["Stop scheduled", "Start scheduled"]) as commands, \
                patch.object(backend, "wait_for", side_effect=qdc_recover.Deferred()), \
                patch.object(backend, "repair_audio") as repair:
            with self.assertRaises(qdc_recover.Deferred):
                backend.perform("audio_rebind")
        repair.assert_not_called()
        self.assertEqual([c.args[0] for c in commands.call_args_list],
                         ["quectel stop gracefully quectel-lab", "quectel start quectel-lab"])


class HistoryTests(unittest.TestCase):
    def test_login_local_join_ranges_csrf_and_hide(self):
        uid = str(10 ** 9) + ".1"
        aid = str(uuid.uuid4())
        number = "+" + "1" + "202" + "555" + "0100"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cdr, conversations, routes = (root / name for name in ("cdr.csv", "ai.sqlite3", "routes.sqlite3"))
            fields = [""] * 17
            for idx, value in {1: number, 3: "qdc-modem-inbound", 5: "Quectel/quectel-lab", 7: "Dial",
                               9: datetime(2025, 1, 1, 12, 30).strftime("%Y-%m-%d %H:%M:%S"), 12: "15", 13: "10", 14: "ANSWERED", 16: uid}.items():
                fields[idx] = value
            with cdr.open("w", newline="") as stream:
                csv.writer(stream).writerow(fields)
            with closing(sqlite3.connect(routes)) as db, db:
                db.execute("CREATE TABLE routes (uid, ai_uuid, status)")
                db.execute("INSERT INTO routes VALUES (?,?,?)", (uid, aid, "AI_TRANSFER"))
            with closing(sqlite3.connect(conversations)) as db, db:
                db.execute("CREATE TABLE calls (call_id, notification_status)")
                db.execute("CREATE TABLE turns (call_id, role, text, turn_no, event_time)")
                db.execute("INSERT INTO calls VALUES (?,?)", (aid, "synthetic"))
                db.execute("INSERT INTO turns VALUES (?,?,?,?,?)",
                           (aid, "caller", "<script>synthetic</script>", 1, "start"))
            recordings, state = root / "recordings", root / "state"
            recordings.mkdir()
            state.mkdir(mode=0o700)
            with wave.open(str(recordings / (uid + ".wav")), "wb") as recording:
                recording.setparams((1, 2, 8000, 12, "NONE", "not compressed"))
                recording.writeframes(b"\0" * 24)
            credential = b"A" * 36
            with LocalHistoryServer((LO, 0), Handler) as web:
                port = web.server_address[1]
                web.host = f"localhost:{port}"
                web.origin = f"http://{web.host}"
                web.history = History(cdr, "qdc-modem-inbound", timezone.utc, routes=routes,
                                      conversations=conversations, recordings=recordings, state=state)
                web.sessions = Sessions(credential)
                web.secure, web.show_numbers = False, False
                worker = threading.Thread(target=web.serve_forever, daemon=True)
                worker.start()
                try:
                    def make(method, path, content=None, **headers):
                        request = http.client.HTTPConnection("localhost", port, timeout=2)
                        try:
                            request.request(method, path, content, headers)
                            response = request.getresponse()
                            return response.status, dict(response.getheaders()), response.read()
                        finally:
                            request.close()
                    self.assertEqual(make("GET", "/recording/" + uid)[0], 303)
                    self.assertEqual(make("GET", "/calls", Host="untrusted.invalid")[0], 421)
                    common = {"Origin": web.origin, "Content-Type": "application/x-www-form-urlencoded"}
                    status, headers, _ = make("POST", "/login", urlencode({"password": credential.decode()}), **common)
                    self.assertEqual(status, 303)
                    cookie = headers["Set-Cookie"].split(";", 1)[0]
                    detail = make("GET", "/call/" + aid, Cookie=cookie)[2].decode()
                    self.assertIn("AI 转人工", detail)
                    self.assertIn("&lt;script&gt;", detail)
                    self.assertNotIn(number, detail)
                    stream = make("GET", "/recording/" + uid, Cookie=cookie, Range="bytes=0-3")
                    self.assertEqual((stream[0], stream[2]), (206, b"RIFF"))
                    self.assertEqual(make("POST", "/hide", urlencode({"uid": uid}), Cookie=cookie, **common)[0], 403)
                    csrf = re.search(r'name="csrf" value="([^"]+)"', detail)[1]
                    self.assertEqual(make("POST", "/hide", urlencode({"uid": uid, "csrf": csrf}),
                                          Cookie=cookie, **common)[0], 303)
                    self.assertEqual(make("GET", "/recording/" + uid, Cookie=cookie)[0], 404)
                    self.assertTrue((recordings / (uid + ".wav")).exists())
                finally:
                    web.shutdown()
                    worker.join()


if __name__ == "__main__":
    unittest.main()
