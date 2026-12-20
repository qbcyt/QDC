"""Optional single-name SIP DNS for a trusted Tailscale network."""
import ipaddress
import json
import os
import re
import socket
import socketserver
import struct
import subprocess
import threading
import time

TTL = 5
PORT = 45060
DECISION_CACHE_SECONDS = 2.0
PING_TIMEOUT = '350ms'
PING_COUNT = '2'
TAILNET = ipaddress.IPv4Network((0x64400000, 10))
_cache = {}
_cache_lock = threading.Lock()


def signaling_ip(lines, transport='transport-udp'):
    section = None
    values = {}
    for raw in lines:
        line = raw.partition(';')[0].strip()
        if line.startswith('['):
            section = line.split(']', 1)[0][1:].strip()
            continue
        if section != transport:
            continue
        key, sep, value = line.partition('=')
        key = key.strip().lower()
        if sep and key in ('external_signaling_address', 'external_signaling_port'):
            if key in values:
                raise ValueError('ambiguous transport setting')
            values[key] = value.strip()
    if values.get('external_signaling_port') != str(PORT):
        raise ValueError('public SIP port mismatch')
    addr = ipaddress.IPv4Address(values.get('external_signaling_address', ''))
    if not addr.is_global or addr.is_multicast:
        raise ValueError('expected public SIP IPv4')
    return str(addr)

def configure():
    global NAME, SRV, PORT, HOME_LAN_IP, HOME_NET, PUBLIC_IP, TAILSCALE_LOCAL_IP
    NAME = os.environ['QDC_SIP_NAME'].lower().rstrip('.') + '.'
    SRV = '_sip._udp.' + NAME
    if len(SRV) > 254 or not all(re.fullmatch(r'[a-z0-9-]{1,63}', label)
                                 for label in NAME[:-1].split('.')):
        raise ValueError('invalid SIP name')
    PORT = int(os.environ['QDC_SIP_PORT'])
    if not 1 <= PORT <= 65535:
        raise ValueError('invalid SIP port')
    home = ipaddress.IPv4Interface(os.environ['QDC_LAN_CIDR'])
    if not home.ip.is_private or home.ip.is_loopback or home.network.prefixlen < 8:
        raise ValueError('expected a private LAN interface')
    HOME_LAN_IP, HOME_NET = str(home.ip), home.network
    with open(os.environ['QDC_TRANSPORT_FILE'], encoding='utf-8') as stream:
        PUBLIC_IP = signaling_ip(stream, os.getenv('QDC_TRANSPORT', 'transport-udp'))
    local = subprocess.check_output(['/usr/bin/tailscale', 'ip', '-4'], text=True, timeout=3)
    addr = ipaddress.IPv4Address(local.strip())
    if addr not in TAILNET:
        raise ValueError('expected Tailscale interface')
    TAILSCALE_LOCAL_IP = str(addr)


def _home_v6_nets():
    try:
        raw = subprocess.check_output(
            ['/usr/sbin/ip', '-j', '-6', 'addr', 'show', 'dev', os.environ['QDC_LAN_INTERFACE'], 'scope', 'global'],
            text=True, timeout=1.0,
        )
        data = json.loads(raw)
    except Exception:
        return []
    out = []
    seen = set()
    for iface in data:
        for a in iface.get('addr_info', []):
            if a.get('family') != 'inet6':
                continue
            try:
                net = ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False)
            except Exception:
                continue
            key = str(net)
            if key not in seen:
                seen.add(key)
                out.append(net)
    return out


def _split_endpoint_host(endpoint):
    if endpoint.startswith('['):
        return endpoint[1:].split(']', 1)[0]
    return endpoint.rsplit(':', 1)[0]


def _status_curaddr(client_ip):
    try:
        data = json.loads(subprocess.check_output(
            ['/usr/bin/tailscale', 'status', '--json'], text=True, timeout=1.0))
    except Exception:
        return None, False
    for peer in data.get('Peer', {}).values():
        if client_ip in peer.get('TailscaleIPs', []):
            return peer.get('CurAddr') or None, bool(peer.get('Online'))
    return None, False


def _curaddr_home(curaddr):
    if not curaddr:
        return None
    try:
        host = _split_endpoint_host(curaddr)
        ip = ipaddress.ip_address(host)
    except Exception:
        return None
    if ip.version == 4:
        return ip in HOME_NET
    nets = _home_v6_nets()
    return any(ip in n for n in nets)


def _ping_path(client_ip):
    try:
        cp = subprocess.run(
            ['/usr/bin/tailscale', 'ping', '--c', PING_COUNT, '--timeout', PING_TIMEOUT,
             '--until-direct=true', client_ip],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1.2,
            check=False,
        )
        text = cp.stdout or ''
    except Exception:
        return None, 'ping-failed'

    home = None
    via = 'unknown'
    for line in text.splitlines():
        if 'via DERP(' in line:
            via = 'derp'
        m = re.search(r'\bvia ([0-9]+(?:\.[0-9]+){3}):\d+', line)
        if not m:
            continue
        via_ip = m.group(1)
        via = via_ip
        try:
            if ipaddress.ip_address(via_ip) in HOME_NET:
                home = True
                break
            home = False
        except ValueError:
            pass
    return home, via


def answer_ip(client_ip):
    # PUSH-SAFE: keep foreground and SIPIS on the same public registrar.
    # Local self-test should exercise the direct/LAN answer without probing itself.
    if client_ip == TAILSCALE_LOCAL_IP:
        return HOME_LAN_IP, 'home-lan', 'self'

    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(client_ip)
        if cached and now - cached[0] < DECISION_CACHE_SECONDS:
            return cached[1], cached[2], cached[3]

    # Only Tailnet clients can ever be direct. Unknown/non-Tailnet clients fail safe to VPS.
    try:
        src = ipaddress.ip_address(client_ip)
        is_tailnet = src.version == 4 and src in TAILNET
    except ValueError:
        is_tailnet = False

    if not is_tailnet:
        result = (PUBLIC_IP, 'public-vps', 'non-tailnet')
    else:
        curaddr, online = _status_curaddr(client_ip)
        cur_home = _curaddr_home(curaddr)
        if online and cur_home is True:
            result = (HOME_LAN_IP, 'home-lan', 'live-path')
        elif online and cur_home is False:
            result = (PUBLIC_IP, 'public-vps', 'live-path')
        else:
            home, via = _ping_path(client_ip)
            if home is True:
                result = (HOME_LAN_IP, 'home-lan', 'ping-home')
            else:
                result = (PUBLIC_IP, 'public-vps', via)

    with _cache_lock:
        _cache[client_ip] = (now, *result)
    return result


def parse_question(data):
    if len(data) < 12 or data[2] & 0xf8 or data[4:6] != b'\x00\x01':
        raise ValueError('short')
    off = 12
    labels = []
    while True:
        if off >= len(data):
            raise ValueError('bad qname')
        n = data[off]
        off += 1
        if n == 0:
            break
        if n & 0xC0:
            raise ValueError('compressed qname unsupported')
        if off + n > len(data):
            raise ValueError('bad label')
        labels.append(data[off:off+n].decode('ascii'))
        off += n
    if off + 4 > len(data):
        raise ValueError('short q')
    qtype, qclass = struct.unpack('!HH', data[off:off+4])
    off += 4
    return '.'.join(labels).lower() + '.', qtype, qclass, off


def enc_name(name):
    out = b''
    for label in name.rstrip('.').split('.'):
        b = label.encode('ascii')
        out += bytes([len(b)]) + b
    return out + b'\x00'


def reply(data, client_ip):
    try:
        qname, qtype, qclass, qend = parse_question(data)
    except Exception:
        return None
    txid = data[:2]
    q = data[12:qend]
    answers = []
    rcode = 0

    if qclass == 1 and qname == NAME and qtype in (1, 255):
        ip, mode, via = answer_ip(client_ip)
        rdata = socket.inet_aton(ip)
        answers.append(b'\xc0\x0c' + struct.pack('!HHIH', 1, 1, TTL, len(rdata)) + rdata)
    elif qclass == 1 and qname == SRV and qtype in (33, 255):
        rdata = struct.pack('!HHH', 0, 0, PORT) + enc_name(NAME)
        answers.append(b'\xc0\x0c' + struct.pack('!HHIH', 33, 1, TTL, len(rdata)) + rdata)
    elif qname in (NAME, SRV):
        pass
    else:
        rcode = 5

    flags = 0x8400 | rcode
    hdr = txid + struct.pack('!HHHHH', flags, 1, len(answers), 0, 0)
    return hdr + q + b''.join(answers)


class UDP(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        out = reply(data, self.client_address[0])
        if out:
            sock.sendto(out, self.client_address)


class TCP(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(4)
        h = self.request.recv(2, socket.MSG_WAITALL)
        if len(h) != 2:
            return
        n = struct.unpack('!H', h)[0]
        data = b''
        while len(data) < n:
            c = self.request.recv(n - len(data))
            if not c:
                return
            data += c
        out = reply(data, self.client_address[0])
        if out:
            self.request.sendall(struct.pack('!H', len(out)) + out)


def main():
    configure()
    class U(socketserver.ThreadingUDPServer):
        def verify_request(self, request, client_address):
            return ipaddress.IPv4Address(client_address[0]) in TAILNET
    class T(socketserver.ThreadingTCPServer):
        def verify_request(self, request, client_address):
            return ipaddress.IPv4Address(client_address[0]) in TAILNET
    u = U((TAILSCALE_LOCAL_IP, 53), UDP)
    t = T((TAILSCALE_LOCAL_IP, 53), TCP)
    threading.Thread(target=t.serve_forever, daemon=True).start()
    u.serve_forever()


if __name__ == '__main__':
    main()
