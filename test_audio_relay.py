import asyncio
import unittest
import uuid
from unittest.mock import patch
from dtmf_inband import synthetic_digit
from audio_relay import relay, packet, HANGUP, voiced
from voice_bridge import msg

class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def scenario(self, mode):
        backend_closed=asyncio.Event()
        backend_seen=[]
        async def provider(r,w):
            try:
                kind,_,_=await packet(r)
                backend_seen.append(kind)
                if mode=="backend_end":
                    w.write(HANGUP)
                    await w.drain()
                elif mode=="backend_control":
                    w.write(msg(3,b"0"))
                    await w.drain()
                elif mode=="roundtrip":
                    kind,body,frame=await packet(r)
                    backend_seen.append(kind)
                    w.write(frame)
                    await w.drain()
                await r.read()
            finally:
                w.close()
                await w.wait_closed()
                backend_closed.set()
        async with await asyncio.start_server(provider,"localhost",0,family=2) as backend:
            port=backend.sockets[0].getsockname()[1]
            async with await asyncio.start_server(lambda r,w:relay(r,w,port),"localhost",0,family=2) as gate:
                r,w=await asyncio.open_connection("localhost",gate.sockets[0].getsockname()[1],family=2)
                try:
                    w.write(msg(1,uuid.uuid4().bytes))
                    if mode=="digit":
                        w.write(msg(3,b"0"))
                    elif mode=="inband":
                        pcm=synthetic_digit(941,1336)
                        for offset in range(0,len(pcm),320):
                            w.write(msg(16,pcm[offset:offset+320]))
                    elif mode=="roundtrip":
                        w.write(msg(16,b"\x01\x00"*160))
                    await w.drain()
                    if mode=="roundtrip":
                        self.assertEqual((await asyncio.wait_for(packet(r),3))[:2],(16,b"\x01\x00"*160))
                        w.write(HANGUP)
                        await w.drain()
                        self.assertEqual(await asyncio.wait_for(r.read(),3),b"")
                    else:
                        self.assertEqual(await asyncio.wait_for(r.readexactly(3),3),HANGUP)
                        self.assertEqual(await asyncio.wait_for(r.read(),3),b"")
                finally:
                    w.close()
                    await w.wait_closed()
                await asyncio.wait_for(backend_closed.wait(),3)
        self.assertEqual(backend_seen[0],1)
    async def test_explicit_zero(self):
        await self.scenario("digit")
    async def test_inband_zero(self):
        await self.scenario("inband")
    async def test_backend_end(self):
        await self.scenario("backend_end")
    async def test_backend_control_is_not_caller_intent(self):
        await self.scenario("backend_control")
    async def test_roundtrip_and_caller_hangup(self):
        await self.scenario("roundtrip")
    async def test_silence_not_voice(self):
        self.assertFalse(voiced(bytes(320)))
        self.assertTrue(voiced(synthetic_digit(941,1336,0.02)))
    async def test_backend_unavailable(self):
        async with await asyncio.start_server(lambda r,w:relay(r,w,0),"localhost",0,family=2) as gate:
            r,w=await asyncio.open_connection("localhost",gate.sockets[0].getsockname()[1],family=2)
            try:
                w.write(msg(1,uuid.uuid4().bytes))
                await w.drain()
                self.assertEqual(await asyncio.wait_for(r.readexactly(3),3),HANGUP)
            finally:
                w.close()
                await w.wait_closed()
