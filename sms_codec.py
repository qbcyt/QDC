"""Preserve the original chan_quectel UTF-8 payload. Never log message data."""
import base64
import binascii

MAX_BYTES = 65536
def decode_sms(encoded):
    if not isinstance(encoded, str) or not encoded or len(encoded) > ((MAX_BYTES+2)//3)*4:
        raise ValueError("missing or oversized SMS payload")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw)>MAX_BYTES or base64.b64encode(raw).decode("ascii") != encoded:
            raise ValueError("noncanonical SMS encoding")
        return raw.decode("utf-8",errors="strict")
    except (UnicodeError,binascii.Error,ValueError):
        raise ValueError("invalid SMS payload") from None

def metadata(encoded):
    body = decode_sms(encoded)
    return {"characters":len(body),"utf8_bytes":len(body.encode("utf-8")),
            "linefeeds":body.count("\n"),"carriage_returns":body.count("\r"),
            "controls":sum(ord(c)<32 and c not in "\n\r\t" for c in body)}
