"""Portable adaptation of QDC AudioSocket/Qwen bridge; experimental."""
import asyncio
import audioop
import base64
import json
import logging
import os
import pathlib
import signal
import struct
import sys
import time
import uuid
from collections import deque

ROOT=pathlib.Path(__file__).resolve().parent
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
import voice_config as config
from human_transfer_intent import wants_transfer


def spoken_handoff(event):
    return (os.getenv("QDC_SPOKEN_HANDOFF") == "1"
            and event.get("type") == "conversation.item.input_audio_transcription.completed"
            and wants_transfer(event.get("transcript")))

import voice_policy as agent_client

LOG=logging.getLogger('qdc-qwen-9004')
PORT=int(os.getenv('QDC_QWEN_PORT','5004'))
BIND='localhost'
MAX_FRAME=8192
PCM_PACKET=320 # 20 ms, 8 kHz mono PCM16LE

PROMPT=(
 '你正在为机主接听私人电话，默认使用自然的中国大陆普通话，口语简短，每次尽量一两句。'
 '只回答来电者的问题，不要冒充真人，不询问贵姓；被问及身份时如实回答。'
 '快递、外卖和取件必须核对业务规则，未匹配时不得提供投递位置。'
 '遇到复杂事项或要求人工时，请说明试验系统无法保证转接，建议另行联系机主。'
 '不要索要验证码、银行信息或密码，也不要泄露任何没有被允许披露的私人信息。'
 '不确定就说不知道，不要编造。不要机械地反复说“我已记录”。'
 '有人要求留言时说明此试验系统没有通知功能，不承诺代为转达。'
)

PROMPT+=(
 '业务类问题先调用 qdc_phone_policy 工具，使用来电者的原话作为 transcript。'
 '当工具返回 matched，只按工具的 reply 回答，不要自行改变业务结果。'
 '工具不可用或没有匹配时，不要猜测，不承诺人工转接。'
 '任何通知、记录或转接均不得未经实际成功回执就宣称成功。'
)


def msg(tp,body=b''):
    if len(body)>MAX_FRAME:raise ValueError('AudioSocket payload too large')
    return bytes([tp])+struct.pack('!H',len(body))+body


async def receive_frame(reader):
    h=await reader.readexactly(3)
    count=struct.unpack('!H',h[1:])[0]
    if count>MAX_FRAME:raise ValueError('oversized AudioSocket frame')
    return h[0],await reader.readexactly(count)


class Call:
    def __init__(self,reader,writer):
        self.reader,self.writer=reader,writer
        self.ready=asyncio.Event()
        self.closed=False
        self.started=time.monotonic()
        self.session_id='unknown'
        self.output=asyncio.Queue(maxsize=200)
        self.generation=0
        self.playback_partial=b''
        self.input_rate_state=None
        self.output_rate_state=None
        self.odd_output=b''
        self.response_active=False
        self.tool_pending={}
        self.tool_count=0
        self.previous_delivery_kind=None
        self.expected_policy_reply=None
        self.spoken_text_parts=[]
        self.last_speech_stopped=None
        self.first_response=False
        self.task_list=[]
        self.ws=None
        self.greeting=config.greeting()
        if len(self.greeting)%PCM_PACKET:raise ValueError('greeting frame alignment')
        if len(self.greeting)>PCM_PACKET*150:raise ValueError('greeting too long')

    async def clear_output(self):
        self.generation+=1
        self.playback_partial=b''
        self.odd_output=b''
        self.output_rate_state=None
        while not self.output.empty():
            try:self.output.get_nowait()
            except asyncio.QueueEmpty:break

    async def play(self):
        # Keep AudioSocket packets in 20 ms paced order. Drop stale packets on interruption.
        for offset in range(0,len(self.greeting),PCM_PACKET):
            await self.output.put((self.generation,self.greeting[offset:offset+PCM_PACKET]))
        while not self.closed:
            gen,packet=await self.output.get()
            if gen!=self.generation:continue
            self.writer.write(msg(0x10,packet))
            await self.writer.drain()
            await asyncio.sleep(0.020)

    async def audio_in(self):
        await asyncio.wait_for(self.ready.wait(),timeout=10)
        while not self.closed:
            tp,body=await receive_frame(self.reader)
            if tp==0x01 and len(body)==16:
                try:self.session_id=str(uuid.UUID(bytes=body))[:8]
                except ValueError:pass
            elif tp==0x03 and body==b'0':
                # Proxy owns DTMF, marker creation and Groundwire transfer.
                return
            elif tp==0x00:
                return
            elif tp==0x10:
                if len(body)%2:raise ValueError('invalid PCM16 input')
                converted,self.input_rate_state=audioop.ratecv(body,2,1,8000,16000,self.input_rate_state)
                if converted:
                    await self.ws.send(json.dumps({'type':'input_audio_buffer.append',
                         'audio':base64.b64encode(converted).decode('ascii')}))

    async def audio_out(self):
        async for raw in self.ws:
            data=json.loads(raw)
            tp=data.get('type')
            if spoken_handoff(data):
                LOG.info('caller_requested_handoff')
                return
            if tp=='session.updated':
                self.ready.set()
                LOG.info('session_ready t_s=%.3f',time.monotonic()-self.started)
            elif tp=='input_audio_buffer.speech_stopped':
                self.last_speech_stopped=time.monotonic()
            elif tp=='input_audio_buffer.speech_started':
                # Barge in: discard queued audio, and cancel only an active response.
                await self.clear_output()
                if self.response_active:
                    await self.ws.send(json.dumps({'type':'response.cancel'}))
                    self.response_active=False
            elif tp=='response.created':
                self.response_active=True
            elif tp=='response.function_call_arguments.done':
                cid=data.get('call_id')
                if isinstance(cid,str) and 1<=len(cid)<=128 and len(self.tool_pending)<3:
                    self.tool_pending[cid]=(data.get('name'),data.get('arguments'))
            elif tp=='response.audio_transcript.delta':
                if self.expected_policy_reply and len(self.spoken_text_parts)<100:
                    self.spoken_text_parts.append(str(data.get('delta',''))[:100])
            elif tp=='response.done':
                self.response_active=False
                if self.expected_policy_reply is not None and not self.tool_pending:
                    spoken=''.join(self.spoken_text_parts)
                    normalize=lambda x:''.join(c for c in x if c.isalnum())
                    aligned=bool(spoken) and normalize(self.expected_policy_reply)==normalize(spoken)
                    LOG.info('agent_reply_alignment transcript_available=%s exact=%s',bool(spoken),aligned)
                    self.expected_policy_reply=None
                    self.spoken_text_parts.clear()
                if self.tool_pending:
                    pending=list(self.tool_pending.items())[:3]
                    self.tool_pending.clear()
                    for cid,(name,arguments) in pending:
                        self.tool_count+=1
                        started=time.monotonic()
                        if self.tool_count<=15:
                            result=await agent_client.dispatch(name,arguments,self.previous_delivery_kind)
                        else:
                            result={'status':'unavailable','route':'tool_limit','reply':None}
                        if result.get('route') == 'owner_transfer':
                            LOG.info('owner_rule_transfer_requested')
                            return
                        if result.get('status')=='matched' and result.get('kind') in ('delivery','takeout','pickup'):
                            self.previous_delivery_kind=result['kind']
                        self.expected_policy_reply=result.get('reply') if result.get('status')=='matched' else None
                        self.spoken_text_parts.clear()
                        LOG.info('agent_tool status=%s route=%s elapsed_s=%.3f',
                            str(result.get('status','unknown'))[:30],
                            str(result.get('route','unknown'))[:50],time.monotonic()-started)
                        await self.ws.send(json.dumps({'type':'conversation.item.create',
                             'item':{'type':'function_call_output','call_id':cid,
                                     'output':json.dumps(result,ensure_ascii=False)}},ensure_ascii=False))
                    await self.ws.send(json.dumps({'type':'response.create',
                         'response':{'modalities':['text','audio']}}))
            elif tp=='response.audio.delta':
                coded=data.get('delta','')
                if not coded:continue
                chunk=base64.b64decode(coded,validate=True)
                pcm=self.odd_output+chunk
                self.odd_output=b''
                if len(pcm)%2:
                    self.odd_output=pcm[-1:];pcm=pcm[:-1]
                if not pcm:continue
                resampled,self.output_rate_state=audioop.ratecv(pcm,2,1,24000,8000,self.output_rate_state)
                if not resampled:continue
                self.playback_partial+=resampled
                if not self.first_response:
                    self.first_response=True
                    lat=None if self.last_speech_stopped is None else round(time.monotonic()-self.last_speech_stopped,3)
                    LOG.info('first_response_audio vad_to_packet_s=%s',lat)
                while len(self.playback_partial)>=PCM_PACKET:
                    pkt,self.playback_partial=self.playback_partial[:PCM_PACKET],self.playback_partial[PCM_PACKET:]
                    await self.output.put((self.generation,pkt))
            elif tp=='error':
                err=data.get('error') or {}
                LOG.error('provider_error')
                raise RuntimeError('qwen_session_error')

    async def run(self):
        peer=self.writer.get_extra_info('peername')
        if not peer or not __import__('ipaddress').ip_address(peer[0]).is_loopback:
            self.writer.close();await self.writer.wait_closed();return
        LOG.info('call_start')
        try:
            async with connect(config.endpoint(),additional_headers={'Authorization':'Bearer '+config.credential()},
                               open_timeout=8,close_timeout=2,max_size=16*1024*1024,
                               ping_interval=15,ping_timeout=12) as ws:
                self.ws=ws
                first=json.loads(await asyncio.wait_for(ws.recv(),timeout=8))
                if first.get('type')!='session.created':raise RuntimeError('unexpected_qwen_handshake')
                await ws.send(json.dumps({'type':'session.update','session':{
                    'modalities':['text','audio'],
                    'audio':{'input':{'format':{'type':'pcm','sample_rate':16000}},
                             'output':{'voice':os.getenv('QDC_VOICE','Cindy')}},
                    'turn_detection':{'type':'server_vad','silence_duration_ms':650,'threshold':0.5},
                    'instructions':PROMPT,
                    'temperature':0.2,
                    'tools':agent_client.TOOLS,
                    'enable_search':False
                }},ensure_ascii=False))
                self.task_list=[asyncio.create_task(self.play()),
                                asyncio.create_task(self.audio_in()),
                                asyncio.create_task(self.audio_out())]
                finished,remaining=await asyncio.wait(self.task_list,return_when=asyncio.FIRST_COMPLETED)
                for task in finished:
                    if task.exception():raise task.exception()
                for task in remaining:task.cancel()
                await asyncio.gather(*remaining,return_exceptions=True)
        except (ConnectionClosed,asyncio.IncompleteReadError,ConnectionResetError):
            LOG.info('call_ended_transport')
        except Exception as exc:
            LOG.error('call_failed type=%s',type(exc).__name__)
        finally:
            self.closed=True
            for task in self.task_list:task.cancel()
            await asyncio.gather(*self.task_list,return_exceptions=True)
            self.writer.close()
            try:await self.writer.wait_closed()
            except OSError:pass
            LOG.info('call_closed')


async def handle_client(reader,writer):
    try:
        await Call(reader,writer).run()
    except Exception:
        LOG.error('client_setup_failed')
        writer.close()
        try: await writer.wait_closed()
        except OSError: pass


async def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    # Validate config before accepting any calls, without printing credential.
    config.endpoint()
    if not config.credential():raise RuntimeError('no API key configured')
    config.greeting()
    server=await asyncio.start_server(handle_client,BIND,PORT)
    LOG.info('qwen_9004_backend_ready port=%d',PORT)
    async with server:await server.serve_forever()

if __name__=='__main__':asyncio.run(main())
