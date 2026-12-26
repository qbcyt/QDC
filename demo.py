"""Offline walkthrough using synthetic inputs only."""
import base64
import tempfile
from pathlib import Path

from contact_gate import decision
from dtmf_inband import DetectZero, synthetic_digit
from phone_delivery_policy import route
from sms_codec import metadata


def detect_zero(pcm):
    detector = DetectZero()
    return any(detector.feed(pcm[i:i+320]) for i in range(0, len(pcm), 320))


def walkthrough():
    with tempfile.TemporaryDirectory() as root:
        contacts = Path(root) / "contacts"
        contacts.touch(mode=0o600)
        contacts.write_text("0000001\n", encoding="utf8")

        def destination(number):
            return "human" if decision(number, contacts) else "assistant"

        yield "Known caller", destination("000-0001")
        target = destination("0000002")
        yield "Unknown caller", target
        if target == "assistant":
            answer = route("我是快递员")
            yield "Simulated assistant (local policy)", answer["reply"]
            if detect_zero(synthetic_digit(941, 1336)):
                yield "Key 0 detected", "request human handoff"
        contacts.unlink()
        yield "Missing contacts", destination("0000002")
        sms = metadata(base64.b64encode("你好 QDC".encode()).decode())
        yield "UTF-8 SMS", f"{sms['characters']} characters, {sms['utf8_bytes']} bytes"


if __name__ == "__main__":
    for event, outcome in walkthrough():
        print(f"{event} -> {outcome}")
