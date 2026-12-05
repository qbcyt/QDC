"""Owner-authorized, deterministic doorstep responses for courier calls.

No personal records, addresses or pickup codes are accessed here.
A generic "courier" introduction alone is not treated as delivery or pickup.
"""
import re

DELIVERY='麻烦放在门口就可以了，谢谢。'
TAKEOUT='外卖放在门口就行，谢谢。'
PICKUP='要寄的快递在门口，麻烦直接取走，谢谢。'
CLARIFY='您好，是送件还是上门取件呢？'

CODE=re.compile(r'取件码|收件码|提货码|验证码|七键码|七千码|七件码|取键码|取签码|码是多少|报.{0,3}码')
EXCLUDE=re.compile(r'不是快递|不送快递|不用送|取消|投诉|售后|退款|拒收|退钱|失联|诈骗|赔偿|签收了|取走了|已取件|已经拿走|已经取走|已取走|取走了|改地址|改派|改时间|没有送|没送|不在门口|不要放')
PICKUP_RE=re.compile(
    r'上门(?:取件|揽收|取货|收件)|(?:来|去|要|需要|准备|今天)(?:取件(?!码)|寄件|揽收)|'
    r'快递(?:取件(?!码)|揽收)|(?:寄|退)(?:快递|件|货)|'
    r'(?:来|去|我要|我来|准备|需要)取(?:快递|包裹|货)|'
    
    r'(?:来|去)拿(?:快递|包裹|货)|'
    r'快递员(?:来|要)取|物流(?:来|要)取'
)
TAKEOUT_RE=re.compile(r'外卖|送餐|骑手|美团|饿了么|送饭|餐配送')
DELIVERY_RE=re.compile(
    r'送(?:快递|件|货|包裹)|派(?:送|件)|(?:快递|包裹)(?:到了|到啦|送达|送到|来送)|'
    r'(?:送货|配送)(?:员|到了|送到|上门|来电)?|'
    r'(?:快递|包裹|货物)(?:放哪|放哪里|放在哪|送哪|送哪里|送到哪)|'
    r'(?:给您|给你|为您)(?:送货|送件|送快递|送包裹)|'
    r'(?:你|您)(?:的)?(?:快递|包裹)(?:到|来了)'
)
AMBIGUOUS_RE=re.compile(
    r'^(?:喂|你好|您好|请问|哦|哎|啊)*(?:我(?:是|这边是)|这里是)?'
    r'(?:淘宝|京东|顺丰|韵达|中通|圆通|极兔|邮政)?'
    r'(?:快递|快递员|物流|物流来电|送货员)'
    r'(?:您好|你好|啊|哦|吗|呢)?$'
)

def route(transcript, *, previous=None):
    if not isinstance(transcript,str) or len(transcript)>160:
        return None
    compact=re.sub(r'[\s，。！？、：:；;,.!?]+','',transcript)
    if not compact or EXCLUDE.search(compact):
        return None

    # No shortcut on a code request: use the approved per-task rules instead.
    # A courier explicitly delivering a package cannot extract an outgoing code.
    code=bool(CODE.search(compact))
    pickup=bool(PICKUP_RE.search(compact))
    takeout=bool(TAKEOUT_RE.search(compact))
    delivery=bool(DELIVERY_RE.search(compact))

    if code:
        if pickup or (not takeout and not delivery):
            return None
        return {'route':'doorstep_delivery','kind':'delivery','reply':TAKEOUT if takeout else DELIVERY}
    if pickup:
        return {'route':'doorstep_pickup','kind':'pickup','reply':PICKUP}
    if takeout:
        return {'route':'doorstep_takeout','kind':'takeout','reply':TAKEOUT}
    if delivery:
        return {'route':'doorstep_delivery','kind':'delivery','reply':DELIVERY}
    if AMBIGUOUS_RE.fullmatch(compact):
        return {'route':'doorstep_clarify','kind':'ambiguous','reply':CLARIFY}

    # A short follow-up after a clear delivery intent.
    if previous in ('delivery','takeout') and re.fullmatch(
        r'(?:那|这|现在)?(?:放哪|放哪里|放在哪|送哪|放哪里好|送哪儿|怎么放|可以放门口吗|放门口可以吗)',compact):
        return {'route':'doorstep_takeout' if previous=='takeout' else 'doorstep_delivery',
                'kind':previous,'reply':TAKEOUT if previous=='takeout' else DELIVERY}
    if previous=='pickup' and re.fullmatch(r'(?:那|现在)?(?:快递在哪|包裹在哪|在哪里|在哪儿|放哪了)',compact):
        return {'route':'doorstep_pickup','kind':'pickup','reply':PICKUP}
    return None
