"""Loopback-only AudioSocket relay. No recording, raw caller data or identifiers in logs.
A live caller returns to the dialplan on explicit zero, backend termination or relay fault.
The dialplan, not this relay, owns actual human dialing and channel state.
"""
import asyncio
import logging
import os
import struct
import socket
from dtmf_inband import DetectZero

LOG=logging.getLogger("qdc.relay")
HANGUP=b"\x00\x00\x00"
MAX_FRAME=8192
MAX_CALL_SECONDS=180
CONNECT_TIMEOUT=2
IO_TIMEOUT=5
IDLE_TIMEOUT=20
FIRST_REPLY_TIMEOUT=16
VOICE_THRESHOLD=420

async def packet(reader):
    head=await reader.readexactly(3)
    n=struct.unpack("!H",head[1:])[0]
    if n>MAX_FRAME:
        raise ValueError("oversize frame")
    body=await reader.readexactly(n)
    kind=head[0]
    if kind==0 and n!=0:
        raise ValueError("invalid termination frame")
    if kind==1 and n!=16:
        raise ValueError("invalid UUID frame")
    if kind==3 and (n!=1 or not (ord("0")<=body[0]<=ord("9") or body in (b"*",b"#",b"A",b"B",b"C",b"D"))):
        raise ValueError("invalid DTMF frame")
    if kind==16 and (n==0 or n%2):
        raise ValueError("invalid PCM frame")
    if kind not in (0,1,3,16):
        raise ValueError("unsupported frame type")
    return kind,body,head+body

def voiced(pcm):
    samples=struct.iter_unpack('<h',pcm)
    return sum(abs(n[0]) for n in samples) / (len(pcm)//2) > VOICE_THRESHOLD

async def send(writer,frame):
    writer.write(frame)
    await asyncio.wait_for(writer.drain(),IO_TIMEOUT)

async def close(writer):
    if writer is not None:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(),1)
        except (OSError,asyncio.TimeoutError):
            pass

async def relay(caller_r,caller_w,backend_port):
    backend_w=None
    tasks=[]
    reason="relay_fault"
    caller_done=False
    tone=DetectZero()
    pending=b""
    loop=asyncio.get_running_loop()
    last_input=loop.time()
    last_voice=None
    last_reply=None
    try:
        kind,body,first=await asyncio.wait_for(packet(caller_r),IO_TIMEOUT)
        if kind!=1:
            raise ValueError("expected initial UUID")
        backend_r,backend_w=await asyncio.wait_for(
            asyncio.open_connection("localhost",backend_port,family=socket.AF_INET),CONNECT_TIMEOUT)
        await send(backend_w,first)

        async def upstream():
            nonlocal pending,last_input,last_voice
            while True:
                kind,body,frame=await packet(caller_r)
                if kind==0:
                    return "caller_end"
                if kind==1:
                    raise ValueError("repeated UUID")
                if kind==3 and body==b"0":
                    return "dtmf_zero"
                if kind==16:
                    last_input=loop.time()
                    if voiced(body):
                        last_voice=last_input
                    pending+=body
                    while len(pending)>=320:
                        sample,pending=pending[:320],pending[320:]
                        if tone.feed(sample):
                            return "dtmf_zero_inband"
                await send(backend_w,frame)

        async def downstream():
            nonlocal last_reply
            while True:
                kind,body,frame=await packet(backend_r)
                if kind==0:
                    return "backend_end"
                if kind!=16:
                    # Never trust a cloud/backend control frame as an explicit caller request.
                    raise ValueError("unexpected backend control")
                if voiced(body):
                    last_reply=loop.time()
                await send(caller_w,frame)

        async def watchdog():
            while True:
                await asyncio.sleep(0.25)
                now=loop.time()
                if now-last_input>IDLE_TIMEOUT:
                    return "idle_timeout"
                if last_voice is not None and now-last_voice>FIRST_REPLY_TIMEOUT and (last_reply is None or last_reply<last_voice):
                    return "no_voice_reply"

        tasks=[asyncio.create_task(upstream()),asyncio.create_task(downstream()),asyncio.create_task(watchdog())]
        done,_=await asyncio.wait(tasks,timeout=MAX_CALL_SECONDS,return_when=asyncio.FIRST_COMPLETED)
        if not done:
            reason="call_timeout"
        elif tasks[0] in done:
            try:
                reason=tasks[0].result()
            except (asyncio.IncompleteReadError,ConnectionError):
                reason="caller_end"
        else:
            task=tasks[1] if tasks[1] in done else tasks[2]
            reason=task.result()
        caller_done=reason=="caller_end"
    except (OSError,ValueError,asyncio.TimeoutError,asyncio.IncompleteReadError):
        reason="relay_fault"
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if not caller_done:
            try:
                await send(caller_w,HANGUP)
            except (OSError,asyncio.TimeoutError):
                pass
        await close(backend_w)
        await close(caller_w)
        LOG.info("relay_end reason=%s",reason)

async def main():
    logging.basicConfig(level=logging.INFO)
    port=int(os.getenv("QDC_RELAY_PORT","19036"))
    backend=int(os.getenv("QDC_QWEN_PORT","5004"))
    async with await asyncio.start_server(lambda r,w:relay(r,w,backend),"localhost",port,family=socket.AF_INET) as server:
        await server.serve_forever()

if __name__=="__main__":
    asyncio.run(main())
