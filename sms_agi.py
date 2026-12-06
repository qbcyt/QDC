#!/usr/bin/python3
"""Read-only AGI validation of inbound SMS; no shell, storage, external requests or raw logs."""
import re
import sys
from sms_codec import metadata

MAX_LINE=90000
def run(reader,writer):
    def read():
        line=reader.readline(MAX_LINE+1)
        if not line or len(line)>MAX_LINE or not line.endswith("\n"):
            raise ValueError("AGI line invalid")
        return line.rstrip("\r\n")
    def command(text):
        writer.write(text+"\n")
        writer.flush()
        return read()
    try:
        for _ in range(100):
            line=read()
            if not line:
                break
            if ":" not in line:
                raise ValueError("AGI header invalid")
        else:
            raise ValueError("AGI header limit")
        result=command("GET VARIABLE SMS_BASE64")
        match=re.fullmatch(r"200 result=1 \(([A-Za-z0-9+/=]+)\)",result)
        if not match:
            raise ValueError("payload unavailable")
        metadata(match.group(1))
    except (ValueError,OSError):
        try:command("SET VARIABLE QDC_SMS_VALID 0")
        except (ValueError,OSError):pass
        return 1
    try:
        return 0 if command("SET VARIABLE QDC_SMS_VALID 1").startswith("200 result=1") else 1
    except (ValueError,OSError):
        return 1

if __name__=="__main__":
    sys.exit(run(sys.stdin,sys.stdout))
