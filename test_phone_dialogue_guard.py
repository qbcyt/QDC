import unittest
from phone_dialogue_guard import repeat_reply

class DialogueGuardTests(unittest.TestCase):
 def test_same_question_avoids_duplicate_model_call(self):
  self.assertEqual(repeat_reply('快递放哪里？','包裹放在门口','owner_approved_task','快递放哪里'), '包裹放在门口')
 def test_changed_question_needs_fresh_response(self):
  self.assertIsNone(repeat_reply('快递放哪里？','包裹放在门口','owner_approved_task','取件码是多少'))
 def test_transient_failure_not_replayed(self):
  self.assertIsNone(repeat_reply('快递在哪？','模型暂不可用','llm_unavailable','快递在哪'))
 def test_short_fillers_not_replayed(self):
  self.assertIsNone(repeat_reply('好','好的','owner_approved_task','好'))
if __name__=='__main__':unittest.main()
