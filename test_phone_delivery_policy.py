import unittest
from phone_delivery_policy import route,DELIVERY,TAKEOUT,PICKUP,CLARIFY

class DoorstepPolicyTests(unittest.TestCase):
    def assert_case(self,utterance,expected_kind,expected_reply):
        r=route(utterance)
        self.assertIsNotNone(r,utterance)
        self.assertEqual(r['kind'],expected_kind)
        self.assertEqual(r['reply'],expected_reply)

    def test_parcel_delivery(self):
        for text in ('您好我是来送快递的','给您送快递','您好，快递到了','送件的，请问放哪儿',
                     '包裹送到哪里','派件，到了','您的快递来了'):
            self.assert_case(text,'delivery',DELIVERY)

    def test_takeout_delivery(self):
        for text in ('外卖','您好，我是外卖骑手','外卖送到了，请问放哪里',
                     '美团外卖','饿了么配送','给你送餐'):
            self.assert_case(text,'takeout',TAKEOUT)

    def test_courier_pickup(self):
        for text in ('我是快递员，上门取件','快递来取件','我要寄件',
                     '上门揽收','快递员来取包裹','来拿包裹','我来取快递'):
            self.assert_case(text,'pickup',PICKUP)

    def test_ambiguous_courier(self):
        for text in ('快递','我是快递员','淘宝物流来电','你好，顺丰快递员'):
            self.assert_case(text,'ambiguous',CLARIFY)

    def test_code_requires_existing_owner_task(self):
        for text in ('取件码是多少','快递员上门取件，请问取件码是多少','七键码多少','我要寄件，收件码多少'):
            self.assertIsNone(route(text),text)

    def test_no_personal_or_uncertain_topics(self):
        for text in ('我是银行贷款中心','我想投诉快递','外卖退款订单','我不送快递',
                     '您家在哪','你家门禁密码','快递改派地址','外卖签收了',
                     '我已经取走包裹','快递没有送','快递不要放在门口'):
            self.assertIsNone(route(text),text)

    def test_explicit_delivery_with_code_does_not_release_outgoing_code(self):
        for text in ('送快递，取件码多少','外卖骑手，收件码多少'):
            r=route(text)
            self.assertIsNotNone(r)
            self.assertNotIn('码是',r['reply'])

    def test_context_followup_only_after_known_kind(self):
        self.assertEqual(route('放哪里',previous='delivery')['reply'],DELIVERY)
        self.assertEqual(route('放哪',previous='takeout')['reply'],TAKEOUT)
        self.assertEqual(route('包裹在哪',previous='pickup')['reply'],PICKUP)
        self.assertIsNone(route('放哪'))
        self.assertIsNone(route('放哪',previous='ambiguous'))

    def test_untrusted_large_text_or_non_string(self):
        self.assertIsNone(route('送快递'*55))
        self.assertIsNone(route(None))
        self.assertIsNone(route({'utterance':'送快递'}))

