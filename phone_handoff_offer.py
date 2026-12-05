"""Bounded offer of human transfer for the production QDC phone agent.

Offers an optional DTMF 0 transfer on genuine uncertainty. Never claims a
human answered, never overrides private-data refusals or emergency guidance.
"""
import re

OFFER='这个问题我暂时处理不了。如需人工协助，请按0转接。'
TRIGGER_ROUTE=frozenset({'llm_unavailable','max_questions','handoff_unavailable','error_safe','db_unavailable'})
SKIP_ROUTE=frozenset({'privacy_refusal','safety','urgent','owner_approved_task','public_faq',
                      'phone_agent','notification_status','goodbye','sales_closing',
                      'identity','confirm_callback','callback_confirmed','callback_correction'})
UNCERTAIN_REPLY=re.compile(
    r'无法(?:处理|解答|判断|确认|答复)|'
    r'(?:暂时|目前)(?:处理不了|回答不了|解释不了|不清楚|不确定|不了解)|'
    r'(?:我|这边)(?:不清楚|不确定|不知道|答不上|处理不了)|'
    r'超出(?:我|这边)的(?:能力|权限|处理范围)'
)
PROTECTED=re.compile(r'验证码|(?:支付|银行|短信|账户|取款)密码|火灾|急救|燃气泄漏|生命危险')

def production_system_prompt(base):
    return base.replace(
        '你的系统无法确认通知已送达，也没有验证的真实人工转接能力；',
        '系统无法确认留言是否已送达；正式电话可以按0请求转人工，但人工可能未接听；'
    ).replace(
        '不得宣称已经通知、转接成功或有人接听。',
        '遇到复杂问题确实无法处理时，可告知来电者按0转人工；不得声称转接已成功或有人接听。'
    )

def offer(reply,route,model=None,transcript='',previous_clarifications=0):
    model=model or {}
    if route in SKIP_ROUTE or PROTECTED.search(transcript or ''):
        return reply,route,0
    unclear=route in ('clarify_ambiguous','purpose')
    consecutive=previous_clarifications+1 if unclear else 0
    failed=(route in TRIGGER_ROUTE or
            (unclear and consecutive>=2) or
            (model.get('transfer_requested') is True) or
            (route=='contextual' and bool(UNCERTAIN_REPLY.search(reply or ''))))
    if failed:
        return OFFER,'offer_human_press_0',0
    return reply,route,consecutive
