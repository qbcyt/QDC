"""Small per-call dialogue de-duplication guard. No persistent personal data."""
import re

NONREPLAY={'llm_unavailable','error_safe','db_unavailable','local_cloud_failed','local_no_cloud_credentials'}

def normalize(text):
    return re.sub(r'[\W_]+','',str(text or ''),flags=re.UNICODE).casefold()

def repeat_reply(last_text,last_reply,last_route,new_text):
    a,b=normalize(last_text),normalize(new_text)
    if not a or len(a)<3 or len(a)>150 or a!=b:
        return None
    if last_route in NONREPLAY or not isinstance(last_reply,str):
        return None
    if not 2<=len(last_reply)<=180:
        return None
    return last_reply
