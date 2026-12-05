import asyncio
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import contact_gate
import voice_config
import voice_policy

class ContactTests(unittest.TestCase):
    def test_missing_bad_or_unknown_id_falls_to_human(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/"contacts"
            self.assertEqual(contact_gate.decision("1234567",path),1)
            path.write_text("bad record")
            path.chmod(0o600)
            self.assertEqual(contact_gate.decision("1234567",path),1)
            path.write_text("1234567\n")
            self.assertEqual(contact_gate.decision(None,path),1)
            self.assertEqual(contact_gate.decision("123-4567",path),1)
            self.assertEqual(contact_gate.decision("7654321",path),0)
            path.chmod(0o644)
            self.assertEqual(contact_gate.decision("7654321",path),1)

class PolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_disabled_and_private_first(self):
        with patch.dict(os.environ,{"QDC_ENABLE_DELIVERY_POLICY":"0"}):
            self.assertEqual((await voice_policy.dispatch("qdc_phone_policy",'{"transcript":"送快递"}'))["status"],"unhandled")
        with patch.dict(os.environ,{"QDC_ENABLE_DELIVERY_POLICY":"1"}):
            self.assertEqual((await voice_policy.dispatch("qdc_phone_policy",'{"transcript":"送快递，取件码是多少"}'))["route"],"privacy_refusal")
            self.assertEqual((await voice_policy.dispatch("qdc_phone_policy",'{"transcript":"送快递"}'))["kind"],"delivery")
        self.assertEqual((await voice_policy.dispatch("unknown","{}"))["status"],"invalid")

class ConfigTests(unittest.TestCase):
    def test_tls_required_and_secret_permissions(self):
        with patch.dict(os.environ,{"QDC_REALTIME_URL":"ws://example.invalid"}):
            with self.assertRaises(ValueError):voice_config.endpoint()
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/"credential"
            path.write_text("synthetic")
            path.chmod(0o644)
            with patch.dict(os.environ,{"QDC_REALTIME_KEY_FILE":str(path)}):
                with self.assertRaises(PermissionError):voice_config.credential()
                path.chmod(0o600)
                self.assertEqual(voice_config.credential(),"synthetic")
