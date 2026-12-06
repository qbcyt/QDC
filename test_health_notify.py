import io
import json
import pathlib
import tempfile
import unittest
import qdc_health
import qdc_notify

class Response:
    status=200
    def __init__(self,obj):self.body=json.dumps(obj).encode()
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def read(self,n):return self.body[:n]

class MockOpener:
    def __init__(self):self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request)
        if "telegram.org" in request.full_url:return Response({"ok":True})
        return Response({"code":200})

class HealthTests(unittest.TestCase):
    def test_results(self):
        self.assertEqual(qdc_health.check({"voice":5004,"relay":19036},lambda p:p==5004),{"voice":True,"relay":False})

class NotifyTests(unittest.TestCase):
    def test_fixed_text_only(self):
        op=MockOpener()
        cfg={"telegram":{"bot_token":"synthetic:token","chat_id":"1"},"bark":{"push_url":"https://example.invalid/push"}}
        self.assertEqual(qdc_notify.send(cfg,"sms_received",op),{"telegram":True,"bark":True})
        for request in op.requests:
            obj=json.loads(request.data)
            self.assertIn("QDC: SMS received",obj.values())
            self.assertNotIn("number",obj)
            self.assertNotIn("sms_body",obj)
    def test_invalid_event_or_endpoint(self):
        op=MockOpener()
        for cfg,event in [({"bark":{"push_url":"http://example.invalid"}},"missed_call"),({"bark":{"push_url":"https://example.invalid"}},"arbitrary text")]:
            with self.assertRaises(ValueError):qdc_notify.send(cfg,event,op)
        self.assertEqual(op.requests,[])
    def test_config_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=pathlib.Path(tmp)/"config"
            p.write_text('{"bark":{"push_url":"https://example.invalid/push"}}')
            p.chmod(0o644)
            with self.assertRaises(ValueError):qdc_notify.read_config(p)
            p.chmod(0o600)
            self.assertIn("bark",qdc_notify.read_config(p))
    def test_provider_failure(self):
        class Fail:
            def open(self,*a,**kw):raise OSError("synthetic")
        self.assertEqual(qdc_notify.send({"bark":{"push_url":"https://example.invalid/push"}},"service_unavailable",Fail()),{"bark":False})
