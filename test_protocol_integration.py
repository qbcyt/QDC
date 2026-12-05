import asyncio
import base64
import json
import os
import struct
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from websockets.asyncio.server import serve
import voice_bridge
import contact_gate

class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_roundtrip_against_simulated_provider(self):
        received=[]
        async def provider(ws):
            await ws.send(json.dumps({"type":"session.created"}))
            update=json.loads(await ws.recv())
            received.append(update["type"])
            await ws.send(json.dumps({"type":"session.updated"}))
            audio=json.loads(await ws.recv())
            received.append(audio["type"])
            pcm=base64.b64decode(audio["audio"])
            self.assertGreaterEqual(len(pcm),600)
            await ws.send(json.dumps({"type":"response.audio.delta","delta":base64.b64encode(b"\x01\x00"*600).decode()}))
            await ws.wait_closed()
        async with serve(provider,"localhost",0,family=2) as mock:
            port=mock.sockets[0].getsockname()[1]
            with patch.object(voice_bridge.config,"endpoint",return_value=f"ws://localhost:{port}"), patch.object(voice_bridge.config,"credential",return_value="synthetic"), patch.object(voice_bridge.config,"greeting",return_value=b""):
                async with await asyncio.start_server(voice_bridge.handle_client,"localhost",0,family=2) as server:
                    reader,writer=await asyncio.open_connection("localhost",server.sockets[0].getsockname()[1],family=2)
                    try:
                        writer.write(voice_bridge.msg(1,uuid.uuid4().bytes)+voice_bridge.msg(16,b"\x01\x00"*160))
                        await writer.drain()
                        kind,data=await asyncio.wait_for(voice_bridge.receive_frame(reader),5)
                        self.assertEqual((kind,len(data)),(16,320))
                        self.assertNotEqual(data,b"\x00"*320)
                        writer.write(voice_bridge.msg(0))
                        await writer.drain()
                        await asyncio.wait_for(reader.read(),5)
                    finally:
                        writer.close()
                        await writer.wait_closed()
        self.assertEqual(received,["session.update","input_audio_buffer.append"])

    async def test_oversized_frame_rejected(self):
        reader=asyncio.StreamReader()
        reader.feed_data(bytes([16])+struct.pack("!H",8193))
        with self.assertRaises(ValueError):
            await voice_bridge.receive_frame(reader)

    async def test_fastagi_wire_protocol(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"contacts"
            path.write_text("1234567\n")
            path.chmod(0o600)
            with patch.dict(os.environ,{"QDC_CONTACTS_FILE":str(path)}):
                with contact_gate.Server(("localhost",0),contact_gate.Handler) as server:
                    thread=threading.Thread(target=server.serve_forever,daemon=True)
                    thread.start()
                    try:
                        reader,writer=await asyncio.open_connection("localhost",server.server_address[1],family=2)
                        try:
                            writer.write(b"agi_callerid: 1234567\n\n")
                            await writer.drain()
                            self.assertEqual(await asyncio.wait_for(reader.readline(),3),b"SET VARIABLE QDC_CONTACT_HUMAN 1\n")
                            writer.write(b"200 result=1\n")
                            await writer.drain()
                        finally:
                            writer.close()
                            await writer.wait_closed()
                    finally:
                        server.shutdown()
                        thread.join()
