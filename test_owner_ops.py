import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import contact_gate
import qdc_notify
import qdc_recordings
import qdc_watch
import voice_bridge


class OwnerOps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.root.chmod(0o700)

    def test_dialplan_guards(self):
        deploy = Path(__file__).parent / "deploy"
        conf = (deploy / "extensions.qdc-owner.example.conf").read_text()
        owner, incoming = conf.split("[qdc-owner-ai]")
        owner = "\n".join(line for line in owner.splitlines() if not line.lstrip().startswith(";"))
        self.assertNotIn("CALLERID", owner)
        steps = ["9900,1", "CHANNEL(channeltype)", "CHANNEL(endpoint)", "OWNER_ENDPOINT",
                 "Hangup(21)", "TRYLOCK(", "IMPORT(", "SHARED(", "ChannelRedirect(", "CHANNELREDIRECT_STATUS"]
        self.assertEqual(sorted(steps, key=owner.index), steps)
        self.assertIn('!="1"]?release', owner)
        self.assertIn('!=""]?release', owner)
        self.assertIn("n(join),Set(QDC_OWNER_ELIGIBLE=0)", incoming)
        self.assertIn("Bridge(${QDC_OWNER_PEER},x)", incoming)
        self.assertIn('="SUCCESS"]?done:human', incoming)
        self.assertIn("Goto(qdc-human-test,s,1)", incoming)
        for other in deploy.glob("extensions.*.example.conf"):
            if "-owner." not in other.name:
                self.assertNotIn("9900", other.read_text())
                self.assertNotIn("qdc-owner-only", other.read_text())

    def test_route_binding(self):
        uid = "1" * 10 + ".1"
        ai = str(uuid.uuid4())
        with patch.dict(os.environ, {"QDC_ROUTE_DIR": str(self.root)}):
            self.assertFalse(contact_gate.save_route("../", ai, "AI_ANSWER"))
            self.assertFalse(contact_gate.save_route(uid, ai, "PRIVATE"))
            self.assertTrue(contact_gate.save_route(uid, ai, "AI_ANSWER"))
            self.assertFalse(contact_gate.save_route(uid, str(uuid.uuid4()), "AI_TRANSFER"))
            self.assertTrue(contact_gate.save_route(uid, ai, "OWNER_TAKEOVER"))
        db = sqlite3.connect(self.root / "routes.sqlite3")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT * FROM routes").fetchall(), [(uid, ai, "OWNER_TAKEOVER")])
        self.assertIn(contact_gate.NOTIFY_EVENTS["notify/owner_takeover"], qdc_notify.EVENTS)

    def test_spoken_handoff(self):
        event = dict(type="conversation.item.input_audio_transcription.completed", transcript="请转人工")
        with patch.dict(os.environ, {"QDC_SPOKEN_HANDOFF": "0"}):
            self.assertFalse(voice_bridge.spoken_handoff(event))
        with patch.dict(os.environ, {"QDC_SPOKEN_HANDOFF": "1"}):
            self.assertTrue(voice_bridge.spoken_handoff(event))
            self.assertFalse(voice_bridge.spoken_handoff(dict(event, transcript="不要转人工")))
            self.assertFalse(voice_bridge.spoken_handoff(dict(event, type="response.audio_transcript.done")))

    def test_hysteresis(self):
        state, events = {}, []
        for ok in [False, False, True, False, False, False, False, True, True, True]:
            state, event = qdc_watch.advance(state, ok)
            events.append(event)
        self.assertEqual(events, [None] * 5 + ["service_unavailable", None, None, "service_recovered", None])

    def test_mapping(self):
        path = self.root / "mapping"
        self.assertFalse(qdc_watch.mapping_ok(path, 100))
        path.write_text(json.dumps(dict(ip=".".join(["192","0","2","1"]), port=1234, verified_at=10)))
        self.assertTrue(qdc_watch.mapping_ok(path, 100))
        self.assertFalse(qdc_watch.mapping_ok(path, 101))
        self.assertFalse(qdc_watch.mapping_ok(path, 9))
        link = self.root / "link"
        link.symlink_to(path)
        self.assertFalse(qdc_watch.mapping_ok(link, 100))

    def test_recording_boundaries(self):
        old, recent, link = [self.root / ("1" * 10 + "." + str(i) + ".wav") for i in range(3)]
        old.write_bytes(b"wav")
        recent.touch()
        link.symlink_to(old)
        other = self.root / "other.wav"
        other.touch()
        for p in [old, other]:
            os.utime(p, (1, 1))
        self.assertEqual([p for p, _ in qdc_recordings.plan(self.root, time.time(), 0, 1, 1, 1)], [old])
        args = ["watch", "--directory", str(self.root), "--days", "1", "--max-mib", "1", "--reserve-mib", "1"]
        with patch("sys.argv", args):
            self.assertEqual(qdc_recordings.main(), 0)
        self.assertTrue(old.exists())
        with patch("sys.argv", args + ["--apply"]):
            self.assertEqual(qdc_recordings.main(), 0)
        self.assertFalse(old.exists())
        self.assertTrue(link.is_symlink() and recent.exists() and other.exists())
