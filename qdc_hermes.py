"""A Hermes Telegram hook for owner-approved, expiring QDC transfer rules."""
import asyncio
from datetime import datetime, timezone
import re
import sqlite3

from temporary_phone_rules import apply, owner_request

RULE_START = re.compile(r"^(?:(?:今天|今日).{0,120}(?:转接给我|转给我|转人工)|"
                        r"(?:临时规则|查看临时规则|查看电话临时规则|列出(?:电话)?临时规则|"
                        r"(?:取消|撤销)(?:电话)?临时规则))")


def authorized(message, owner_id, now):
    user = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    sent = getattr(message, "date", None)
    message_id = getattr(message, "message_id", None)
    return (
        type(owner_id) is int and owner_id > 0
        and type(message_id) is int and message_id > 0
        and getattr(user, "id", None) == owner_id
        and getattr(chat, "id", None) == owner_id
        and getattr(chat, "type", None) == "private"
        and not getattr(user, "is_bot", False)
        and not any(getattr(message, name, None) is not None for name in
                    ("sender_chat", "forward_origin", "forward_date", "via_bot", "edit_date"))
        and isinstance(sent, datetime) and sent.utcoffset() is not None
        and -60 <= (now - sent).total_seconds() <= 180
    )


async def handle_transfer_rule(message, *, owner_id, zone, db_path, now=None):
    """Pass the original Telegram Message before any LLM processing."""
    now = now or datetime.now(timezone.utc)
    text = getattr(message, "text", None)
    if (not isinstance(text, str) or len(text) > 200
            or not RULE_START.match(text.strip()) or not authorized(message, owner_id, now)):
        return False
    try:
        request = owner_request(message, zone, now=now)
        if request is None:
            await message.reply_text("请指定今天转人工的客服、查看电话临时规则或按编号撤销。")
            return True
        receipt = await asyncio.to_thread(apply, request, path=db_path, now=now)
        if request["action"] == "create":
            reply = f"规则 #{receipt['id']} 状态：{receipt['state']}。"
        elif request["action"] == "cancel":
            reply = "规则已撤销。" if receipt["cancelled"] else "当前没有可撤销的规则。"
        else:
            reply = "\n".join(f"#{row['id']} {row['topic']}" for row in receipt["rules"])
            reply = reply or "当前没有生效的电话临时规则。"
    except (OSError, ValueError, KeyError, sqlite3.Error):
        reply = "暂未收到 QDC 确认。请先查看电话临时规则再决定是否重试。"
    await message.reply_text(reply)
    return True
