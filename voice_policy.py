"""Local bounded policy tool, without SSH, contacts, or task secrets."""
import json
import os
import re
from pathlib import Path
import sqlite3
from phone_delivery_policy import route
from temporary_phone_rules import match_transfer

TOOL_NAME = "qdc_phone_policy"
TOOLS = [{"type":"function","function":{"name":TOOL_NAME,
    "description":"使用来电者原话查询电话业务规则，不得推测机主资料。",
    "parameters":{"type":"object","properties":{"transcript":{"type":"string"}},"required":["transcript"],"additionalProperties":False}}}]
PRIVATE = re.compile(r"验证码|取件码|收件码|密码|住址|地址|门禁|银行|账户|身份证|家人|家庭|机主.{0,8}(在家|在哪|号码|电话)")
def result(status, kind, reply=None):
    return {"status":status,"route":kind,"reply":reply}

async def dispatch(name, raw_args, previous=None):
    if name != TOOL_NAME or not isinstance(raw_args,str) or len(raw_args)>2048:
        return result("invalid","invalid")
    try:
        value=json.loads(raw_args)
        if not isinstance(value,dict) or set(value)!={"transcript"}:
            raise ValueError()
        text=value["transcript"]
        if not isinstance(text,str) or not 1<=len(text)<=180:
            raise ValueError()
    except (TypeError,ValueError):
        return result("invalid","invalid")
    if PRIVATE.search(text):
        return result("matched","privacy_refusal","抱歉，我不能提供这些信息。")
    rules_db = os.getenv("QDC_RULES_DB")
    if rules_db:
        try:
            if match_transfer(text, path=Path(rules_db)) is not None:
                return result("matched", "owner_transfer")
        except (OSError, sqlite3.Error):
            pass
    if os.getenv("QDC_ENABLE_DELIVERY_POLICY","0")=="1":
        item=route(text,previous=previous if previous in ("delivery","takeout","pickup") else None)
        if item:
            return {"status":"matched","route":item["route"],"reply":item["reply"],"kind":item["kind"]}
    return result("unhandled","unhandled")
