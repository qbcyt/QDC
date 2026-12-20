"""QDC SIPIS relay adapted from the single-handset production bridge."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import re
import select
import socket
import sqlite3
import stat
import struct
import tempfile
import threading
import time

import sipis_config
from qdc_private import atomic_json, private_directory, read_private


CONFIG = None
LOG = logging.getLogger("qdc-sipis")
LOG_TIMES = {}
LOG_LOCK = threading.Lock()


def log_event(event):
    """Log fixed event codes only. SIP messages and runtime values stay private."""
    now = time.monotonic()
    with LOG_LOCK:
        if now - LOG_TIMES.get(event, -60) < 10:
            return
        LOG_TIMES[event] = now
    LOG.info("%s", event)


def peer_allowed(addr, networks):
    try:
        return any(ipaddress.ip_address(addr[0]) in net for net in networks)
    except (ValueError, TypeError, IndexError):
        return False


def configure(config, state_dir):
    global CONFIG, ALT6, V6_LISTEN, V4_LISTEN, ASTERISK, LAN_IP, LOCAL_CONTACT
    global STATE_FILE, REGISTER_ORDER_FILE, BRIDGE_V4_STATE, MESSAGE_DB
    global MESSAGE_ADMISSION_GUARD, BRIDGE_STUN_ACTIVE
    global BRIDGE_STUN_BACKUP, BRIDGE_STUN_OBSERVE
    BRIDGE_STUN_BACKUP = ({"name": "backup", "addr": config.stun_backup, "publish": False}
                          if config.stun_backup else None)
    BRIDGE_STUN_OBSERVE = [BRIDGE_STUN_BACKUP] if BRIDGE_STUN_BACKUP else []
    CONFIG = config
    V4_LISTEN, V6_LISTEN, ASTERISK = config.listen_v4, config.listen_v6, config.asterisk
    LAN_IP, ALT6 = V4_LISTEN[0], V6_LISTEN[0]
    LOCAL_CONTACT = f"{LAN_IP}:{V4_LISTEN[1]}"
    STATE_FILE = str(state_dir / "binding.json")
    REGISTER_ORDER_FILE = str(state_dir / "register-order.json")
    BRIDGE_V4_STATE = str(state_dir / "stun-mapping.json")
    MESSAGE_DB = str(state_dir / "message-queue.sqlite3")
    MESSAGE_ADMISSION_GUARD = str(state_dir / "message-admission-disabled")
    BRIDGE_STUN_ACTIVE = {"name": "active", "addr": config.stun, "publish": True}


STUN_COOKIE=0x2112A442

REGISTER_ORDER_TTL=7*24*3600.0
sipis_addr=None
sipis_contact=None
rinstance=''
sipis_expires_at=0.0
sipis_deadline=0.0
sipis_generation=0
sipis_committed_epoch=0
register_epoch=0
register_confirmed_epoch=0
register_commit_record=None
register_projection_ok=True
register_projection_retries=0
register_projection_last=0.0
REGISTER_CANDIDATE_MAX=512
register_candidates={}
register_tombstones={}
REGISTER_CANDIDATE_TTL=120.0
REGISTER_TOMBSTONE_TTL=300.0
REGISTER_TOMBSTONE_MAX=1024
binding_commit_epoch=0
register_order={}
REGISTER_ORDER_MAX=256
register_committed={}
sipis_binding_callid=None
register_order_load_ok=True
def restore_sipis_state():
    global sipis_addr,sipis_contact,rinstance,sipis_expires_at,sipis_deadline,sipis_generation,sipis_committed_epoch,sipis_binding_callid,register_epoch,binding_commit_epoch,register_bootstrap_ok
    register_bootstrap_ok=False
    try:
        fd=os.open(STATE_FILE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_size>8*1024*1024:
            os.close(fd);raise ValueError('unsafe legacy state file')
        with os.fdopen(fd) as f:st=json.load(f)
        if not isinstance(st,dict) or st.get('schema_version') not in (2,3):raise ValueError('unsupported legacy binding')
        generation=st.get('generation',0);epoch=st.get('committed_epoch',0)
        if type(generation) is not int or generation<0 or type(epoch) is not int or epoch<0:raise ValueError('invalid legacy counters')
        # Expiry/address changes invalidate routing, never roll counters backwards.
        sipis_generation=generation;sipis_committed_epoch=epoch;register_epoch=epoch;binding_commit_epoch=epoch
        register_bootstrap_ok=True
        exp=st.get('expires_at')
        if isinstance(exp,bool) or not isinstance(exp,(int,float)) or not math.isfinite(exp) or exp<=time.time():raise ValueError('expired or invalid legacy binding')
        if st.get('local_ip')!=ALT6:raise ValueError('local IPv6 changed')
        if not peer_allowed((st['ip'],), CONFIG.sipis_sources):
            raise ValueError('binding outside configured source networks')
        if type(st.get('port')) is not int or not 0<st['port']<=65535:raise ValueError('invalid legacy port')
        if not isinstance(st.get('contact'),str) or not st['contact']:raise ValueError('invalid legacy Contact')
        sipis_addr=(st['ip'],st['port'],0,0);sipis_contact=st['contact'];rinstance=st.get('rinstance','')
        sipis_expires_at=exp;sipis_deadline=time.monotonic()+max(0,exp-time.time())
        sipis_binding_callid=st.get('binding_callid') if isinstance(st.get('binding_callid'),str) else None
        log_event('RESTORED_SIPIS_STATE_COUNTERS')
    except FileNotFoundError:
        register_bootstrap_ok=True
        log_event('HEALTH_SIPIS_RESTORE_NO_FILE')
    except (OSError,ValueError,TypeError,KeyError):
        log_event('HEALTH_SIPIS_RESTORE_REJECTED')

def normalize_register_identity(identity):
    if not isinstance(identity,(tuple,list)) or len(identity)!=7:
        return None
    ip,port,sent_by,branch,callid,cseq,method=identity
    if not isinstance(ip,str) or not isinstance(sent_by,str) or not isinstance(branch,str) or not isinstance(callid,str) or not isinstance(method,str):
        return None
    try:
        port=int(port); cseq=int(cseq)
    except (TypeError,ValueError):
        return None
    return json.dumps([ip,port,sent_by,branch,callid,cseq,method],separators=(',',':'),ensure_ascii=True)



def register_order_protected_callids(now=None):
    now=time.time() if now is None else now
    protected=set()
    if sipis_registration_valid(now) and sipis_binding_callid:
        protected.add(sipis_binding_callid)
    for c in register_candidates.values():
        if c.get('callid'):
            protected.add(c['callid'])
    return protected

def register_order_effective_item(callid,now=None):
    now=time.time() if now is None else now
    item=register_order.get(callid)
    if not item:
        return None
    if callid not in register_order_protected_callids(now) and now-float(item.get('updated',0) or 0) > REGISTER_ORDER_TTL:
        return None
    return item

def cleanup_register_order(now=None):
    now=time.time() if now is None else now
    protected=register_order_protected_callids(now)
    for k,v in list(register_order.items()):
        if k not in protected and now-float(v.get('updated',0) or 0) > REGISTER_ORDER_TTL:
            register_order.pop(k,None)
    if len(register_order)>REGISTER_ORDER_MAX:
        victims=sorted(((k,v) for k,v in register_order.items() if k not in protected),
                       key=lambda kv:float(kv[1].get('updated',0) or 0))
        for k,_ in victims[:max(0,len(register_order)-REGISTER_ORDER_MAX)]:
            register_order.pop(k,None)



def read_register_json(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    st=os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o600 or st.st_size>8*1024*1024:
        os.close(fd);raise ValueError('unsafe register state file')
    with os.fdopen(fd) as f:return json.load(f)

def atomic_register_json(path,payload):
    encoded=json.dumps(payload,separators=(',',':'),allow_nan=False)
    if len(encoded.encode())>8*1024*1024:raise ValueError('oversized register state')
    directory=os.path.dirname(path);os.makedirs(directory,exist_ok=True)
    mode=0o600
    try:
        st=os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o600:
            raise OSError('unsafe register state')
        mode=stat.S_IMODE(st.st_mode)
    except FileNotFoundError:pass
    fd,tmp=tempfile.mkstemp(prefix='.register-',dir=directory)
    try:
        with os.fdopen(fd,'w') as f:
            f.write(encoded)
            f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
        os.replace(tmp,path)
        parent=os.open(directory,os.O_RDONLY)
        try:os.fsync(parent)
        finally:os.close(parent)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def register_commit_payload(entries,record):
    # schema 2 and its existing entries remain readable by deployed 03a.
    result={'schema_version':2,'entries':entries}
    if record is not None:result['authenticated_commit']=record
    return result

def validate_register_entry(item,callid):
    if not isinstance(item,dict):raise ValueError('invalid register entry')
    seq=item.get('accepted');updated=item.get('updated');ikey=item.get('identity_key')
    if type(seq) is not int or not 0<=seq<=0x7FFFFFFF:raise ValueError('invalid order CSeq')
    if isinstance(updated,bool) or not isinstance(updated,(int,float)) or not math.isfinite(updated) or updated<0 or updated>time.time()+300:raise ValueError('invalid order clock')
    ident=json.loads(ikey) if isinstance(ikey,str) else None
    if normalize_register_identity(ident)!=ikey or not ident or ident[-3]!=callid or type(ident[1]) is not int or not 0<ident[1]<=65535 or ident[-2]!=seq or ident[-1]!='REGISTER':raise ValueError('invalid order identity')
    if 'authenticated' in item and type(item['authenticated']) is not bool:raise ValueError('invalid authentication flag')
    if item.get('authenticated'):
        if type(item.get('epoch')) is not int or item['epoch']<=0 or item.get('kind') not in ('register','unregister'):raise ValueError('invalid confirmed entry')
        if not re.fullmatch(r'[0-9a-f]{64}',item.get('request_fingerprint','')):raise ValueError('invalid confirmed fingerprint')

def validate_register_commit(record):
    if not isinstance(record,dict) or (type(record.get('version')) is not int or record.get('version')!=1) or 'binding' not in record:raise ValueError('invalid commit record')
    if type(record.get('epoch')) is not int or record['epoch']<0:raise ValueError('invalid commit epoch')
    if type(record.get('generation')) is not int or record['generation']<0:raise ValueError('invalid commit generation')
    if type(record.get('projection_pending')) is not bool:raise ValueError('invalid projection marker')
    binding=record.get('binding')
    if binding is not None:
        if not isinstance(binding,dict) or binding.get('schema_version')!=3:raise ValueError('invalid binding schema')
        if binding.get('generation')!=record['generation'] or binding.get('committed_epoch')!=record['epoch']:raise ValueError('inconsistent binding counters')
        if type(binding.get('port')) is not int or not 0<binding['port']<=65535:raise ValueError('invalid peer port')
        ipaddress.IPv6Address(binding.get('ip'));ipaddress.IPv6Address(binding.get('local_ip'))
        if any(not isinstance(binding.get(k),str) for k in ('contact','rinstance','binding_callid')):raise ValueError('invalid binding strings')
        exp=binding.get('expires_at')
        if isinstance(exp,bool) or not isinstance(exp,(int,float)) or not math.isfinite(exp) or exp<0:raise ValueError('invalid binding expiry')

def active_commit_binding(record):
    binding=record.get('binding')
    active = (binding and binding['local_ip'] == ALT6 and binding['expires_at'] > time.time()
              and peer_allowed((binding['ip'],), CONFIG.sipis_sources))
    return binding if active else None

def apply_register_commit(record):
    global register_confirmed_epoch,register_epoch,sipis_committed_epoch,binding_commit_epoch
    global sipis_addr,sipis_contact,rinstance,sipis_expires_at,sipis_deadline,sipis_generation,sipis_binding_callid
    register_confirmed_epoch=record['epoch'];register_epoch=max(register_epoch,record['epoch'])
    sipis_committed_epoch=binding_commit_epoch=record['epoch'];sipis_generation=record['generation']
    binding=active_commit_binding(record)
    if binding:
        sipis_addr=(binding['ip'],binding['port'],0,0);sipis_contact=binding['contact'];rinstance=binding['rinstance']
        sipis_expires_at=binding['expires_at'];sipis_deadline=time.monotonic()+max(0,sipis_expires_at-time.time());sipis_binding_callid=binding['binding_callid']
    else:
        sipis_addr=None;sipis_contact=None;rinstance='';sipis_expires_at=0.;sipis_deadline=0.;sipis_binding_callid=None

def project_register_commit(record):
    binding=active_commit_binding(record)
    if binding:atomic_register_json(STATE_FILE,binding)
    else:
        try:
            if os.path.islink(STATE_FILE):raise OSError('unsafe binding projection')
            os.unlink(STATE_FILE)
            parent=os.open(os.path.dirname(STATE_FILE),os.O_RDONLY)
            try:os.fsync(parent)
            finally:os.close(parent)
        except FileNotFoundError:pass

def repair_register_projection():
    global register_commit_record,register_projection_ok,register_projection_retries,register_order_load_ok
    if register_commit_record is None:return register_projection_ok
    try:
        project_register_commit(register_commit_record)
        done=dict(register_commit_record,projection_pending=False)
        atomic_register_json(REGISTER_ORDER_FILE,register_commit_payload(register_order,done))
        register_commit_record=done;register_projection_ok=True;register_projection_retries=0
        return True
    except (OSError,ValueError,TypeError):
        register_projection_ok=False;register_projection_retries+=1
        if register_projection_retries>=3:register_order_load_ok=False
        log_event('REGISTER_PROJECTION_PENDING');return False

def service_register_projection():
    global register_projection_last
    now=time.monotonic()
    if register_order_load_ok and not register_projection_ok and now-register_projection_last>=1.:
        register_projection_last=now;repair_register_projection()

def load_register_order_state():
    global register_order_load_ok,register_commit_record,register_projection_ok,register_confirmed_epoch
    register_order_load_ok=False
    try:
        try:st=read_register_json(REGISTER_ORDER_FILE)
        except FileNotFoundError:
            # A live legacy binding without its order file is uncertain, not an empty history.
            if sipis_addr:raise ValueError('missing live order history')
            st={'schema_version':2,'entries':{}}
        if not isinstance(st,dict) or st.get('schema_version')!=2 or not isinstance(st.get('entries'),dict):raise ValueError('invalid order schema')
        record=st.get('authenticated_commit')
        if record is not None:validate_register_commit(record)
        protected={sipis_binding_callid}
        canonical=active_commit_binding(record) if record is not None else None
        if canonical:protected.add(canonical['binding_callid'])
        restored={}
        for callid,item in st['entries'].items():
            if not isinstance(callid,str) or not callid:raise ValueError('invalid order key')
            validate_register_entry(item,callid)
            # Preserve the legacy floor; do not silently call it authenticated or erase it.
            if callid in protected or time.time()-item['updated']<=REGISTER_ORDER_TTL:restored[callid]=dict(item)
        if len(restored)>REGISTER_ORDER_MAX:raise ValueError('oversize order history')
        record=st.get('authenticated_commit')
        if record is not None:
            validate_register_commit(record)
            try:
                projection=read_register_json(STATE_FILE)
                if type(projection.get('generation')) is int and projection['generation']>record['generation']:raise ValueError('projection newer than canonical')
                if type(projection.get('committed_epoch')) is int and projection['committed_epoch']>record['epoch']:raise ValueError('projection epoch newer than canonical')
            except FileNotFoundError:pass
            if any(v.get('authenticated') and v['epoch']>record['epoch'] for v in restored.values()):raise ValueError('entry ahead of commit')
        register_order.clear();register_order.update(restored)
        register_order_load_ok=True;register_commit_record=record
        if record is not None:
            apply_register_commit(record);register_projection_ok=False
            # On every restart reconcile from the canonical record, even if its
            # last pending flag was cleared before a projection got externally lost.
            repair_register_projection()
        else:
            if not register_bootstrap_ok:raise ValueError('invalid legacy bootstrap state')
            register_confirmed_epoch=sipis_committed_epoch;register_projection_ok=True
        log_event('REGISTER_ORDER_RESTORED')
    except (OSError,ValueError,TypeError,KeyError):
        register_order_load_ok=False;register_projection_ok=False
        log_event('REGISTER_ORDER_LOAD_ERROR')

def save_register_order_state():
    # No unauthenticated request calls this writer in this candidate.
    try:
        atomic_register_json(REGISTER_ORDER_FILE,register_commit_payload(register_order,register_commit_record));return True
    except (OSError,ValueError,TypeError):return False

def register_order_history_healthy():
    return bool(register_order_load_ok and register_projection_ok)

def commit_authenticated_register(candidate,granted=None):
    global register_commit_record,register_projection_ok,register_order_load_ok,register_projection_retries
    if not register_order_history_healthy() or candidate['epoch']<=register_confirmed_epoch:return False
    if not register_order_accept(candidate['callid'],candidate['cseq'],candidate['kind'],candidate['tx_identity']):return False
    if candidate['kind']=='register' and (type(granted) is not int or granted<=0 or not candidate.get('contact')):return False
    if candidate['kind']=='unregister' and not unregister_matches_binding(candidate):return False
    ikey=normalize_register_identity(candidate['tx_identity'])
    if ikey is None:return False
    before={k:dict(v) for k,v in register_order.items()}
    updated={k:dict(v) for k,v in before.items()}
    updated[candidate['callid']]={'accepted':candidate['cseq'],'identity_key':ikey,'updated':time.time(),'authenticated':True,'epoch':candidate['epoch'],'kind':candidate['kind'],'request_fingerprint':candidate.get('request_fingerprint')}
    binding=None;generation=sipis_generation
    if candidate['kind']=='register':
        generation+=1
        binding={'schema_version':3,'ip':candidate['addr'][0],'port':candidate['addr'][1],'contact':candidate['contact'],'rinstance':candidate['rinstance'],'local_ip':ALT6,'expires_at':time.time()+granted,'generation':generation,'committed_epoch':candidate['epoch'],'binding_callid':candidate['callid']}
    record={'version':1,'epoch':candidate['epoch'],'generation':generation,'binding':binding,'projection_pending':True}
    validate_register_commit(record)
    register_order.clear();register_order.update(updated);cleanup_register_order()
    if candidate['callid'] not in register_order or len(register_order)>REGISTER_ORDER_MAX:
        register_order.clear();register_order.update(before);return False
    try:atomic_register_json(REGISTER_ORDER_FILE,register_commit_payload(register_order,record))
    except (OSError,ValueError,TypeError):
        # A failed directory fsync may follow rename: never assume rollback of
        # disk effects or replay a commit. Require reload/reconciliation.
        register_order.clear();register_order.update(before);register_order_load_ok=False;register_projection_ok=False
        log_event('REGISTER_CANONICAL_COMMIT_UNCERTAIN');return False
    register_commit_record=record;register_projection_ok=False;register_projection_retries=0
    apply_register_commit(record)
    register_order_note_committed(candidate['callid'],candidate['cseq'],candidate['kind'])
    return repair_register_projection()

def clear_sipis_state(reason):
    global register_commit_record,register_projection_ok,register_order_load_ok
    if not register_projection_ok and reason in ('registration-deadline-expired','expired-before-new-request'):
        return  # do not erase a durable new binding just because its mirror is pending
    if register_commit_record is not None:
        record=dict(register_commit_record,binding=None,projection_pending=True)
        try:atomic_register_json(REGISTER_ORDER_FILE,register_commit_payload(register_order,record))
        except (OSError,ValueError,TypeError):
            register_order_load_ok=False;register_projection_ok=False
            clear_sipis_memory(reason);return
        register_commit_record=record;register_projection_ok=False;apply_register_commit(record)
        repair_register_projection()
        log_event('HEALTH_SIPIS_STATE_CLEARED')
    else:clear_sipis_memory(reason)


rtp_maps={}
rtp_stun_pending={}
rtp_stun_generation={}
rtp_map_deadlines={}
RTP_STUN_TTL=3.0
RTP_STUN_PENDING_MAX=400
req_routes={}
req_route_meta={}
dialog_routes={}
dialog_route_meta={}
invite_transactions={}
invite_by_downstream_branch={}
bridge_v4_public=None
BRIDGE_STUN_BACKUP=None
BRIDGE_STUN_OBSERVE=[]
STUN_TX_TOTAL_TIMEOUT=5.0
STUN_RETRY_SCHEDULE=(0.0,0.5,1.5,3.5)
STUN_ACTIVE_INTERVAL=60.0
STUN_ACTIVE_FAILURE_INTERVAL=15.0
STUN_ACTIVE_STALE=90.0
STUN_OBSERVE_INTERVAL=300.0
pending_stun={}
stun_generation=1
stun_active_mapping=None
stun_active_last_success=None
stun_active_failures=0
stun_started_at=time.monotonic()
lock=threading.Lock()

# All binding/transaction mutations run on the main SIP loop; STUN threads do not
# mutate these tables. Fail closed after a local address change, never reuse a
# persisted Contact without binding it to the interface that received REGISTER.
no_route_transactions={}
health_last=0.0

def binding_health_tick():
    global health_last
    now=time.monotonic()
    if now-health_last < 30:
        return
    health_last=now
    try:
        with open('/proc/net/if_inet6') as f:
            present={str(ipaddress.IPv6Address(int(x.split()[0],16))) for x in f if x.split()}
        if str(ipaddress.IPv6Address(ALT6)) not in present:
            clear_sipis_state('local-ipv6-address-missing')
            log_event('HEALTH_SIPIS_LOCAL_IPV6_MISSING_FRESH_REGISTRATION_REQUIRED')
    except (OSError,ValueError):
        log_event('HEALTH_SIPIS_LOCAL_IPV6_CHECK_UNAVAILABLE')
    if not sipis_registration_valid():
        if sipis_addr or sipis_contact:
            clear_sipis_state('registration-deadline-expired')
        log_event('HEALTH_SIPIS_UNREGISTERED_INCOMING_CALLS_UNAVAILABLE')
    elif sipis_expires_at-time.time() < 60:
        log_event('HEALTH_SIPIS_REFRESH_DUE')

def service_no_route_transactions():
    now=time.monotonic()
    for key,item in list(no_route_transactions.items()):
        if now >= item['until']:
            del no_route_transactions[key]
        elif not item['acked'] and now >= item['next']:
            s4.sendto(item['packet'],ASTERISK)
            item['interval']=min(4.0,item['interval']*2)
            item['next']=now+item['interval']

def handle_no_route_transaction(head):
    method=head.split(' ',1)[0].upper()
    if method not in ('INVITE','ACK','CANCEL'):
        return False
    key=invite_tx_identity('asterisk-to-v6',head)
    item=no_route_transactions.get(key)
    if not item:
        return False
    if method=='ACK':
        item['acked']=True
    elif method=='CANCEL':
        packet=make_register_temporary_failure(head,481,'Call/Transaction Does Not Exist')
        to=re.search(rb'(?im)^To:[^\r\n]+',item['packet'])
        if packet and to:
            packet=re.sub(rb'(?im)^To:[^\r\n]+',lambda m:to[0],packet)
        if packet: s4.sendto(packet,ASTERISK)
    else:
        s4.sendto(item['packet'],ASTERISK)
    return True

def reject_no_route(head):
    method=head.split(' ',1)[0].upper()
    if method=='ACK':
        return
    packet=make_register_temporary_failure(head,481 if method=='CANCEL' else 480,'Call/Transaction Does Not Exist' if method=='CANCEL' else 'Temporarily Unavailable')
    if not packet:
        log_event('HEALTH_SIPIS_INVALID_REQUEST_NO_ROUTE')
        return
    tag=hashlib.sha256(packet).hexdigest()[:12]
    packet=re.sub(rb'(?im)^(To:[^\r\n]+)(?=\r?$)',lambda m:m[0] if b';tag=' in m[0].lower() else m[0]+b';tag='+tag.encode(),packet)
    key=invite_tx_identity('asterisk-to-v6',head)
    if method=='INVITE' and key:
        # Never evict live completed transactions to admit a new call.
        if len(no_route_transactions)>=1024:
            packet=make_register_temporary_failure(head,503,'Service Unavailable')
            packet=re.sub(rb'(?im)^(To:[^\r\n]+)(?=\r?$)',lambda m:m[0] if b';tag=' in m[0].lower() else m[0]+b';tag='+tag.encode(),packet)
        else:
            now=time.monotonic()
            no_route_transactions[key]={'packet':packet,'until':now+64,'next':now+.5,'interval':.5,'acked':False}
    s4.sendto(packet,ASTERISK)
    log_event('HEALTH_SIPIS_NO_ROUTE')

def sipis_registration_valid(now=None):
    if now is None:
        now=time.time()
    return bool(register_projection_ok and sipis_addr and sipis_contact and sipis_expires_at > now and time.monotonic() < sipis_deadline)

def save_sipis_state():
    if not sipis_registration_valid():
        return
    os.makedirs(os.path.dirname(STATE_FILE),exist_ok=True)
    tmp=STATE_FILE+'.tmp'
    with open(tmp,'w') as f:
        json.dump({'schema_version':3,'ip':sipis_addr[0],'port':sipis_addr[1],
                   'contact':sipis_contact,'rinstance':rinstance,'local_ip':ALT6,
                   'expires_at':sipis_expires_at,'generation':sipis_generation,
                   'committed_epoch':sipis_committed_epoch,'binding_callid':sipis_binding_callid},f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,STATE_FILE)

def clear_sipis_memory(reason):
    global sipis_addr,sipis_contact,rinstance,sipis_expires_at,sipis_binding_callid,sipis_deadline
    sipis_addr=None
    sipis_contact=None
    rinstance=''
    sipis_expires_at=0.0
    sipis_deadline=0.0
    sipis_binding_callid=None
    try:
        os.unlink(STATE_FILE)
    except FileNotFoundError:
        pass
    except OSError as e:
        log_event('HEALTH_SIPIS_STATE_UNLINK_FAILED')
    log_event('HEALTH_SIPIS_STATE_CLEARED')



def make_register_temporary_failure(head,status=503,reason='Service Unavailable'):
    vias=re.findall(r'(?im)^Via:[^\r\n]+',head)
    frm=re.search(r'(?im)^From:[^\r\n]+',head)
    to=re.search(r'(?im)^To:[^\r\n]+',head)
    cid=re.search(r'(?im)^Call-ID:[^\r\n]+',head)
    cseq=re.search(r'(?im)^CSeq:[^\r\n]+',head)
    if not (vias and frm and to and cid and cseq):
        return None
    lines=[f'SIP/2.0 {status} {reason}',*vias,frm.group(0),to.group(0),cid.group(0),cseq.group(0),'Retry-After: 5','Content-Length: 0','','']
    return '\r\n'.join(lines).encode()

def register_order_accept(callid,cseq,kind,identity=None):
    if kind=='query' or not callid or cseq is None:
        return True
    # Admission is read-only. Cleanup belongs to the transactional commit path so
    # a persistence failure can restore the exact pre-request order table.
    item=register_order_effective_item(callid)
    if not item:
        return True
    last=int(item.get('accepted',-1))
    ikey=normalize_register_identity(identity)
    if cseq < last:
        return False
    if cseq == last and item.get('identity_key') != ikey:
        return False
    return True




def register_order_note_committed(callid,cseq,kind):
    if kind=='query' or not callid or cseq is None:
        return
    old=register_committed.get(callid)
    if old is None or cseq > old:
        register_committed[callid]=cseq


def register_tombstone_replay(tomb,addr):
    packet=tomb.get('response_packet'); dest=tomb.get('response_dest')
    if not packet or not dest or addr!=dest:
        return False
    s6.sendto(packet,dest)
    return True

def register_tombstone_put(candidate,outcome,status=0,response_packet=None,response_dest=None):
    ident=candidate.get('tx_identity')
    if not ident:
        return
    register_tombstones[ident]={'completed':time.monotonic(),'outcome':outcome,
                                'status':status,'epoch':candidate.get('epoch',0),
                                'request_fingerprint':candidate.get('request_fingerprint'),
                                'response_packet':response_packet,'response_dest':response_dest}

def cleanup_register_candidates():
    now=time.monotonic()
    expired=[]
    with lock:
        stale=[b for b,c in register_candidates.items()
               if now-c['created'] >= REGISTER_CANDIDATE_TTL]
        for b in stale:
            c=register_candidates.pop(b,None)
            if c:
                register_tombstone_put(c,'timeout',0)
                expired.append((b,c.get('epoch',0)))
        for ident,t in list(register_tombstones.items()):
            if now-t['completed'] > REGISTER_TOMBSTONE_TTL:
                register_tombstones.pop(ident,None)
        if len(register_tombstones)>REGISTER_TOMBSTONE_MAX:
            victims=sorted(register_tombstones.items(),key=lambda kv:kv[1]['completed'])
            for ident,_ in victims[:len(register_tombstones)-REGISTER_TOMBSTONE_MAX]:
                register_tombstones.pop(ident,None)
    for b,epoch in expired:
        log_event('SIPIS_REGISTER_CANDIDATE_EXPIRED')







def split_msg(data):
    txt=data.decode('utf-8','replace')
    if '\r\n\r\n' in txt: return txt.split('\r\n\r\n',1)
    return txt,''

def fix_cl(head,body):
    if re.search(r'(?im)^Content-Length:\s*\d+',head):
        head=re.sub(r'(?im)^Content-Length:\s*\d+',f'Content-Length: {len(body.encode())}',head)
    return head+'\r\n\r\n'+body

def add_top_via(head,via):
    lines=head.split('\r\n')
    return lines[0]+'\r\n'+via+'\r\n'+'\r\n'.join(lines[1:])

def remove_top_relay_via(head,marker):
    return re.sub(r'(?im)^Via: .*branch='+re.escape(marker)+r'[^\r\n]*\r\n','',head,count=1)

def mkbranch(prefix,txt):
    callid=re.search(r'(?im)^Call-ID:\s*(.+)$',txt)
    cseq=re.search(r'(?im)^CSeq:\s*(.+)$',txt)
    key=(callid.group(1) if callid else '')+(cseq.group(1) if cseq else '')
    return prefix+hashlib.md5(key.encode()).hexdigest()[:12]

def bounded_uint(value, maximum=0x7FFFFFFF):
    if not isinstance(value,str) or not value or len(value)>10 or not value.isascii() or not value.isdecimal():
        raise ValueError('invalid numeric field')
    number=int(value)
    if number>maximum:
        raise ValueError('numeric field out of range')
    return number

def extract_cseq(head):
    m=re.search(r'(?im)^CSeq:[ \t]*([0-9]+)[ \t]+([A-Z]+)[ \t]*\r?$',head)
    return (bounded_uint(m.group(1)),m.group(2).upper()) if m else (None,None)

def has_contact_header(head):
    return bool(re.search(r'(?im)^Contact\s*:',head))

def register_request_kind(head):
    contacts=re.findall(r'(?im)^Contact\s*:\s*([^\r\n]+)',head)
    if not contacts:
        return 'query'
    expires_header=re.search(r'(?im)^Expires\s*:\s*(\d+)\s*$',head)
    expires=bounded_uint(expires_header.group(1)) if expires_header else None
    flattened=','.join(contacts)
    if re.fullmatch(r'\s*\*\s*',flattened) and expires == 0:
        return 'unregister'
    if expires == 0 or re.search(r';\s*expires\s*=\s*0(?:\D|$)',flattened,re.I):
        return 'unregister'
    return 'register'

def requested_register_expiry(head,default=3600):
    em=re.search(r'(?im)^Expires\s*:\s*(\d+)\s*$',head)
    if em:
        return max(0,bounded_uint(em.group(1)))
    cm=re.search(r'(?im)^Contact\s*:.*?;\s*expires\s*=\s*(\d+)',head)
    if cm:
        return max(0,bounded_uint(cm.group(1)))
    return default

def response_own_binding_expiry(head,candidate):
    own=f'sip:{CONFIG.account}@{LOCAL_CONTACT}'
    wanted_ri=candidate.get('rinstance') or ''
    matches=[]
    for line in re.findall(r'(?im)^Contact\s*:\s*([^\r\n]+)',head):
        for m in re.finditer(r'<([^>]+)>\s*([^,]*)',line):
            uri=m.group(1)
            params=m.group(2)
            if not uri.lower().startswith(own):
                continue
            ri=extract_rinstance(uri)
            if wanted_ri and ri != wanted_ri:
                continue
            em=re.search(r';\s*expires\s*=\s*(\d+)',params,re.I)
            matches.append(bounded_uint(em.group(1)) if em else None)
    if len(matches) != 1:
        return None
    if matches[0] is not None:
        return max(0,matches[0])
    em=re.search(r'(?im)^Expires\s*:\s*(\d+)\s*$',head)
    return max(0,bounded_uint(em.group(1))) if em else candidate.get('requested_expires',3600)

REQ_FINAL_RETAIN=64.0
REQ_PENDING_MAX_AGE=300.0
DIALOG_CANDIDATE_MAX_AGE=300.0
DIALOG_TERMINATING_MAX_AGE=300.0
ROUTE_WARN_INTERVAL=300.0
REQ_ROUTE_WARN=4096
DIALOG_ROUTE_WARN=1024
route_warn_last=0.0

def req_route_key(branch,method):
    return (branch,(method or '').upper())

def record_req_route(branch,method,family,addr):
    key=req_route_key(branch,method)
    now=time.monotonic()
    with lock:
        old=req_routes.get(key)
        if old is None:
            req_routes[key]=(family,addr,time.time())
            req_route_meta[key]={'created':now,'final_at':None,'method':method.upper()}
        elif old[0]!=family or old[1]!=addr:
            log_event('REQ_ROUTE_RETRANSMIT_SOURCE_MISMATCH')
    return key

def find_req_route_for_response(head):
    branch_m=re.search(r'(?im)^Via:.*branch=(z9hG4bKzv4[^;\s]+)',head)
    branch=branch_m.group(1) if branch_m else None
    _cseq,cseq_method=extract_cseq(head)
    if not branch or not cseq_method:
        return None,None
    key=req_route_key(branch,cseq_method)
    with lock:
        return key,req_routes.get(key)

def mark_req_route_final(head):
    m=re.match(r'SIP/2.0\s+(\d{3})',head,re.I)
    if not m or bounded_uint(m.group(1))<200:
        return False
    key,item=find_req_route_for_response(head)
    if key is None or item is None:
        return False
    with lock:
        meta=req_route_meta.get(key)
        if meta and meta.get('final_at') is None:
            meta['final_at']=time.monotonic()
    return True

def ensure_v4_dialog_candidate(callid,addr,contact):
    if not callid:
        return
    now=time.monotonic()
    with lock:
        meta=dialog_route_meta.get(callid)
        if meta is None:
            dialog_routes[callid]=('v4',addr,contact,time.time())
            dialog_route_meta[callid]={'state':'candidate','created':now,'last_used':now,
                                       'terminating_at':None}
        else:
            meta['last_used']=now

def touch_dialog(callid):
    if not callid:
        return
    with lock:
        meta=dialog_route_meta.get(callid)
        if meta:
            meta['last_used']=time.monotonic()

def mark_dialog_terminating(callid):
    if not callid:
        return
    with lock:
        meta=dialog_route_meta.get(callid)
        if meta:
            meta['state']='terminating'
            meta['terminating_at']=time.monotonic()
            meta['last_used']=time.monotonic()

def apply_invite_dialog_final(tx,status):
    callid=tx.get('callid')
    if not callid:
        return
    with lock:
        meta=dialog_route_meta.get(callid)
        if not meta:
            return
        meta['last_used']=time.monotonic()
        if tx.get('direction') in ('v4-to-asterisk','v6-to-asterisk','asterisk-to-v6'):
            if 200 <= status < 300:
                if meta.get('state')=='candidate':
                    meta['state']='confirmed'
            elif status >= 300 and meta.get('state')=='candidate':
                dialog_route_meta.pop(callid,None)
                dialog_routes.pop(callid,None)

def cleanup_route_state():
    global route_warn_last
    now=time.monotonic()
    with lock:
        for key,meta in list(req_route_meta.items()):
            final_at=meta.get('final_at')
            created=meta.get('created',now)
            if ((final_at is not None and now-final_at>REQ_FINAL_RETAIN)
                    or (final_at is None and now-created>REQ_PENDING_MAX_AGE)):
                req_route_meta.pop(key,None)
                req_routes.pop(key,None)

        for key,tx in list(invite_transactions.items()):
            final_at=tx.get('final_at')
            created=tx.get('created',now)
            if ((final_at is not None and now-final_at>REQ_FINAL_RETAIN)
                    or (final_at is None and now-created>REQ_PENDING_MAX_AGE)):
                invite_transactions.pop(key,None)
                invite_by_downstream_branch.pop(tx.get('downstream_branch'),None)

        for callid,meta in list(dialog_route_meta.items()):
            state=meta.get('state')
            age=now-meta.get('created',now)
            terminating_age=(now-meta.get('terminating_at',now)
                             if meta.get('terminating_at') else 0)
            if state=='candidate' and age>DIALOG_CANDIDATE_MAX_AGE:
                dialog_route_meta.pop(callid,None)
                dialog_routes.pop(callid,None)
            elif state=='terminating' and terminating_age>DIALOG_TERMINATING_MAX_AGE:
                dialog_route_meta.pop(callid,None)
                dialog_routes.pop(callid,None)

        if ((len(req_routes)>REQ_ROUTE_WARN or len(dialog_routes)>DIALOG_ROUTE_WARN)
                and now-route_warn_last>ROUTE_WARN_INTERVAL):
            route_warn_last=now
            log_event('ROUTE_CAPACITY_WARN_REQ')
BYE_TX_RETAIN=64.0
BYE_TX_PENDING_MAX=300.0
bye_transactions={}

def ensure_v6_dialog_candidate(callid,addr,contact):
    if not callid or not addr or not contact:
        return
    now=time.monotonic()
    with lock:
        meta=dialog_route_meta.get(callid)
        if meta is None:
            dialog_routes[callid]=('v6',addr,contact,time.time())
            dialog_route_meta[callid]={'state':'candidate','created':now,'last_used':now,
                                       'terminating_at':None}
        else:
            meta['last_used']=now

def bye_tx_key(direction,head,source_peer=None):
    cseq,method=extract_cseq(head)
    if method!='BYE': return None
    via=top_via_identity(head)
    peer=(source_peer[0],source_peer[1]) if source_peer else None
    return (direction,via,peer,extract_callid(head),cseq)

def resolve_bye_request(direction,head,current_dest,current_uri,source_peer=None):
    key=bye_tx_key(direction,head,source_peer)
    if key is None: return None,'not-bye'
    with lock:
        tx=bye_transactions.get(key)
        if tx:
            return tx,'retransmit'
        if current_dest is None or current_uri is None:
            return None,'no-route'
        prefixes={'asterisk-to-v4':'z9hG4bKzv4a',
                  'asterisk-to-v6':'z9hG4bKzv6',
                  'v4-to-asterisk':'z9hG4bKzv4p',
                  'v6-to-asterisk':'z9hG4bKzv4'}
        prefix=prefixes.get(direction,'z9hG4bKzv4')
        branch=invite_downstream_branch(prefix,key)
        tx={'key':key,'direction':direction,'callid':key[3],'cseq':key[4],
            'dest':current_dest,'target_uri':current_uri,'branch':branch,
            'created':time.monotonic(),'final_at':None}
        bye_transactions[key]=tx
        return tx,'new'

def mark_bye_response_checked(head,addr):
    m=re.match(r'SIP/2.0\s+(\d{3})',head,re.I)
    cseq,method=extract_cseq(head)
    if not m or method!='BYE':
        return None
    branch_m=re.search(r'(?im)^Via:[^\r\n]*branch=([^;\s]+)',head)
    branch=branch_m.group(1) if branch_m else ''
    callid=extract_callid(head)
    status=bounded_uint(m.group(1))
    branch_tx=None
    matched=None
    with lock:
        for tx in bye_transactions.values():
            if tx['branch']==branch:
                branch_tx=tx
                if tx['callid']==callid and tx['cseq']==cseq:
                    d=tx['dest']
                    if addr[0]==d[0] and addr[1]==d[1]:
                        matched=tx
                        if status>=200 and tx['final_at'] is None:
                            tx['final_at']=time.monotonic()
                break
    if branch_tx is None:
        return None
    if matched is None:
        log_event('BYE_RESPONSE_TRACKED_MISMATCH')
        return False
    if status>=200:
        with lock:
            meta=dialog_route_meta.get(callid)
            if meta:
                meta['state']='terminating'
                meta['terminating_at']=matched['final_at']
    return True


def cleanup_bye_transactions():
    now=time.monotonic()
    with lock:
        stale=[k for k,v in bye_transactions.items()
               if ((v.get('final_at') is not None and now-v['final_at']>BYE_TX_RETAIN)
                   or (v.get('final_at') is None and now-v['created']>BYE_TX_PENDING_MAX))]
        for k in stale:
            tx=bye_transactions.pop(k)
            callid=tx['callid']
            meta=dialog_route_meta.get(callid)
            if meta and meta.get('state')=='terminating':
                dialog_route_meta.pop(callid,None)
                dialog_routes.pop(callid,None)
def request_uri(head):
    first=head.split('\r\n',1)[0]
    m=re.match(r'^[A-Z]+\s+(\S+)\s+SIP/2\.0$',first,re.I)
    return m.group(1) if m else None

def set_request_uri(head,uri):
    lines=head.split('\r\n')
    method=lines[0].split(' ',1)[0].upper()
    lines[0]=f'{method} {uri} SIP/2.0'
    return '\r\n'.join(lines)

def invite_tx_identity(direction,head):
    sent_by,orig_branch=extract_top_via_identity(head)
    callid=extract_callid(head)
    cseq_num,_method=extract_cseq(head)
    if not (sent_by and orig_branch and callid and cseq_num is not None):
        return None
    return (direction,sent_by,orig_branch,callid,cseq_num)

def invite_downstream_branch(prefix,key):
    raw='|'.join(str(x) for x in key)
    return prefix+hashlib.sha256(raw.encode()).hexdigest()[:16]

def resolve_invite_request(direction,head,prefix,current_dest=None,current_uri=None):
    method=head.split('\r\n',1)[0].split(' ',1)[0].upper()
    if method not in ('INVITE','CANCEL','ACK'):
        return None,'not-applicable'
    key=invite_tx_identity(direction,head)
    if key is None:
        return None,'invalid-identity'
    with lock:
        existing=invite_transactions.get(key)
        if method=='INVITE':
            if existing:
                return existing,'retransmit'
            if current_dest is None or current_uri is None:
                return None,'no-route'
            branch=invite_downstream_branch(prefix,key)
            tx={
                'key':key,'direction':direction,'downstream_branch':branch,
                'dest':current_dest,'target_uri':current_uri,
                'callid':key[3],'cseq':key[4],
                'created':time.monotonic(),'final_status':None,'final_at':None,
                'final_non2xx':False,
            }
            invite_transactions[key]=tx
            invite_by_downstream_branch[branch]=key
            return tx,'new'
        if method=='CANCEL':
            return (existing,'related') if existing else (None,'unmatched-cancel')
        if existing and existing.get('final_non2xx'):
            return existing,'related-non2xx-ack'
        return None,'independent-ack'

def mark_invite_response(head,addr=None):
    status_m=re.match(r'SIP/2.0\s+(\d{3})',head,re.I)
    cseq_num,cseq_method=extract_cseq(head)
    if not status_m or cseq_method!='INVITE':
        return None
    status=int(status_m.group(1))
    branch_m=re.search(r'(?im)^Via:[^\r\n]*branch=([^;\s]+)',head)
    branch=branch_m.group(1) if branch_m else None
    if not branch:
        return None
    dialog_tx=None
    with lock:
        key=invite_by_downstream_branch.get(branch)
        tx=invite_transactions.get(key) if key else None
        if not tx:
            return None
        if extract_callid(head)!=tx['callid'] or cseq_num!=tx['cseq']:
            log_event('INVITE_RESPONSE_IDENTITY_MISMATCH')
            return False
        if addr is not None:
            d=tx.get('dest')
            if not d or addr[0]!=d[0] or addr[1]!=d[1]:
                log_event('INVITE_RESPONSE_PEER_MISMATCH')
                return False
        if status < 200:
            return True
        if tx['final_status'] is not None:
            if tx['final_status'] != status:
                log_event('INVITE_FINAL_CONFLICT_KEEP_FIRST')
            return True
        tx['final_status']=status
        tx['final_at']=time.monotonic()
        tx['final_non2xx']=status>=300
        dialog_tx=dict(tx)
    apply_invite_dialog_final(dialog_tx,status)
    return True

def top_via_identity(head):
    m=re.search(r'(?im)^Via:\s*SIP/2\.0/UDP\s+([^;\s]+).*?;branch=([^;\s]+)',head)
    return (m.group(1).lower(),m.group(2)) if m else ('','')

def register_tx_identity(head,addr):
    sent_by,orig_branch=top_via_identity(head)
    cseq_num,cseq_method=extract_cseq(head)
    return (str(addr[0]),int(addr[1]),sent_by,orig_branch,
            extract_callid(head),cseq_num,cseq_method)

def register_branch(head,addr):
    ident=register_tx_identity(head,addr)
    raw='|'.join(map(str,ident)).encode()
    return 'z9hG4bKzv4r'+hashlib.sha256(raw).hexdigest()[:20]

def parse_contact_entries(head):
    entries=[]
    for m in re.finditer(r'(?im)^Contact:\s*(.+)$',head):
        value=m.group(1).strip()
        if ',' in value or '"' in value:
            raise ValueError('ambiguous Contact unsupported')
        if value=='*':
            entries.append({'star':True,'uri':None,'header_expires':None})
            continue
        x=re.fullmatch(r'<([^>]+)>(.*)',value)
        if not x:
            raise ValueError('unsupported Contact form')
        tail=x.group(2) or ''
        em=re.search(r'(?:^|;)\s*expires\s*=\s*(\d+)(?:;|$)',tail,re.I)
        entries.append({'star':False,'uri':x.group(1),
                        'header_expires':bounded_uint(em.group(1)) if em else None})
    return entries

def register_request_semantics(head,default=3600):
    entries=parse_contact_entries(head)
    em=re.search(r'(?im)^Expires\s*:\s*(\d+)\s*$',head)
    global_exp=bounded_uint(em.group(1)) if em else None
    if not entries:
        return 'query',0
    if len(entries)!=1:
        raise ValueError('multiple Contact unsupported')
    e=entries[0]
    if e['star']:
        exp=e['header_expires'] if e['header_expires'] is not None else global_exp
        if exp != 0:
            raise ValueError('Contact * requires expires 0')
        return 'unregister',0
    exp=e['header_expires'] if e['header_expires'] is not None else global_exp
    if exp is None:
        exp=default
    return ('unregister' if exp==0 else 'register'),max(0,exp)

def unregister_matches_binding(candidate):
    if not sipis_addr or not sipis_contact:
        return False
    if candidate.get('unregister_all'):
        return True
    return (candidate.get('addr')==sipis_addr
            and (candidate.get('contact') or '')==sipis_contact
            and (candidate.get('rinstance') or '')==rinstance)

def parse_sip_uri(uri):
    m=re.match(r'(?i)^sips?:([^@;>\s]+)@([^;>\s]+)(.*)$',uri or '')
    if not m:
        return None
    user=m.group(1)
    hostport=m.group(2)
    params=m.group(3) or ''
    host=hostport
    port=None
    if hostport.startswith('['):
        x=re.match(r'^\[([^]]+)\](?::(\d+))?$',hostport)
        if not x: return None
        host=x.group(1).lower(); port=bounded_uint(x.group(2),65535) if x.group(2) else None
    else:
        if ':' in hostport:
            host,ps=hostport.rsplit(':',1)
            if not ps.isdigit(): return None
            port=bounded_uint(ps,65535)
        host=host.lower()
    ri=extract_rinstance(uri)
    em=re.search(r';\s*expires\s*=\s*(\d+)',params,re.I)
    return {'user':user,'host':host,'port':port,'rinstance':ri,
            'expires':bounded_uint(em.group(1)) if em else None}

def own_contact_expiry(head,candidate):
    vals=[]
    try:
        entries=parse_contact_entries(head)
    except ValueError:
        return None
    for e in entries:
        if e['star']:
            continue
        info=parse_sip_uri(e['uri'])
        if not info:
            continue
        if (info['user']==CONFIG.account and info['host']==LAN_IP
                and info['port']==V4_LISTEN[1]
                and info['rinstance']==candidate.get('rinstance','')):
            exp=e['header_expires']
            if exp is None:
                exp=info['expires']
            vals.append(exp)
    if len(vals)!=1:
        return None
    if vals[0] is not None:
        return max(0,vals[0])
    em=re.search(r'(?im)^Expires\s*:\s*(\d+)\s*$',head)
    return max(0,bounded_uint(em.group(1))) if em else candidate.get('requested_expires',3600)

def extract_contact(head):
    m=re.search(r'(?im)^Contact:\s*<([^>]+)>',head)
    return m.group(1) if m else None

def extract_rinstance(uri):
    m=re.search(r'rinstance=([^;>\s]+)',uri or '')
    return m.group(1) if m else ''


def extract_branch(head, marker):
    m=re.search(r'(?im)^Via:.*branch=(' + re.escape(marker) + r'[^;\s]+)',head)
    return m.group(1) if m else None

def extract_callid(head):
    m=re.search(r'(?im)^Call-ID:\s*([^\r\n]+)',head)
    return m.group(1).strip() if m else ''

def extract_top_via_identity(head):
    m=re.search(r'(?im)^Via:\s*SIP/2\.0/UDP\s+([^;\r\n]+).*?branch=([^;\s]+)',head)
    return (m.group(1).lower(),m.group(2)) if m else ('','')

MESSAGE_TTL=7*24*3600.0
MESSAGE_MAX_JOBS=256
MESSAGE_MAX_ATTEMPTS=3
MESSAGE_ATTEMPT_TIMEOUT=32.0
MESSAGE_RETRY_OFFSETS=(0.0,0.5,1.5,3.5,7.5,11.5,15.5,19.5,23.5,27.5,31.5)
MESSAGE_UNKNOWN_GRACE=10.0
MESSAGE_TERMINAL_RETENTION=7*24*3600.0
MESSAGE_TERMINAL_STATES=('DELIVERED','SIP_ACCEPTED','FAILED','EXPIRED','REVIEW_REQUIRED')
message_db=None
message_db_last_error=0.0

# The caller owns the queue transaction.

def init_message_review_audit(db):
    db.execute('CREATE TABLE IF NOT EXISTS message_review_events(event_key TEXT PRIMARY KEY,job_id INTEGER NOT NULL,attempt_id INTEGER NOT NULL,reason TEXT NOT NULL,recorded_at REAL NOT NULL,evidence TEXT NOT NULL)')

def quarantine_message_job(db,job_id,now,reason):
    # Caller must commit/rollback the parent, child and evidence as one transaction.
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    job=db.execute('SELECT id,state,attempts,current_attempt_id,created,updated,terminal_at FROM message_jobs WHERE id=?',(job_id,)).fetchone()
    if job is None or job[1] not in ('IN_FLIGHT','UNKNOWN','REVIEW_REQUIRED'):
        return 0
    rows=db.execute("SELECT id,attempt_no,status,created,deadline,next_send,send_count FROM message_attempts WHERE job_id=? AND status IN ('IN_FLIGHT','PROVISIONAL')",(job_id,)).fetchall()
    for row in rows:
        event_key='quarantine-v1:'+str(row[0])
        # A pre-existing key with an active child means unexplained external change;
        # do not silently overwrite evidence or re-finalize it.
        if db.execute('SELECT 1 FROM message_review_events WHERE event_key=?',(event_key,)).fetchone():
            raise ValueError('quarantine evidence conflicts with active attempt')
        evidence=json.dumps({'version':1,'delivery_result':'UNKNOWN','retry_allowed':False,'job_before':list(job),'attempt_before':list(row)},sort_keys=True,separators=(',',':'))
        db.execute('INSERT INTO message_review_events VALUES(?,?,?,?,?,?)',(event_key,job_id,row[0],reason,now,evidence))
        db.execute("UPDATE message_attempts SET status='REVIEW_REQUIRED' WHERE id=? AND status IN ('IN_FLIGHT','PROVISIONAL')",(row[0],))
    if job[1]!='REVIEW_REQUIRED':
        db.execute("UPDATE message_jobs SET state='REVIEW_REQUIRED',terminal_at=?,updated=? WHERE id=? AND state IN ('IN_FLIGHT','UNKNOWN')",(now,now,job_id))
    return len(rows)

def reconcile_message_review_state(db,now):
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    ids=[r[0] for r in db.execute("SELECT id FROM message_jobs WHERE state IN ('IN_FLIGHT','UNKNOWN','REVIEW_REQUIRED')")]
    for jid in ids:
        quarantine_message_job(db,jid,now,'startup-uncertain-or-existing-review')


def init_message_db_safe(path=None):
    if path is None:
        path = MESSAGE_DB
    global message_db,message_db_last_error
    if message_db is not None:
        return message_db
    db=None
    try:
        os.makedirs(os.path.dirname(path),exist_ok=True)
        db=sqlite3.connect(path,timeout=0.25)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA busy_timeout=250')
        db.execute('CREATE TABLE IF NOT EXISTS message_jobs(id INTEGER PRIMARY KEY AUTOINCREMENT,upstream_key TEXT NOT NULL UNIQUE,body_hash TEXT NOT NULL,request_head TEXT NOT NULL,body TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL,state TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,current_attempt_id INTEGER,next_try REAL NOT NULL DEFAULT 0,updated REAL NOT NULL,terminal_at REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS message_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL,attempt_no INTEGER NOT NULL,branch TEXT NOT NULL UNIQUE,call_id TEXT NOT NULL,cseq INTEGER NOT NULL,peer_ip TEXT NOT NULL,peer_port INTEGER NOT NULL,generation INTEGER NOT NULL,packet BLOB,created REAL NOT NULL,deadline REAL NOT NULL,next_send REAL NOT NULL,send_count INTEGER NOT NULL DEFAULT 0,status TEXT NOT NULL)')
        cols={r[1] for r in db.execute('PRAGMA table_info(message_attempts)').fetchall()}
        if 'packet' not in cols:
            db.execute('ALTER TABLE message_attempts ADD COLUMN packet BLOB')
        db.execute('CREATE INDEX IF NOT EXISTS idx_message_jobs_state_due ON message_jobs(state,next_try,expires)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_message_jobs_terminal ON message_jobs(terminal_at)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_message_attempts_job_status ON message_attempts(job_id,status)')
        db.execute('CREATE TABLE IF NOT EXISTS message_jobs_archive AS SELECT * FROM message_jobs WHERE 0')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_message_archive_id ON message_jobs_archive(id)')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_message_archive_key ON message_jobs_archive(upstream_key)')
        db.execute('CREATE TABLE IF NOT EXISTS message_attempts_archive AS SELECT * FROM message_attempts WHERE 0')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_message_attempt_archive_id ON message_attempts_archive(id)')
        now=time.time()
        init_message_review_audit(db)
        reconcile_message_review_state(db,now)
        db.execute("UPDATE message_jobs SET state='SIP_ACCEPTED' WHERE state='DELIVERED'")
        if db.execute("SELECT count(*) FROM message_jobs WHERE state IN ('FAILED','EXPIRED','REVIEW_REQUIRED')").fetchone()[0]:
            log_event('HEALTH_MESSAGE_REVIEW_REQUIRED_PERSISTED_FAILURE_BACKLOG')
        db.commit()
        try: os.chmod(path,0o600)
        except OSError: pass
        message_db=db
        return db
    except (sqlite3.Error,OSError,ValueError) as e:
        if db is not None:
            db.close()
        message_db=None
        now=time.monotonic()
        if now-message_db_last_error > 30:
            log_event('MESSAGE_QUEUE_DB_UNAVAILABLE')
            message_db_last_error=now
        return None


def validate_upstream_message(head,body):
    if len(body.encode('utf-8')) > 65535:
        raise ValueError('MESSAGE body too large')
    sent_by,branch=extract_top_via_identity(head)
    callid=extract_callid(head)
    cseq,method=extract_cseq(head)
    frm=re.search(r'(?im)^From:[^\r\n]+',head)
    to=re.search(r'(?im)^To:[^\r\n]+',head)
    vias=re.findall(r'(?im)^Via:[^\r\n]+',head)
    if not (sent_by and branch and callid and cseq is not None and method=='MESSAGE' and frm and to and vias):
        raise ValueError('missing MESSAGE transaction headers')
    key=hashlib.sha256(f'{sent_by}|{branch}|{callid}|{cseq}|MESSAGE'.encode()).hexdigest()
    body_hash=hashlib.sha256(body.encode()).hexdigest()
    return {'key':key,'body_hash':body_hash,'call_id':callid,'cseq':cseq,'vias':vias,'from':frm.group(0),'to':to.group(0)}

def make_message_accept_response(meta,code=202,reason='Accepted'):
    toline=meta['to']
    if not re.search(r';\s*tag=',toline,re.I):
        tag=hashlib.md5((meta['call_id']+str(meta['cseq'])).encode()).hexdigest()[:12]
        toline += ';tag='+tag
    lines=[f'SIP/2.0 {code} {reason}',*meta['vias'],meta['from'],toline,
           f"Call-ID: {meta['call_id']}",f"CSeq: {meta['cseq']} MESSAGE",'Content-Length: 0']
    return ('\r\n'.join(lines)+'\r\n\r\n').encode()

def strip_message_credentials(head):
    # Keep SIP transaction data needed for delivery, but never store auth headers.
    remaining = []
    sensitive = False
    for line in head.split("\r\n"):
        if line and not line[0].isspace():
            name = line.partition(":")[0].strip().lower()
            sensitive = name in {"authorization", "proxy-authorization"}
        if not sensitive:
            remaining.append(line)
    return "\r\n".join(remaining)


def accept_async_message(head,body):
    meta=validate_upstream_message(head,body)
    response=make_message_accept_response(meta,202,'Accepted')
    db=init_message_db_safe()
    if db is None:
        raise sqlite3.OperationalError('message queue unavailable')
    now=time.time()
    with db:
        existing=db.execute('SELECT id,body_hash FROM message_jobs WHERE upstream_key=? UNION ALL SELECT id,body_hash FROM message_jobs_archive WHERE upstream_key=?',(meta['key'],meta['key'])).fetchone()
        if existing:
            if existing[1] != meta['body_hash']:
                raise ValueError('upstream transaction body changed')
            return existing[0],False,response
        active=db.execute("SELECT count(*) FROM message_jobs").fetchone()[0]
        if active >= MESSAGE_MAX_JOBS:
            raise OverflowError('message queue capacity reached')
        cur=db.execute('INSERT INTO message_jobs(upstream_key,body_hash,request_head,body,created,expires,state,next_try,updated) VALUES(?,?,?,?,?,?,?,?,?)',
                       (meta['key'],meta['body_hash'],strip_message_credentials(head),body,now,now+MESSAGE_TTL,'WAIT_REGISTRATION',now,now))
        return cur.lastrowid,True,response

def build_downstream_message(head,body,branch):
    lines=head.split('\r\n')
    method=lines[0].split(' ',1)[0].upper()
    lines[0]=f'{method} {sipis_contact} SIP/2.0'
    filtered=[lines[0]]
    for line in lines[1:]:
        low=line.lower()
        if low.startswith(('via:','authorization:','proxy-authorization:','route:','record-route:','contact:','content-length:')):
            continue
        filtered.append(line)
    filtered.append(f'Content-Length: {len(body.encode())}')
    newhead='\r\n'.join(filtered)
    newhead=add_top_via(newhead,f'Via: SIP/2.0/UDP [{ALT6}]:{V6_LISTEN[1]};rport;branch={branch}')
    return fix_cl(newhead,body).encode()

def invalidate_confirmed_registration_for_410(generation,peer):
    if (generation==sipis_generation and sipis_addr
            and peer[0]==sipis_addr[0] and peer[1]==sipis_addr[1]):
        clear_sipis_state('sipis-message-410')

def load_attempt_by_branch(db,branch):
    return db.execute(
        'SELECT a.id,a.job_id,a.attempt_no,a.call_id,a.cseq,a.peer_ip,a.peer_port,a.generation,a.status,j.state,j.current_attempt_id,j.attempts,j.expires FROM message_attempts a JOIN message_jobs j ON j.id=a.job_id WHERE a.branch=?',
        (branch,)).fetchone()

def handle_message_attempt_response(head,addr):
    try:
        branch=extract_branch(head,'z9hG4bKzv6m')
        if not branch:
            return False
        db=init_message_db_safe()
        if db is None:
            return True
        row=load_attempt_by_branch(db,branch)
        if not row:
            log_event('SIPIS_MESSAGE_RESPONSE_UNKNOWN')
            return True
        (attempt_id,job_id,attempt_no,call_id,cseq,peer_ip,peer_port,generation,
         attempt_status,job_state,current_attempt_id,attempts,expires)=row
        m=re.match(r'SIP/2.0\s+(\d{3})',head,re.I)
        status=bounded_uint(m.group(1)) if m else 0
        rcseq,rmethod=extract_cseq(head)
        rcall=extract_callid(head)
        if (addr[0]!=peer_ip or addr[1]!=peer_port or rmethod!='MESSAGE'
                or rcseq!=cseq or rcall!=call_id):
            log_event('SIPIS_MESSAGE_RESPONSE_IDENTITY_MISMATCH')
            return True
        if job_state in MESSAGE_TERMINAL_STATES and not (job_state=='REVIEW_REQUIRED' and 200 <= status < 300):
            log_event('SIPIS_MESSAGE_LATE_RESPONSE_TERMINAL_JOB')
            return True
        now=time.time()
        if 100 <= status < 200:
            with db:
                db.execute("UPDATE message_attempts SET status='PROVISIONAL' WHERE id=? AND status IN ('IN_FLIGHT','PROVISIONAL')",(attempt_id,))
            return True
        if 200 <= status < 300:
            with db:
                changed=db.execute(
                    "UPDATE message_jobs SET state='SIP_ACCEPTED',terminal_at=?,updated=? WHERE id=? AND state NOT IN ('DELIVERED','SIP_ACCEPTED','FAILED','EXPIRED')",
                    (now,now,job_id)).rowcount
                db.execute("UPDATE message_attempts SET status=? WHERE id=?",(str(status),attempt_id))
                if changed:
                    db.execute(
                        "UPDATE message_attempts SET status='SUPERSEDED_BY_SUCCESS' WHERE job_id=? AND id<>? AND status IN ('IN_FLIGHT','PROVISIONAL')",
                        (job_id,attempt_id))
            if changed:
                log_event('SIPIS_MESSAGE_SIP_ACCEPTED_JOB')
            return True
        if current_attempt_id != attempt_id:
            with db:
                db.execute("UPDATE message_attempts SET status=? WHERE id=?",(str(status),attempt_id))
            log_event('SIPIS_MESSAGE_OLD_FAILURE_IGNORED_JOB')
            return True
        with db:
            db.execute("UPDATE message_attempts SET status=? WHERE id=?",(str(status),attempt_id))
            if status==410:
                invalidate_confirmed_registration_for_410(generation,(peer_ip,peer_port))
                db.execute(
                    "UPDATE message_jobs SET state='WAIT_REGISTRATION',current_attempt_id=NULL,next_try=?,updated=? WHERE id=? AND state='IN_FLIGHT' AND current_attempt_id=?",
                    (now+1,now,job_id,attempt_id))
            elif status in (401,407):
                db.execute(
                    "UPDATE message_jobs SET state='FAILED',terminal_at=?,updated=? WHERE id=? AND state='IN_FLIGHT' AND current_attempt_id=?",
                    (now,now,job_id,attempt_id))
                log_event('SIPIS_MESSAGE_AUTH_UNSUPPORTED_JOB')
            elif status in (429,503):
                delay=5
                ra=re.search(r'(?im)^Retry-After:\s*(\d+)',head)
                if ra:
                    delay=min(60,max(1,bounded_uint(ra.group(1))))
                state='READY' if attempts < MESSAGE_MAX_ATTEMPTS and now < expires else 'FAILED'
                terminal=now if state=='FAILED' else None
                db.execute(
                    "UPDATE message_jobs SET state=?,current_attempt_id=NULL,next_try=?,terminal_at=?,updated=? WHERE id=? AND state='IN_FLIGHT' AND current_attempt_id=?",
                    (state,now+delay,terminal,now,job_id,attempt_id))
            else:
                db.execute(
                    "UPDATE message_jobs SET state='FAILED',terminal_at=?,updated=? WHERE id=? AND state='IN_FLIGHT' AND current_attempt_id=?",
                    (now,now,job_id,attempt_id))
        log_event('HEALTH_MESSAGE_NEGATIVE_RESPONSE_JOB')
        return True

    except (sqlite3.Error,OSError,ValueError,TypeError) as e:
        log_event('MESSAGE_RESPONSE_HANDLER_ERROR')
        return True


def create_message_attempt(db,job_id,head,body,attempts,now):
    branch='z9hG4bKzv6m'+os.urandom(8).hex()
    meta=validate_upstream_message(head,body)
    attempt_no=attempts+1
    peer=(sipis_addr[0],sipis_addr[1])
    packet=build_downstream_message(head,body,branch)
    cur=db.execute(
        'INSERT INTO message_attempts(job_id,attempt_no,branch,call_id,cseq,peer_ip,peer_port,generation,packet,created,deadline,next_send,send_count,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (job_id,attempt_no,branch,meta['call_id'],meta['cseq'],peer[0],peer[1],
         sipis_generation,sqlite3.Binary(packet),now,now+MESSAGE_ATTEMPT_TIMEOUT,now,0,'IN_FLIGHT'))
    attempt_id=cur.lastrowid
    changed=db.execute(
        "UPDATE message_jobs SET state='IN_FLIGHT',attempts=?,current_attempt_id=?,updated=? WHERE id=? AND state IN ('READY','WAIT_REGISTRATION')",
        (attempt_no,attempt_id,now,job_id)).rowcount
    if not changed:
        db.execute('DELETE FROM message_attempts WHERE id=?',(attempt_id,))
        return None
    return attempt_id,branch,peer


def service_message_attempt_sends(db,now):
    if os.path.exists(MESSAGE_ADMISSION_GUARD):
        return
    rows=db.execute(
        "SELECT a.id,a.job_id,a.branch,a.peer_ip,a.peer_port,a.created,a.deadline,a.next_send,a.send_count,j.state,j.current_attempt_id,a.packet FROM message_attempts a JOIN message_jobs j ON j.id=a.job_id WHERE a.status IN ('IN_FLIGHT','PROVISIONAL') AND a.next_send<=?",
        (now,)).fetchall()
    for row in rows:
        (aid,jid,branch,peer_ip,peer_port,created,deadline,next_send,send_count,
         job_state,current_attempt_id,packet)=row
        if job_state!='IN_FLIGHT' or current_attempt_id!=aid:
            continue
        if not sipis_registration_valid(now):
            continue
        if (peer_ip,peer_port) != (sipis_addr[0],sipis_addr[1]) or not bytes(packet or b'').startswith(('MESSAGE '+sipis_contact+' SIP/2.0').encode()):
            with db:
                quarantine_message_job(db,jid,now,'binding-changed')
            log_event('HEALTH_MESSAGE_BINDING_CHANGED_JOB')
            continue
        if now>=deadline or send_count>=len(MESSAGE_RETRY_OFFSETS):
            continue
        if packet is None:
            log_event('SIPIS_MESSAGE_ATTEMPT_NO_FROZEN_PACKET_JOB')
            continue
        packet=bytes(packet)
        try:
            if s6.sendto(packet,(peer_ip,peer_port,0,0)) != len(packet):
                raise OSError('short datagram send')
            log_event('MESSAGE_SENT_TO_SIPIS_JOB')
        except Exception as e:
            log_event('SIPIS_MESSAGE_SEND_ERROR_JOB')
        next_count=send_count+1
        next_due=(created+MESSAGE_RETRY_OFFSETS[next_count]
                  if next_count<len(MESSAGE_RETRY_OFFSETS) else deadline)
        with db:
            db.execute(
                "UPDATE message_attempts SET send_count=?,next_send=? WHERE id=? AND status IN ('IN_FLIGHT','PROVISIONAL')",
                (next_count,next_due,aid))


def archive_message_evidence(db,now):
    # Same-database transaction preserves full evidence and upstream deduplication.
    cutoff=now-MESSAGE_TERMINAL_RETENTION
    with db:
        ids=[r[0] for r in db.execute("SELECT id FROM message_jobs WHERE state IN ('DELIVERED','SIP_ACCEPTED','FAILED','EXPIRED','REVIEW_REQUIRED') AND terminal_at IS NOT NULL AND terminal_at<?",(cutoff,))]
        for jid in ids:
            db.execute('INSERT INTO message_jobs_archive SELECT * FROM message_jobs WHERE id=?',(jid,))
            db.execute('INSERT INTO message_attempts_archive SELECT * FROM message_attempts WHERE job_id=?',(jid,))
            db.execute('DELETE FROM message_attempts WHERE job_id=?',(jid,))
            db.execute('DELETE FROM message_jobs WHERE id=?',(jid,))
    if ids:
        log_event('HEALTH_MESSAGE_EVIDENCE_ARCHIVED_COUNT')

def message_queue_tick():
    db=init_message_db_safe()
    if db is None:
        return
    if os.path.exists(MESSAGE_ADMISSION_GUARD):
        return
    now=time.time()
    try:
        archive_message_evidence(db,now)
        with db:
            timed=db.execute(
                "SELECT a.id,a.job_id,j.attempts,j.expires FROM message_attempts a JOIN message_jobs j ON j.id=a.job_id WHERE j.state='IN_FLIGHT' AND j.current_attempt_id=a.id AND a.deadline<=?",
                (now,)).fetchall()
            for aid,jid,attempts,expires in timed:
                db.execute(
                    "UPDATE message_attempts SET status='TIMEOUT' WHERE id=? AND status IN ('IN_FLIGHT','PROVISIONAL')",
                    (aid,))
                state='REVIEW_REQUIRED'
                log_event('HEALTH_MESSAGE_AMBIGUOUS_TIMEOUT_JOB')
                db.execute(
                    "UPDATE message_jobs SET state=?,current_attempt_id=NULL,next_try=?,terminal_at=?,updated=? WHERE id=? AND state='IN_FLIGHT' AND current_attempt_id=?",
                    (state,now+1,now,now,jid,aid))
            expiring=db.execute("SELECT id FROM message_jobs WHERE state NOT IN ('DELIVERED','SIP_ACCEPTED','FAILED','EXPIRED','REVIEW_REQUIRED') AND expires<=?",(now,)).fetchall()
            for (jid,) in expiring:
                log_event('HEALTH_MESSAGE_EXPIRED_RETAINED_JOB')
            db.execute(
                "UPDATE message_jobs SET state='EXPIRED',terminal_at=?,updated=? WHERE state NOT IN ('DELIVERED','SIP_ACCEPTED','FAILED','EXPIRED','REVIEW_REQUIRED') AND expires<=?",
                (now,now,now))

        if not sipis_registration_valid(now):
            with db:
                db.execute(
                    "UPDATE message_jobs SET state='WAIT_REGISTRATION',updated=? WHERE state='READY'",
                    (now,))
            return

        if db.execute("SELECT 1 FROM message_jobs WHERE state IN ('IN_FLIGHT','UNKNOWN') LIMIT 1").fetchone():
            service_message_attempt_sends(db,now)
            return
        with db:
            jobs=db.execute(
                "SELECT id,request_head,body,attempts FROM message_jobs WHERE state IN ('WAIT_REGISTRATION','READY') AND expires>? AND id=(SELECT min(id) FROM message_jobs WHERE state IN ('WAIT_REGISTRATION','READY')) AND next_try<=? ORDER BY id LIMIT 1",
                (now,now)).fetchall()
            for job_id,head,body,attempts in jobs:
                if attempts>=MESSAGE_MAX_ATTEMPTS:
                    db.execute(
                        "UPDATE message_jobs SET state='FAILED',terminal_at=?,updated=? WHERE id=?",
                        (now,now,job_id))
                    continue
                create_message_attempt(db,job_id,head,body,attempts,now)
        service_message_attempt_sends(db,now)
    except (sqlite3.Error,OSError) as e:
        log_event('MESSAGE_QUEUE_TICK_ERROR')


def safe_message_queue_tick():
    if not CONFIG.message_queue:
        return
    try:
        message_queue_tick()
    except Exception as e:
        log_event('MESSAGE_QUEUE_UNEXPECTED_ERROR')

def get_audio_port(body):
    m=re.search(r'(?m)^m=audio\s+(\d+)\s+',body)
    return bounded_uint(m.group(1),65535) if m else None


def begin_rtp_stun(local_port):
    if type(local_port) is not int or not CONFIG.rtp_ports[0] <= local_port <= CONFIG.rtp_ports[1]:
        raise ValueError('invalid RTP port')
    with lock:
        generation=rtp_stun_generation.get(local_port,0)+1
        rtp_stun_generation[local_port]=generation
        for key in list(rtp_stun_pending):
            if key[0]==local_port:rtp_stun_pending.pop(key,None)
    return generation

def note_rtp_stun(local_port,tx,dst,now,generation):
    if (type(local_port) is not int or not CONFIG.rtp_ports[0]<=local_port<=CONFIG.rtp_ports[1]
            or not isinstance(tx,bytes) or len(tx)!=12
            or not math.isfinite(now) or now<0
            or dst!=CONFIG.stun):
        raise ValueError('invalid RTP STUN request')
    with lock:
        for key,item in list(rtp_stun_pending.items()):
            if item['deadline']<=now:rtp_stun_pending.pop(key,None)
        if generation!=rtp_stun_generation.get(local_port):
            raise ValueError('superseded RTP request')
        if (local_port,tx) in rtp_stun_pending or len(rtp_stun_pending)>=RTP_STUN_PENDING_MAX:
            raise ValueError('RTP STUN pending collision/capacity')
        rtp_stun_pending[(local_port,tx)]={'peer':dst,'deadline':now+RTP_STUN_TTL,'generation':generation}

def accept_rtp_stun(data,peer,local_port):
    try:
        tx,mapped=parse_stun_response(data)
    except (ValueError,struct.error):
        return False
    now=time.monotonic()
    with lock:
        item=rtp_stun_pending.get((local_port,tx))
        if not item or item['peer']!=peer or now>=item['deadline']:
            return False
        if item['generation']!=rtp_stun_generation.get(local_port):return False
        # First valid response wins this burst; a sibling retry cannot overwrite it.
        for key in list(rtp_stun_pending):
            if key[0]==local_port:rtp_stun_pending.pop(key,None)
        rtp_maps[local_port]=(mapped[0],mapped[1],time.time())
        rtp_map_deadlines[local_port]=now+30.0
    return True

def internet_checksum(data):
    if len(data)%2:data+=b'\0'
    total=sum(struct.unpack('!'+str(len(data)//2)+'H',data))
    while total>>16:total=(total&65535)+(total>>16)
    return (~total)&65535

def handle_rtp_stun_frame(pkt):
    # AF_PACKET sees Ethernet padding, IPv4 options and fragments before UDP parsing.
    if len(pkt)<42 or pkt[12:14]!=b'\x08\x00':return False
    off=14;ihl=(pkt[off]&15)*4
    if pkt[off]>>4!=4 or ihl<20 or len(pkt)<off+ihl+8 or pkt[off+9]!=17:return False
    total=struct.unpack('!H',pkt[off+2:off+4])[0]
    frag=struct.unpack('!H',pkt[off+6:off+8])[0]
    if frag&0xbfff or total<ihl+8 or len(pkt)<off+total:return False
    if internet_checksum(pkt[off:off+ihl])!=0:return False
    src_ip=socket.inet_ntoa(pkt[off+12:off+16]);dst_ip=socket.inet_ntoa(pkt[off+16:off+20])
    u=off+ihl;src,dst,length,checksum=struct.unpack('!HHHH',pkt[u:u+8])
    if src!=CONFIG.stun[1] or dst_ip!=LAN_IP or not CONFIG.rtp_ports[0]<=dst<=CONFIG.rtp_ports[1]:return False
    if length<8 or length!=total-ihl:return False
    udp=pkt[u:u+length]
    if checksum:
        pseudo=pkt[off+12:off+20]+struct.pack('!BBH',0,17,length)
        if internet_checksum(pseudo+udp)!=0:return False
    return accept_rtp_stun(udp[8:],(src_ip,src),dst)

def send_raw_stun(local_port):
    try:
        dst=CONFIG.stun
        with socket.socket(socket.AF_INET,socket.SOCK_RAW,socket.IPPROTO_UDP) as rs:
            generation=begin_rtp_stun(local_port)
            for attempt in range(2):
                tx=os.urandom(12)
                stun=struct.pack('!HHI12s',0x0001,0,STUN_COOKIE,tx)
                udp=struct.pack('!HHHH',local_port,dst[1],8+len(stun),0)+stun
                note_rtp_stun(local_port,tx,dst,time.monotonic(),generation)
                try:
                    if rs.sendto(udp,dst)!=len(udp):raise OSError('short raw send')
                except OSError:
                    with lock:rtp_stun_pending.pop((local_port,tx),None)
                    raise
                if attempt==0:time.sleep(.05)
        log_event('RAW_STUN_SENT_X2')
    except Exception as exc:
        log_event('RAW_STUN_ERROR')

def stun_sniffer():
    try:
        rs=socket.socket(socket.AF_PACKET,socket.SOCK_RAW,socket.htons(0x0800))
        rs.bind((CONFIG.rtp_interface,0))
    except Exception as exc:
        log_event('STUN_SNIFFER_ERROR');return
    while True:
        try:handle_rtp_stun_frame(rs.recv(65535))
        except OSError as exc:
            log_event('STUN_SNIFFER_STOPPED');return
        except (ValueError,struct.error) as exc:
            log_event('STUN_FRAME_REJECTED')


def wait_map(local_port,timeout=1.0):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        now=time.monotonic()
        with lock:
            v=rtp_maps.get(local_port)
            if v and now<rtp_map_deadlines.get(local_port,0):return v[:2]
            if v:
                rtp_maps.pop(local_port,None);rtp_map_deadlines.pop(local_port,None)
        time.sleep(.02)
    return None


def is_stun_packet(data):
    return len(data) >= 20 and data[4:8] == struct.pack('!I',STUN_COOKIE)


def parse_stun_response(data):
    """Return (transaction_id, mapping) for a valid Binding Success response.

    Raise ValueError for malformed/unsupported STUN so one datagram can never
    unwind the bridge main loop.
    """
    if len(data) < 20:
        raise ValueError('short STUN header')
    mtype,mlen,cookie=struct.unpack('!HHI',data[:8])
    tx=data[8:20]
    if cookie != STUN_COOKIE:
        raise ValueError('bad STUN cookie')
    if mlen % 4:
        raise ValueError('STUN message length is not 4-byte aligned')
    if len(data) != 20 + mlen:
        raise ValueError('STUN declared length mismatch')
    if mtype != 0x0101:
        raise ValueError('not a Binding Success response')

    known_required={0x0001,0x0006,0x0008,0x0009,0x000A,0x001C,0x0020}
    off=20
    xor_mapping=None
    plain_mapping=None
    while off < len(data):
        if off + 4 > len(data):
            raise ValueError('truncated STUN attribute header')
        at,ln=struct.unpack('!HH',data[off:off+4])
        vend=off+4+ln
        padded=off+4+((ln+3)//4)*4
        if vend > len(data) or padded > len(data):
            raise ValueError('truncated STUN attribute')
        value=data[off+4:vend]
        if at < 0x8000 and at not in known_required:
            raise ValueError('unknown comprehension-required STUN attribute')
        if at in (0x0001,0x0020):
            if ln != 8 or len(value) != 8 or value[0] != 0 or value[1] != 1:
                raise ValueError('invalid IPv4 mapped-address attribute')
            port=struct.unpack('!H',value[2:4])[0]
            ipb=bytearray(value[4:8])
            if at == 0x0020:
                port ^= (STUN_COOKIE>>16)
                cb=struct.pack('!I',STUN_COOKIE)
                for i in range(4):
                    ipb[i] ^= cb[i]
            ip=socket.inet_ntoa(bytes(ipb))
            if port <= 0 or not ipaddress.ip_address(ip).is_global:
                raise ValueError('mapped address is not publishable public IPv4')
            mapping=(ip,port)
            if (at==0x0020 and xor_mapping is not None and xor_mapping!=mapping) or (at==0x0001 and plain_mapping is not None and plain_mapping!=mapping):
                raise ValueError('conflicting mapped address')
            if at == 0x0020 and xor_mapping is None:
                xor_mapping=mapping
            elif at == 0x0001 and plain_mapping is None:
                plain_mapping=mapping
        off=padded
    mapping=xor_mapping or plain_mapping
    if not mapping:
        raise ValueError('no mapped address')
    return tx,mapping


def save_bridge_v4_state(mapped,target):
    os.makedirs(os.path.dirname(BRIDGE_V4_STATE),exist_ok=True)
    now=int(time.time())
    tmp=BRIDGE_V4_STATE+'.tmp'
    with open(tmp,'w') as f:
        json.dump({'ip':mapped[0],'port':mapped[1],'updated':now,
                   'stun_server':target['name'],'verified_at':now},f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,BRIDGE_V4_STATE)


def stun_target_by_name(name):
    if BRIDGE_STUN_ACTIVE['name'] == name:
        return BRIDGE_STUN_ACTIVE
    for target in BRIDGE_STUN_OBSERVE:
        if target['name'] == name:
            return target
    return None


def new_stun_transaction(target, role):
    global stun_generation
    now=time.monotonic()
    with lock:
        for _ in range(8):
            tx=os.urandom(12)
            if tx not in pending_stun:
                break
        else:
            raise RuntimeError('could not allocate unique STUN transaction id')
        packet=struct.pack('!HHI12s',0x0001,0,STUN_COOKIE,tx)
        pending_stun[tx]={
            'target_name':target['name'],
            'remote':target['addr'],
            'role':role,
            'packet':packet,
            'created':now,
            'deadline':now+STUN_TX_TOTAL_TIMEOUT,
            'generation':stun_generation,
            'send_index':0,
            'next_send':now,
            'send_errors':0,
        }
    return tx


def note_active_transaction_failure(reason):
    global stun_active_failures
    with lock:
        stun_active_failures += 1
        failures=stun_active_failures
        last=stun_active_last_success
        started=stun_started_at
    age=time.monotonic()-(last if last is not None else started)
    log_event('BRIDGE_STUN_ACTIVE_FAILURE')


def service_stun_transactions():
    now=time.monotonic()
    sends=[]
    expired=[]
    with lock:
        for tx,item in list(pending_stun.items()):
            if item['deadline'] <= now:
                expired.append((tx,item))
                pending_stun.pop(tx,None)
                continue
            idx=item['send_index']
            if idx < len(STUN_RETRY_SCHEDULE) and now >= item['created']+STUN_RETRY_SCHEDULE[idx]:
                item['send_index'] += 1
                item['next_send']=(item['created']+STUN_RETRY_SCHEDULE[item['send_index']]
                                  if item['send_index'] < len(STUN_RETRY_SCHEDULE)
                                  else item['deadline'])
                sends.append((tx,item.copy()))
    for tx,item in sends:
        target=stun_target_by_name(item['target_name'])
        if not target:
            continue
        try:
            s4.sendto(item['packet'],item['remote'])
            log_event('BRIDGE_STUN_SENT')
        except Exception as e:
            with lock:
                current=pending_stun.get(tx)
                if current and current['generation']==item['generation']:
                    current['send_errors'] += 1
            log_event('BRIDGE_STUN_SEND_ERROR')
    for _tx,item in expired:
        log_event('BRIDGE_STUN_TIMEOUT')
        if (item['role']=='active' and item['generation']==stun_generation
                and item['target_name']==BRIDGE_STUN_ACTIVE['name']):
            note_active_transaction_failure('transaction-timeout')
            if BRIDGE_STUN_BACKUP:
                try:
                    new_stun_transaction(BRIDGE_STUN_BACKUP,'confirm')
                except (OSError, RuntimeError):
                    log_event('BRIDGE_STUN_CONFIRM_ERROR')


def accept_stun_response(data,addr):
    global bridge_v4_public,stun_active_mapping,stun_active_last_success
    global stun_active_failures
    try:
        tx,mapped=parse_stun_response(data)
    except ValueError as e:
        log_event('BRIDGE_STUN_DROP_MALFORMED')
        return True

    now=time.monotonic()
    with lock:
        item=pending_stun.get(tx)
        if not item:
            log_event('BRIDGE_STUN_DROP_UNMATCHED_TX_FROM')
            return True
        if addr[0] != item['remote'][0] or addr[1] != item['remote'][1]:
            log_event('BRIDGE_STUN_DROP_SOURCE_MISMATCH_FROM')
            return True
        if now >= item['deadline']:
            log_event('BRIDGE_STUN_DROP_LATE_RESPONSE_FROM')
            return True
        if item['generation'] != stun_generation:
            log_event('BRIDGE_STUN_DROP_STALE_GENERATION_FROM')
            return True
        # Only after every match check succeeds does this response consume tx.
        pending_stun.pop(tx,None)

    target=stun_target_by_name(item['target_name'])
    if not target:
        log_event('BRIDGE_STUN_DROP_UNKNOWN_TARGET_FROM')
        return True

    if item['role']=='confirm':
        # Only the primary may establish or change the advertised mapping.
        with lock:
            if (target is not BRIDGE_STUN_BACKUP or not stun_active_failures
                    or mapped != stun_active_mapping):
                log_event('BRIDGE_STUN_CONFIRM_REJECT')
                return True
        try:
            save_bridge_v4_state(mapped,target)
        except (OSError, ValueError, TypeError):
            log_event('BRIDGE_STUN_STATE_WRITE_ERROR')
            return True
        with lock:
            stun_active_last_success=now
            stun_active_failures=0
        log_event('BRIDGE_STUN_CONFIRMED')
        return True

    if item['role']=='active':
        if target['name'] != BRIDGE_STUN_ACTIVE['name']:
            log_event('BRIDGE_STUN_DROP_NON_ACTIVE_PUBLISHER')
            return True
        with lock:
            previous=stun_active_mapping
            stun_active_mapping=mapped
            stun_active_last_success=now
            stun_active_failures=0
            bridge_v4_public=mapped
        persisted=False
        try:
            save_bridge_v4_state(mapped,target)
            persisted=True
        except (OSError,ValueError,TypeError) as e:
            log_event('BRIDGE_STUN_STATE_WRITE_ERROR')
        log_event('BRIDGE_STUN_OK')
        if previous != mapped:
            log_event('BRIDGE_V4_PUBLIC')
        return True

    log_event('BRIDGE_STUN_OBSERVE')
    return True



def stun_next_active_deadline(now, deadline, last_success, seen_success,
                              failures, seen_failures):
    # A valid response resets the cadence even after a failed transaction.
    if last_success is not None and last_success != seen_success:
        deadline=last_success+STUN_ACTIVE_INTERVAL
    # Do not wait for the already scheduled normal interval after a timeout.
    if failures > seen_failures:
        deadline=min(deadline,now+STUN_ACTIVE_FAILURE_INTERVAL)
    return deadline,last_success,failures


def bridge_stun_keepalive():
    next_active=0.0
    next_observe=0.0
    observe_index=0
    seen_success=None
    seen_failures=0
    while True:
        now=time.monotonic()
        service_stun_transactions()
        try:
            with lock:
                last_success=stun_active_last_success
                failures=stun_active_failures
            next_active,seen_success,seen_failures=stun_next_active_deadline(
                now,next_active,last_success,seen_success,failures,seen_failures)
            if now >= next_active:
                new_stun_transaction(BRIDGE_STUN_ACTIVE,'active')
                next_active=now+(STUN_ACTIVE_FAILURE_INTERVAL if failures else STUN_ACTIVE_INTERVAL)
            if BRIDGE_STUN_OBSERVE and now >= next_observe:
                target=BRIDGE_STUN_OBSERVE[observe_index % len(BRIDGE_STUN_OBSERVE)]
                observe_index += 1
                new_stun_transaction(target,'observe')
                next_observe=now+STUN_OBSERVE_INTERVAL
        except Exception as e:
            log_event('BRIDGE_STUN_SCHEDULER_ERROR')
        time.sleep(0.1)



def client4_to_asterisk(data,addr):
    head,body=split_msg(data)
    first=head.split('\r\n',1)[0]

    if first.startswith('SIP/2.0'):
        invite_match=mark_invite_response(head,addr)
        if invite_match is False:
            log_event('INVITE_RESPONSE_DROP_TRACKED_MISMATCH')
            return
        bye_match=mark_bye_response_checked(head,addr)
        if bye_match is False:
            log_event('BYE_RESPONSE_DROP_TRACKED_MISMATCH')
            return
        if 'branch=z9hG4bKzv4a' in head:
            head=remove_top_relay_via(head,'z9hG4bKzv4a')
            s4.sendto(fix_cl(head,body).encode(),ASTERISK)
            log_event('V4CLIENT_A4_RESP')
        else:
            log_event('V4CLIENT_RESP_UNMATCHED')
        return

    if not re.match(r'^[A-Z]+\s+sips?:\S+\s+SIP/2\.0$',first,re.I):
        if data in (b'\r\n',b'\r\n\r\n'):
            try:
                s4.sendto(b'\r\n',addr)
            except Exception:
                pass
        log_event('V4CLIENT_DROP_NONSIP_LEN')
        return

    method=first.split(' ',1)[0].upper()
    c=extract_contact(head)
    req_ri=extract_rinstance(c)
    callid=extract_callid(head)

    if method=='REGISTER':
        request_user='REGISTER'
        target_uri=None
    else:
        lines=head.split('\r\n')
        m=re.match(r'^[A-Z]+\s+sips?:([^@;>\s]+)@',lines[0],re.I)
        request_user=m.group(1) if m else 'asterisk'
        target_uri=f'sip:{request_user}@{ASTERISK[0]}:{ASTERISK[1]}'

    branch=mkbranch('z9hG4bKzv4p',head)
    send_dest=ASTERISK
    tx=None
    relation='not-applicable'
    if method in ('INVITE','CANCEL','ACK'):
        tx,relation=resolve_invite_request(
            'v4-to-asterisk',head,'z9hG4bKzv4p',
            current_dest=ASTERISK,current_uri=target_uri)
        if method=='CANCEL' and tx is None:
            log_event('INVITE_TX_UNMATCHED_CANCEL_V4_TO_ASTERISK')
            return
        if tx is not None:
            branch=tx['downstream_branch']
            send_dest=tx['dest']
            target_uri=tx['target_uri']
        elif method=='ACK':
            log_event('INVITE_TX_INDEPENDENT_ACK_V4_TO_ASTERISK')

    if method=='INVITE' and callid and relation=='new':
        ensure_v4_dialog_candidate(callid,addr,c)
    if method=='BYE':
        btx,brelation=resolve_bye_request('v4-to-asterisk',head,ASTERISK,target_uri,addr)
        if btx:
            branch=btx['branch']; send_dest=btx['dest']; target_uri=btx['target_uri']
            relation=brelation

    record_req_route(branch,method,'v4',addr)

    head=add_top_via(
        head,
        f'Via: SIP/2.0/UDP {LOCAL_CONTACT};rport;branch={branch}'
    )

    if method=='REGISTER':
        localc=f'sip:{CONFIG.account}@{LOCAL_CONTACT}'+(f';rinstance={req_ri}' if req_ri else '')
        head=re.sub(r'(?im)^Contact:\s*<[^>]+>',f'Contact: <{localc}>',head)
    else:
        head=set_request_uri(head,target_uri)

    s4.sendto(fix_cl(head,body).encode(),send_dest)
    log_event('V4CLIENT_A4_REQ')

    if method=='BYE' and callid:
        mark_dialog_terminating(callid)




def rewrite_home_sdp(body):
    if not body or CONFIG.rtp_interface is None:
        return body
    lp=get_audio_port(body)
    if not lp:
        return body
    mapping=wait_map(lp,0.05)
    if not mapping:
        send_raw_stun(lp)
        mapping=wait_map(lp,1.2)
    if not mapping:
        log_event('NO_STUN_MAP_FOR_RESPONSE_RTP')
        return body
    hip,hport=mapping
    body=re.sub(r'(?m)^o=(.*) IN IP4 [^\r\n]+',rf'o=\1 IN IP4 {hip}',body)
    body=re.sub(r'(?m)^c=IN IP4 [^\r\n]+',f'c=IN IP4 {hip}',body)
    body=re.sub(r'(?m)^m=audio \d+ ',f'm=audio {hport} ',body)
    log_event('SDP_HOME_PUBLIC_RESPONSE')
    return body

def sipis_to_asterisk(data,addr):
    global sipis_addr,sipis_contact,rinstance
    head,body=split_msg(data)
    first=head.split('\r\n',1)[0]
    is_sipis=bool(re.search(r'(?im)^User-Agent:\s*Acrobits SIPIS',head))
    if first.startswith('SIP/2.0'):
        original_head=head
        if handle_message_attempt_response(original_head,addr):
            return
        invite_match=mark_invite_response(original_head,addr)
        if invite_match is False:
            log_event('INVITE_RESPONSE_DROP_TRACKED_MISMATCH')
            return
        if invite_match is True and re.match(r'^SIP/2\.0 [456]\d\d(?:\s|$)', first):
            log_event('SIPIS_INVITE_FAILURE')
        bye_match=mark_bye_response_checked(original_head,addr)
        if bye_match is False:
            log_event('BYE_RESPONSE_DROP_TRACKED_MISMATCH')
            return
        head=remove_top_relay_via(head,'z9hG4bKzv6')
        if sipis_contact:
            ri=rinstance
            localc=f'sip:{CONFIG.account}@{LOCAL_CONTACT}'+(f';rinstance={ri}' if ri else '')
            head=re.sub(r'(?im)^Contact:\s*<[^>]+>',f'Contact: <{localc}>',head)

        # SIPIS tells us the phone's actual carrier-NAT address.
        dev=re.search(r'(?im)^X-Sipis-Device-Address:\s*([0-9.]+):(\d+)',head)
        if dev and body and invite_match is True:
            dip = str(ipaddress.IPv4Address(dev.group(1)))
            dport = bounded_uint(dev.group(2), 65535)
            if dport == 0:
                raise ValueError('invalid SIPIS media port')
            body=re.sub(r'(?m)^o=(.*) IN IP4 [^\r\n]+',rf'o=\1 IN IP4 {dip}',body)
            body=re.sub(r'(?m)^c=IN IP4 [^\r\n]+',f'c=IN IP4 {dip}',body)
            body=re.sub(r'(?m)^m=audio \d+ ',f'm=audio {dport} ',body)
            log_event('SDP_PHONE_PUBLIC')

        out=fix_cl(head,body).encode()
        s4.sendto(out,ASTERISK)
        log_event('S6_A4_RESP')
        return

    method=first.split(' ',1)[0].upper()
    c=extract_contact(head)
    req_ri=extract_rinstance(c)
    callid=extract_callid(head)
    default_uri=f'sip:asterisk@{ASTERISK[0]}:{ASTERISK[1]}'

    branch=register_branch(head,addr) if method=='REGISTER' and is_sipis else mkbranch('z9hG4bKzv4',head)
    send_dest=ASTERISK
    target_uri=default_uri
    tx=None
    relation='not-applicable'
    if method in ('INVITE','CANCEL','ACK'):
        tx,relation=resolve_invite_request(
            'v6-to-asterisk',head,'z9hG4bKzv4',
            current_dest=ASTERISK,current_uri=default_uri)
        if method=='CANCEL' and tx is None:
            log_event('INVITE_TX_UNMATCHED_CANCEL_V6_TO_ASTERISK')
            return
        if tx is not None:
            branch=tx['downstream_branch']
            send_dest=tx['dest']
            target_uri=tx['target_uri']
        elif method=='ACK':
            log_event('INVITE_TX_INDEPENDENT_ACK_V6_TO_ASTERISK')

    if method=='INVITE' and callid and relation=='new':
        ensure_v6_dialog_candidate(callid,addr,c or f'sip:{CONFIG.account}@[{addr[0]}]:{addr[1]}')
    if method=='BYE':
        btx,brelation=resolve_bye_request('v6-to-asterisk',head,ASTERISK,default_uri,addr)
        if btx:
            branch=btx['branch']; send_dest=btx['dest']; target_uri=btx['target_uri']
            relation=brelation
    record_req_route(branch,method,'v6',addr)
    with lock:
        if method=='REGISTER' and is_sipis:
            global register_epoch
            cseq_num,cseq_method=extract_cseq(head)
            tx_identity=register_tx_identity(head,addr)
            if (not tx_identity[2] or not tx_identity[3] or not callid or len(callid)>4096 or cseq_method!='REGISTER'
                    or len(re.findall(r'(?im)^Call-ID:',head))!=1):
                log_event('SIPIS_REGISTER_INVALID_IDENTITY');return
            try:
                reg_kind,reg_expiry=register_request_semantics(head)
            except ValueError as e:
                log_event('SIPIS_REGISTER_REJECT_AMBIGUOUS')
                return
            existing=register_candidates.get(branch)
            tomb=register_tombstones.get(tx_identity)
            same_tx=bool(existing
                         and existing.get('tx_identity')==tx_identity
                         and existing.get('contact')==c)
            if tomb:
                if tomb.get('request_fingerprint')!=hashlib.sha256(head.encode()).hexdigest():
                    log_event('SIPIS_REGISTER_RETRANSMIT_CONTENT_MISMATCH');return
                if register_tombstone_replay(tomb,addr):
                    log_event('SIPIS_REGISTER_COMPLETED_RETRANSMIT_REPLAYED')
                else:
                    log_event('SIPIS_REGISTER_TOMBSTONE_NO_FINAL_REPLAY')
                return
            if same_tx:
                if existing.get('request_fingerprint')!=hashlib.sha256(head.encode()).hexdigest():
                    log_event('SIPIS_REGISTER_RETRANSMIT_CONTENT_MISMATCH');return
                log_event('SIPIS_REGISTER_RETRANSMIT_EPOCH')
            else:
                if reg_kind!='query' and not register_order_history_healthy():
                    resp=make_register_temporary_failure(head)
                    if resp: s6.sendto(resp,addr)
                    log_event('SIPIS_REGISTER_ORDER_HISTORY_UNHEALTHY_503')
                    return
                if not register_order_accept(callid,cseq_num,reg_kind,tx_identity):
                    log_event('SIPIS_REGISTER_STALE_CSEQ_REJECTED')
                    return
                if existing or len(register_candidates)>=REGISTER_CANDIDATE_MAX:
                    resp=make_register_temporary_failure(head)
                    if resp:s6.sendto(resp,addr)
                    log_event('SIPIS_REGISTER_CANDIDATE_CAPACITY_OR_COLLISION')
                    return
                oi=register_order_effective_item(callid) or {}
                already=(oi.get('authenticated') and oi.get('accepted')==cseq_num and oi.get('identity_key')==normalize_register_identity(tx_identity))
                if already and oi.get('request_fingerprint')!=hashlib.sha256(head.encode()).hexdigest():
                    log_event('SIPIS_REGISTER_RETRANSMIT_CONTENT_MISMATCH');return
                if reg_kind!='query' and not already:register_epoch+=1
                candidate_epoch=oi['epoch'] if already else register_epoch
                register_candidates[branch]={
                    'epoch':candidate_epoch,
                    'request_fingerprint':hashlib.sha256(head.encode()).hexdigest(),
                    'tx_identity':tx_identity,
                    'addr':addr,
                    'contact':c,
                    'rinstance':req_ri,
                    'callid':callid,
                    'cseq':cseq_num,
                    'cseq_method':cseq_method,
                    'kind':reg_kind,
                    'requested_expires':reg_expiry,
                    'unregister_all':bool(re.search(r'(?im)^Contact:\s*\*\s*$',head)
                                          and reg_kind=='unregister'),
                    'created':time.monotonic(),
                }

    head=add_top_via(head,f'Via: SIP/2.0/UDP {LOCAL_CONTACT};rport;branch={branch}')

    if method=='REGISTER':
        use_ri=req_ri
        localc=f'sip:{CONFIG.account}@{LOCAL_CONTACT}'+(f';rinstance={use_ri}' if use_ri else '')
        head=re.sub(r'(?im)^Contact:\s*<[^>]+>',f'Contact: <{localc}>',head)
    else:
        head=set_request_uri(head,target_uri)

    s4.sendto(fix_cl(head,body).encode(),send_dest)
    log_event('S6_A4_REQ')


def register_response_identity_ok(head,addr,candidate,branch):
    cseq,method=extract_cseq(head)
    vias=re.findall(r'(?im)^Via:[^\r\n]+',head)
    top=top_via_identity(vias[0]) if vias else ('','')
    return (addr==ASTERISK and method=='REGISTER' and cseq==candidate.get('cseq')
            and extract_callid(head)==candidate.get('callid')
            and len(re.findall(r'(?im)^Call-ID:',head))==1
            and top==(LOCAL_CONTACT,branch))

def asterisk_to_sipis(data,addr):
    global sipis_deadline,sipis_addr,sipis_contact,rinstance,sipis_binding_callid
    head,body=split_msg(data)
    first=head.split('\r\n',1)[0]

    if first.startswith('SIP/2.0'):
        invite_match=mark_invite_response(head,addr)
        if invite_match is False:
            log_event('INVITE_RESPONSE_DROP_TRACKED_MISMATCH')
            return
        m=re.search(r'(?im)^Via:.*branch=(z9hG4bKzv4[^;\s]+)',head)
        branch=m.group(1) if m else None
        dest=None
        route_family=None
        candidate=None
        item=None
        if branch:
            with lock:pre_candidate=register_candidates.get(branch)
            if pre_candidate and not register_response_identity_ok(head,addr,pre_candidate,branch):
                log_event('SIPIS_REGISTER_RESPONSE_IDENTITY_MISMATCH');return
            mark_req_route_final(head)
            bye_match=mark_bye_response_checked(head,addr)
            if bye_match is False:
                log_event('BYE_RESPONSE_DROP_TRACKED_MISMATCH')
                return
            route_key,item=find_req_route_for_response(head)
            with lock:
                candidate=register_candidates.get(branch)
            if item:
                route_family=item[0]
                dest=item[1]
        if candidate:
            cseq_num,cseq_method=extract_cseq(head)
            status_m=re.match(r'SIP/2.0\s+(\d{3})',first,re.I)
            status=int(status_m.group(1)) if status_m else 0
            identity_ok=(addr==ASTERISK and cseq_method=='REGISTER'
                         and cseq_num==candidate.get('cseq')
                         and extract_callid(head)==candidate.get('callid'))
            if not identity_ok:
                log_event('SIPIS_REGISTER_RESPONSE_IDENTITY_MISMATCH')
            elif 200 <= status < 300:
                global sipis_addr,sipis_contact,rinstance,sipis_expires_at
                global sipis_generation,sipis_committed_epoch,binding_commit_epoch
                with lock:
                    register_candidates.pop(branch,None)
                    oi=register_order.get(candidate.get('callid')) or {}
                    newest=(candidate['kind']=='query' or
                            (candidate['epoch']>register_confirmed_epoch and
                             register_order_accept(candidate.get('callid'),candidate.get('cseq'),candidate['kind'],candidate.get('tx_identity'))))
                if not newest:
                    log_event('SIPIS_REGISTER_OLD_2XX_IGNORED')
                elif candidate['kind']=='query':
                    log_event('SIPIS_REGISTER_QUERY_CONFIRMED_KEEP_EXISTING')
                elif candidate['kind']=='unregister':
                    if commit_authenticated_register(candidate):
                        log_event('SIPIS_UNREGISTER_CONFIRMED')
                    else:
                        log_event('SIPIS_UNREGISTER_BINDING_MISMATCH_KEEP_EXISTING')
                        if not register_order_history_healthy():
                            packet=make_register_temporary_failure(head)
                            if packet:head,body=split_msg(packet);status=503;first=head.split('\r\n',1)[0]
                else:
                    granted=own_contact_expiry(head,candidate)
                    if granted is None:
                        log_event('SIPIS_REGISTER_2XX_OWN_BINDING_AMBIGUOUS_KEEP_EXISTING')
                    elif granted <= 0:
                        log_event('SIPIS_REGISTER_2XX_ZERO_EXPIRY_KEEP_EXISTING')
                    elif not candidate.get('contact'):
                        log_event('SIPIS_REGISTER_2XX_NO_SOURCE_CONTACT_KEEP_EXISTING')
                    elif commit_authenticated_register(candidate,granted):
                        log_event('SIPIS_REGISTER_CONFIRMED_GENERATION')
                        safe_message_queue_tick()
                    else:
                        packet=make_register_temporary_failure(head)
                        if packet:head,body=split_msg(packet);status=503;first=head.split('\r\n',1)[0]
                        log_event('SIPIS_REGISTER_LOCAL_COMMIT_FAILED_503')
            elif status >= 300:
                with lock:
                    register_candidates.pop(branch,None)
                log_event('SIPIS_REGISTER_NOT_CONFIRMED')
        head=remove_top_relay_via(head,'z9hG4bKzv4')
        if re.search(r'(?im)^Content-Type:\s*application/sdp',head):
            if route_family=='v4' and dest and peer_allowed(dest, CONFIG.handset_sources):
                log_event('SDP_HOME_LAN_DIRECT')
            else:
                body=rewrite_home_sdp(body)
        if dest is None:
            # An unmatched response has no trustworthy original destination.
            # Never substitute the latest SIPIS registration for a missing transaction.
            log_event('SIP_RESPONSE_UNMATCHED_ROUTE_DROP')
            return
        if dest:
            if route_family=='v4' and re.search(r'(?im)^CSeq:\s*\d+\s+INVITE',head):
                head=re.sub(r'(?im)^Contact:\s*<[^>]+>',
                            f'Contact: <sip:asterisk@{CONFIG.advertise_contact}>',head)
            packet=fix_cl(head,body).encode()
            if candidate and status >= 200:
                outcome='2xx' if 200 <= status < 300 else 'non2xx'
                with lock:
                    register_tombstone_put(candidate,outcome,status,packet,dest)
            if route_family=='v4':
                s4.sendto(packet,dest)
                log_event('A4_V4CLIENT_RESP')
            else:
                s6.sendto(packet,dest)
                log_event('A4_S6_RESP')
        return

    method=first.split(' ',1)[0]
    if method=='MESSAGE' and os.path.exists(MESSAGE_ADMISSION_GUARD):
        try:
            meta=validate_upstream_message(head,body)
            s4.sendto(make_message_accept_response(meta,503,'Service Unavailable'),ASTERISK)
        except Exception:
            pass
        log_event('A4_MESSAGE_ADMISSION_DISABLED')
        return
    callid=extract_callid(head)
    route=None
    if callid:
        with lock:
            route=dialog_routes.get(callid)
    # Initial INVITE must use the current registration, not a stale Call-ID route.
    if method=='INVITE' and not re.search(r'(?im)^To:[^\r\n]*;\s*tag=',head):
        route=None

    if route and route[0]=='v4':
        touch_dialog(callid)
        _fam,current_dest,remote_contact,_ts=route
        current_target=remote_contact or f'sip:{CONFIG.account}@{current_dest[0]}:{current_dest[1]}'
        tx=None
        relation='not-applicable'
        if method in ('INVITE','CANCEL','ACK'):
            tx,relation=resolve_invite_request(
                'asterisk-to-v4',head,'z9hG4bKzv4a',
                current_dest=current_dest,current_uri=current_target)
            if method=='CANCEL' and tx is None:
                log_event('INVITE_TX_UNMATCHED_CANCEL_ASTERISK_TO_V4')
                return
        if tx is not None:
            dest=tx['dest']
            target=tx['target_uri']
            branch=tx['downstream_branch']
        else:
            dest=current_dest
            target=current_target
            branch=mkbranch('z9hG4bKzv4a',head)
            if method=='ACK':
                log_event('INVITE_TX_INDEPENDENT_ACK_ASTERISK_TO_V4')

        if method=='BYE':
            btx,brelation=resolve_bye_request('asterisk-to-v4',head,current_dest,current_target)
            if btx:
                dest=btx['dest']; target=btx['target_uri']; branch=btx['branch']
                relation=brelation
        head=set_request_uri(head,target)
        head=add_top_via(head,f'Via: SIP/2.0/UDP {LOCAL_CONTACT};rport;branch={branch}')
        s4.sendto(fix_cl(head,body).encode(),dest)
        log_event('A4_V4CLIENT_REQ')
        if method=='BYE':
            mark_dialog_terminating(callid)
        return

    if method=='MESSAGE':
        if not CONFIG.message_queue:
            try:
                meta = validate_upstream_message(head, body)
                s4.sendto(make_message_accept_response(meta, 403, 'Forbidden'), ASTERISK)
            except ValueError:
                pass
            return
        try:
            job_id,_created,response=accept_async_message(head,body)
        except ValueError as e:
            log_event('A4_MESSAGE_REJECT')
            try:
                meta=validate_upstream_message(head,body)
                response=make_message_accept_response(meta,400,'Bad Request')
            except Exception:
                return
            s4.sendto(response,ASTERISK)
            return
        except OverflowError:
            log_event('A4_MESSAGE_QUEUE_FULL')
            try:
                meta=validate_upstream_message(head,body)
                s4.sendto(make_message_accept_response(meta,503,'Service Unavailable'),ASTERISK)
            except Exception:
                pass
            return
        except sqlite3.Error as e:
            log_event('A4_MESSAGE_QUEUE_ERROR')
            try:
                meta=validate_upstream_message(head,body)
                s4.sendto(make_message_accept_response(meta,503,'Service Unavailable'),ASTERISK)
            except Exception:
                pass
            return
        s4.sendto(response,ASTERISK)
        log_event('A4_MESSAGE_ACCEPTED_JOB')
        safe_message_queue_tick()
        return

    if handle_no_route_transaction(head):
        return
    tx=None
    relation='not-applicable'
    if route and route[0]=='v6':
        _fam,current_dest,current_uri,_ts=route
    else:
        current_dest=sipis_addr if sipis_registration_valid() else None
        current_uri=sipis_contact if sipis_registration_valid() else None
    if method in ('INVITE','CANCEL','ACK'):
        tx,relation=resolve_invite_request(
            'asterisk-to-v6',head,'z9hG4bKzv6',
            current_dest=current_dest,current_uri=current_uri)
        if method=='CANCEL' and tx is None:
            reject_no_route(head)
            return

    if tx is not None:
        send_dest=tx['dest']
        target_uri=tx['target_uri']
        branch=tx['downstream_branch']
        if method=='INVITE' and relation=='new' and callid:
            ensure_v6_dialog_candidate(callid,send_dest,target_uri)
    else:
        if current_dest is None or current_uri is None:
            if sipis_addr or sipis_contact:
                clear_sipis_state('expired-before-new-request')
            reject_no_route(head)
            return
        send_dest=current_dest
        target_uri=current_uri
        branch=mkbranch('z9hG4bKzv6',head)
        if method=='ACK':
            log_event('INVITE_TX_INDEPENDENT_ACK_ASTERISK_TO_V6')

    if method=='BYE':
        btx,brelation=resolve_bye_request('asterisk-to-v6',head,current_dest,current_uri,addr)
        if btx:
            send_dest=btx['dest']; target_uri=btx['target_uri']; branch=btx['branch']
            relation=brelation
    head=set_request_uri(head,target_uri)
    head=add_top_via(head,f'Via: SIP/2.0/UDP [{ALT6}]:{V6_LISTEN[1]};rport;branch={branch}')
    head=re.sub(r'(?im)^Contact:\s*<[^>]+>',f'Contact: <sip:asterisk@[{ALT6}]:{V6_LISTEN[1]}>',head)

    if method=='INVITE':
        body = rewrite_home_sdp(body)
    packet=fix_cl(head,body).encode()
    s6.sendto(packet,send_dest)
    log_event('A4_S6_REQ')


def dispatch_datagram(s,data,addr):
    if not is_stun_packet(data):
        if len(data)>65507:
            raise ValueError('oversize SIP packet')
        head=data.decode('utf-8','strict').split('\r\n\r\n',1)[0]
        if len(re.findall(r'(?im)^CSeq:',head))!=1 or extract_cseq(head)==(None,None):
            raise ValueError('missing or malformed CSeq')
        # Bound every numeric run before any regex int conversion or state write.
        if re.search(r'[0-9]{11}',head):
            # Long opaque identifiers are legal; only numeric protocol fields
            # are bounded by their parsers, so do not reject arbitrary Call-ID.
            for line in head.splitlines():
                if re.match(r'(?i)^(CSeq|Expires|Retry-After|Content-Length):',line):
                    for value in re.findall(r'[0-9]+',line): bounded_uint(value)
    if s is s6:
        if peer_allowed(addr, CONFIG.sipis_sources):
            sipis_to_asterisk(data,addr)
    elif is_stun_packet(data):
        if CONFIG.stun is not None:
            accept_stun_response(data,addr)
    elif addr==ASTERISK:
        asterisk_to_sipis(data,addr)
    elif peer_allowed(addr, CONFIG.handset_sources):
        client4_to_asterisk(data,addr)

def safe_dispatch_datagram(s,data,addr):
    try:
        dispatch_datagram(s,data,addr)
        return True
    except Exception as exc:
        # No payload, Contact, address, or exception message in this diagnostic.
        log_event('DATAGRAM_REJECTED')
        return False




def event_loop():
    while True:
        service_register_projection()
        binding_health_tick()
        service_no_route_transactions()
        safe_message_queue_tick()
        cleanup_register_candidates()
        cleanup_route_state()
        cleanup_bye_transactions()
        r,_,_=select.select([s6,s4],[],[],1)
        for s in r:
            try:
                data,addr=s.recvfrom(65535)
            except OSError as exc:
                log_event('DATAGRAM_RECV_ERROR')
                continue
            safe_dispatch_datagram(s,data,addr)



def claim_state(state_dir, config):
    # A changed relay identity must not replay another deployment's binding or queue.
    record = state_dir / "configuration-id.json"
    canonical = repr(config).encode("utf-8")
    value = {"version": 1, "configuration": hashlib.sha256(canonical).hexdigest()}
    try:
        existing = json.loads(read_private(record, 1024))
    except FileNotFoundError:
        if any(path.name != ".relay.lock" for path in state_dir.iterdir()):
            raise ValueError("expected an empty relay state directory")
        atomic_json(record, value)
        return
    if existing != value:
        raise ValueError("relay configuration changed; use a separate state directory")


def serve(config, state_dir):
    global s4, s6
    state_dir = private_directory(state_dir)
    with ExitStack() as stack:
        lockfd = os.open(state_dir / ".relay.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        lockfile = stack.enter_context(os.fdopen(lockfd, "r+b"))
        lockinfo = os.fstat(lockfile.fileno())
        if (not stat.S_ISREG(lockinfo.st_mode) or lockinfo.st_uid != os.geteuid()
                or stat.S_IMODE(lockinfo.st_mode) != 0o600):
            raise ValueError("unsafe relay lock")
        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        claim_state(state_dir, config)
        configure(config, state_dir)
        s6 = stack.enter_context(socket.socket(socket.AF_INET6, socket.SOCK_DGRAM))
        s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s6.bind(V6_LISTEN)
        s4 = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        s4.bind(V4_LISTEN)
        restore_sipis_state()
        load_register_order_state()
        if config.stun:
            threading.Thread(target=bridge_stun_keepalive, daemon=True).start()
        if config.rtp_interface:
            threading.Thread(target=stun_sniffer, daemon=True).start()
        log_event("RELAY_READY")
        event_loop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--listen", action="store_true", help="enable the relay; otherwise check config only")
    args = parser.parse_args()
    if args.listen and not args.state_dir:
        parser.error("--listen requires --state-dir")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.umask(0o077)
    try:
        config = sipis_config.load(args.config)
        if args.listen:
            serve(config, args.state_dir)
        else:
            log_event("RELAY_CONFIG_VALID")
    except (OSError, ValueError, TypeError, sqlite3.Error):
        log_event("RELAY_START_FAILED")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
