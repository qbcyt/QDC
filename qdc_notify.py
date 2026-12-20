"""Explicitly invoked, metadata-only notifications. No caller number, SMS, or transcript."""
import argparse
import json
import os
from pathlib import Path
import stat
import string
import sys
import urllib.request
import urllib.parse

EVENTS={
    "ai_answer":"QDC: AI answered",
    "human_answer":"QDC: human answered",
    "ai_transfer":"QDC: human transfer connected",
    "ai_transfer_failed":"QDC: human transfer did not connect",
    "owner_takeover":"QDC: owner takeover completed",
    "missed_call":"QDC: missed call",
    "sms_received":"QDC: SMS received",
    "service_unavailable":"QDC: service unavailable",
    "service_recovered":"QDC: service recovered",
}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def read_config(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode)!=0o600:
        raise ValueError("unsafe configuration permissions")
    with path.open("r",encoding="utf-8") as f:
        value=f.read(8193)
    if len(value)>8192:
        raise ValueError("oversized configuration")
    data=json.loads(value)
    if not isinstance(data,dict) or set(data)-{"telegram","bark"} or not data:
        raise ValueError("invalid configuration")
    return data

def endpoint(url):
    if not isinstance(url,str) or len(url)>2048:
        raise ValueError("invalid endpoint")
    p=urllib.parse.urlsplit(url)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.fragment or any(c.isspace() for c in url):
        raise ValueError("HTTPS endpoint required")
    return url

def requests_for(config,event):
    if event not in EVENTS:
        raise ValueError("unknown event")
    message=EVENTS[event]
    if "telegram" in config:
        t=config["telegram"]
        if not isinstance(t,dict) or set(t)!={"bot_token","chat_id"}:
            raise ValueError("invalid Telegram configuration")
        token=t["bot_token"]
        chat=t["chat_id"]
        if not isinstance(token,str) or not token or len(token)>256 or any(c not in (string.ascii_letters+string.digits+":_-") for c in token):
            raise ValueError("invalid bot token")
        if not isinstance(chat,(int,str)) or isinstance(chat,bool) or not str(chat).lstrip("-").isdigit():
            raise ValueError("invalid chat id")
        # Provider domain is fixed; the token is never logged.
        url="https://"+"api.telegram.org/bot"+token+"/sendMessage"
        yield "telegram",url,{"chat_id":chat,"text":message}
    if "bark" in config:
        b=config["bark"]
        if not isinstance(b,dict) or set(b)!={"push_url"}:
            raise ValueError("invalid Bark configuration")
        yield "bark",endpoint(b["push_url"]),{"title":"QDC","body":message}

def send(config,event,opener=None):
    jobs=list(requests_for(config,event))
    if not jobs:
        raise ValueError("no destinations")
    opener=opener or urllib.request.build_opener(NoRedirect())
    result={}
    for name,url,payload in jobs:
        try:
            request=urllib.request.Request(url,data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type":"application/json"},method="POST")
            with opener.open(request,timeout=8) as response:
                if not 200<=response.status<300:
                    result[name]=False
                    continue
                raw=response.read(8193)
                obj=json.loads(raw)
                if name=="telegram":
                    result[name]=isinstance(obj,dict) and obj.get("ok") is True
                else:
                    result[name]=isinstance(obj,dict) and obj.get("code")==200
        except (OSError,ValueError,TypeError):
            result[name]=False
    return result

def main():
    p=argparse.ArgumentParser(description="Send fixed event text only, using an explicitly configured destination")
    p.add_argument("event",choices=sorted(EVENTS))
    p.add_argument("--config",required=True)
    a=p.parse_args()
    try:
        result=send(read_config(a.config),a.event)
    except (OSError,ValueError,TypeError):
        print("notification_config_or_delivery_failed",file=sys.stderr)
        return 1
    print(json.dumps(result,sort_keys=True))
    return 0 if all(result.values()) else 1

if __name__=="__main__":
    sys.exit(main())
