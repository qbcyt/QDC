"""Deterministic compiler for an untrusted LLM's telephone-task suggestion.

The caller MUST independently attest the owner channel. This module does not
establish authentication: it verifies the proposed facts are anchored in an
explicit owner instruction and refuses invented fields. No side effects.
"""
import datetime as dt
import re
from zoneinfo import ZoneInfo

class IntakeError(ValueError):
    pass


def compile_pickup(owner_instruction, model_suggestion, *, authenticated_owner=False,
                   timezone='Asia/Tokyo', now=None):
    if not authenticated_owner:
        raise IntakeError('verified owner channel required')
    if not isinstance(owner_instruction,str) or not isinstance(model_suggestion,dict):
        raise IntakeError('missing owner instruction and structured suggestion')
    if not 10 <= len(owner_instruction) <= 700:
        raise IntakeError('invalid owner instruction length')
    if model_suggestion.get('kind') not in ('pickup','parcel_pickup'):
        raise IntakeError('unsupported model task type')
    if not ('快递' in owner_instruction and any(v in owner_instruction for v in ('取件','寄件','寄快递','揽收'))):
        raise IntakeError('owner instruction does not authorize a pickup task')
    if not ('今天' in owner_instruction or '今日' in owner_instruction):
        raise IntakeError('owner must specify a supported expiry such as today')
    phrase = str(model_suggestion.get('public_message') or '').split('。',1)[0].strip()
    if not phrase or phrase not in owner_instruction:
        raise IntakeError('public speech must be verbatim owner-approved text')
    if len(phrase)>80 or re.search(r'取件码|收件码|验证码|密码|订单号|门禁|电话号码|住址',phrase):
        raise IntakeError('public speech contains restricted details')
    code = model_suggestion.get('pickup_code')
    if code is not None:
        code = str(code).strip()
        if not re.fullmatch(r'[A-Za-z0-9]{3,12}',code) or code not in owner_instruction:
            raise IntakeError('pickup code not explicitly present in owner instruction')
    reference = model_suggestion.get('verification_reference')
    if reference is not None:
        reference = str(reference).strip()
        if reference not in owner_instruction or not (5 <= len(reference) <= 50):
            raise IntakeError('verification reference not authorized by owner')
    tz = ZoneInfo(timezone)
    now = now or dt.datetime.now(tz)
    if now.tzinfo is None:
        raise IntakeError('clock must be timezone-aware')
    local = now.astimezone(tz)
    expiry = local.replace(hour=23,minute=59,second=59,microsecond=0)
    if expiry<=local:
        raise IntakeError('today has expired')
    import re as _re
    # Explicit owner instruction may authorize sharing a parcel pickup code.
    # Negation or an extra verification requirement overrides that permission.
    release = bool(code and _re.search(r'(?:告诉(?:他|她|快递员|取件员)|直接(?:告诉|告知|报给)).{0,48}(?:取件码|收件码|提货码)|(?:取件码|收件码|提货码).{0,16}(?:告诉|告知|报给)(?:他|快递员)?', owner_instruction))
    deny = bool(_re.search(r'(?:不要|不得|不能|别|不可).{0,24}(?:告诉|报出|给码|取件码|收件码)|(?:没有|缺少).{0,20}(?:参考号|订单号).{0,16}(?:不能|不给|不可)|(?:核对|验证|核实).{0,12}(?:后|才能).{0,12}(?:给码|取件码|收件码)', owner_instruction))
    policy = ('verify_reference' if (code and reference) else 'owner_authorized_release' if (release and not deny) else 'never')
    result={'source':'hermes_owner','owner_approved':True,'kind':'parcel_pickup',
        'expires_at':expiry.isoformat(),'public_message':phrase,
        'code_policy':policy}
    if code is not None:
        result['pickup_code']=code
    if policy=='verify_reference':
        result['verification_reference']=reference
    return result


def compile_owner_pickup_text(owner_instruction, *, authenticated_owner=False,
                              timezone='Asia/Shanghai', now=None):
    '''Deterministically extract only a narrow owner-approved parcel pickup.'''
    if not authenticated_owner:
        raise IntakeError('verified owner channel required')
    if not isinstance(owner_instruction,str) or len(owner_instruction)>700:
        raise IntakeError('invalid owner instruction')
    # Never let a model fabricate a sentence or code; capture source substrings.
    phrases=[
        r'(?:快递|包裹)(?:已经|已)?放在(?:家)?门口',
        r'(?:快递|包裹)(?:已经|已)?在(?:家)?门口',
        r'(?:快递|包裹)(?:已经|已)?放在物业'
    ]
    phrase=None
    for expr in phrases:
        match=re.search(expr,owner_instruction)
        if match:
            phrase=match.group(0);break
    if not phrase:
        raise IntakeError('unsupported pickup location phrase; do not guess')
    match=re.search(r'(?:取件码|收件码|提货码)[是为:：\s]*([A-Za-z0-9]{3,12})',owner_instruction)
    proposed={'kind':'pickup','public_message':phrase}
    if match:
        proposed['pickup_code']=match.group(1)
    return compile_pickup(owner_instruction,proposed,
                          authenticated_owner=True,timezone=timezone,now=now)
