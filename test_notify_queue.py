import os
from pathlib import Path
import tempfile
import unittest
import uuid
import notify_queue as q

CFG={"bark":{"push_url":"https://example.invalid/push"},
     "telegram":{"bot_token":"synthetic:token","chat_id":"1"}}

class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.root.chmod(0o700)
        self.cm=q.database(self.root)
        self.c=self.cm.__enter__()
    def tearDown(self):
        self.cm.__exit__(None,None,None)
        self.temp.cleanup()
    def test_dedup_and_fixed_event(self):
        eid=str(uuid.uuid4())
        self.assertEqual(q.enqueue(self.c,CFG,"missed_call",eid,now=100),(eid,True))
        self.assertEqual(q.enqueue(self.c,CFG,"missed_call",eid,now=100),(eid,False))
        self.assertEqual(q.status(self.c)["pending"],2)
        with self.assertRaises(ValueError):
            q.enqueue(self.c,CFG,"sms_received",eid,now=100)
        with self.assertRaises(ValueError):
            q.enqueue(self.c,CFG,"arbitrary content",now=100)
        with self.assertRaises(ValueError):
            q.enqueue(self.c,CFG,"missed_call","not-a-uuid",now=100)
    def test_partial_success_retries_only_failed_channel(self):
        q.enqueue(self.c,CFG,"sms_received",now=100)
        seen=[]
        def send(cfg,event):
            channel=next(iter(cfg))
            seen.append((channel,event))
            return {channel:channel=="bark"}
        self.assertEqual(q.process(self.c,CFG,send,100),{"sent":1,"retry":1,"failed":0})
        self.assertEqual(q.process(self.c,CFG,send,101),{"sent":0,"retry":0,"failed":0})
        self.assertEqual(q.process(self.c,CFG,lambda c,e:{next(iter(c)):True},130)["sent"],1)
        self.assertEqual(q.status(self.c),{"pending":0,"sent":2,"failed":0})
        self.assertEqual(len(seen),2)
    def test_bounded_retry(self):
        cfg={"bark":CFG["bark"]}
        q.enqueue(self.c,cfg,"service_unavailable",now=100)
        now=100
        for i in range(q.MAX_ATTEMPTS):
            q.process(self.c,cfg,lambda c,e:{"bark":False},now)
            now+=30*2**i
        self.assertEqual(q.status(self.c)["failed"],1)
        self.assertEqual(q.process(self.c,cfg,lambda c,e:{"bark":True},now)["sent"],0)
    def test_removed_destination_not_sent(self):
        q.enqueue(self.c,CFG,"service_recovered",now=100)
        result=q.process(self.c,{"bark":CFG["bark"]},lambda c,e:{"bark":True},100)
        self.assertEqual(result,{"sent":1,"retry":0,"failed":1})
    def test_permissions_and_lock(self):
        self.assertEqual((self.root/"outbox.sqlite3").stat().st_mode & 0o777,0o600)
        with q.worker_lock(self.root):
            with self.assertRaises(BlockingIOError):
                with q.worker_lock(self.root):pass
        self.root.chmod(0o755)
        with self.assertRaises(PermissionError):q.checked_dir(self.root)
        self.root.chmod(0o700)
    def test_retention(self):
        q.enqueue(self.c,CFG,"missed_call",now=100)
        q.process(self.c,CFG,lambda c,e:{next(iter(c)):True},100)
        q.enqueue(self.c,CFG,"sms_received",now=101+q.RETENTION_SECONDS)
        self.assertEqual(q.status(self.c),{"pending":2,"sent":0,"failed":0})
