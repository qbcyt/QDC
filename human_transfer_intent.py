"""Allowlisted deterministic spoken requests to connect to the human owner.

No model-generated intent alone may authorize a call transfer.
"""
import re

_EXACT = frozenset((
    "0", "零", "按0", "按零", "转人工", "转接人工", "人工", "真人",
    "找人工", "找真人", "找本人", "找机主", "我要人工", "我要真人",
    "要人工", "转给本人", "转给机主", "转人工客服"
))
_PHRASE = re.compile(
    r"(?:我要|我想|我需要|需要|请|麻烦|帮我|给我|可以|能不能|能|请你|想|要|直接|现在)"
    r".{0,16}?"
    r"(?:转接?(?:到|给)?人工|转人工|找(?:个)?人工|找(?:个)?真人|找(?:到)?本人|找机主|"
    r"转给(?:真人|本人|机主)|让(?:真人|本人|机主)接(?:电话)?|和(?:真人|本人|机主)(?:说话|通话))"
)
_NEG = re.compile(r"(?:不|别|无需|不用|不需要|不想|不要).{0,5}?(?:转人工|转接人工|找人工|找真人|找本人|转给机主)")
_HYPOTHETICAL = re.compile(r"(?:如果|假如|比如|假设|听说).{0,18}(?:转人工|找真人|找本人)")
_FILLER = re.compile(r"^(?:喂|你好|您好|那个|嗯|啊|请问|对了){1,4}")


def wants_transfer(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 180:
        return False
    s = re.sub(r"[\s，,。！？!?、：:；;～~]+", "", text).lower()
    if not s or len(s) > 150:
        return False
    s = _FILLER.sub("", s) or s
    if _NEG.search(s) or _HYPOTHETICAL.search(s):
        return False
    return s in _EXACT or bool(_PHRASE.search(s))
