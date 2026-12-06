import base64
import io
import unittest
from sms_codec import decode_sms,metadata,MAX_BYTES
from sms_agi import run

def encode(value):
    return base64.b64encode(value.encode("utf-8")).decode("ascii")

class SMSCodecTests(unittest.TestCase):
    def test_full_unicode_and_newlines(self):
        body="模拟银行短信：第一行\r\n第二行（测试）🙂,()$"
        value=encode(body)
        self.assertEqual(decode_sms(value),body)
        self.assertEqual(metadata(value)["utf8_bytes"],len(body.encode("utf-8")))
        self.assertEqual(metadata(value)["linefeeds"],1)
        self.assertNotIn("body",metadata(value))
    def test_invalid(self):
        for value in ("","?","YQ", "YR==", "/w==", "YQ==\n",None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    decode_sms(value)
    def test_oversize(self):
        with self.assertRaises(ValueError):
            decode_sms(encode("a"*(MAX_BYTES+1)))
    def test_agi_success_no_payload_output(self):
        value=encode("测试短信\n第二行")
        reader=io.StringIO("agi_request: example\n\n200 result=1 ("+value+")\n200 result=1\n")
        writer=io.StringIO()
        self.assertEqual(run(reader,writer),0)
        self.assertEqual(writer.getvalue(),"GET VARIABLE SMS_BASE64\nSET VARIABLE QDC_SMS_VALID 1\n")
    def test_agi_reject_missing(self):
        reader=io.StringIO("agi_request: example\n\n200 result=0\n200 result=1\n")
        writer=io.StringIO()
        self.assertEqual(run(reader,writer),1)
        self.assertEqual(writer.getvalue(),"GET VARIABLE SMS_BASE64\nSET VARIABLE QDC_SMS_VALID 0\n")
