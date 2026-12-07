"""Generate a private lab PJSIP fragment; never modify/reload an Asterisk service."""
import argparse
import ipaddress
import os
from pathlib import Path
import secrets
import string
import sys

# Private RFC1918 IPv4, loopback or carrier-grade private VPN range only.
NETWORKS=tuple(ipaddress.IPv4Network((number,bits)) for number,bits in
               ((10<<24,8),(172<<24|16<<16,12),(192<<24|168<<16,16),(127<<24,8),(100<<24|64<<16,10)))

def render(bind,port,password):
    ip=ipaddress.IPv4Address(bind)
    if not any(ip in network for network in NETWORKS) or ip.is_unspecified:
        raise ValueError("bind must be an explicit private/VPN IPv4 address")
    if not isinstance(port,int) or not 1024<=port<=65535:
        raise ValueError("invalid SIP port")
    if not isinstance(password,str) or len(password)<32 or any(c not in string.ascii_letters+string.digits+"-_" for c in password):
        raise ValueError("invalid generated credential")
    return f"""; QDC isolated lab only. Keep private; never commit.
[qdc-transport]
type=transport
protocol=udp
bind={ip}:{port}

[qdc-handset]
type=endpoint
transport=qdc-transport
context=qdc-handset-restricted
disallow=all
allow=ulaw
auth=qdc-handset-auth
aors=qdc-handset
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes
allow_transfer=no

[qdc-handset-auth]
type=auth
auth_type=userpass
username=qdc-handset
password={password}

[qdc-handset]
type=aor
max_contacts=1
remove_existing=no
qualify_frequency=30
"""

def generate(out,bind,port):
    out=Path(out)
    if out.suffix!=".conf":
        raise ValueError("output must be a configuration fragment")
    parent=out.parent.resolve(strict=True)
    if any((p/".git").exists() for p in (parent,*parent.parents)):
        raise ValueError("do not create credentials inside a Git working tree")
    data=render(bind,port,secrets.token_urlsafe(32))
    # Exclusive creation, never overwrite, never expose password on stdout.
    fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        f.write(data)
    return out

def main():
    p=argparse.ArgumentParser(description="Create a private lab SIP configuration, not a deployment")
    p.add_argument("--bind",required=True)
    p.add_argument("--port",type=int,default=5060)
    p.add_argument("--out",required=True)
    a=p.parse_args()
    try:
        generate(a.out,a.bind,a.port)
    except (OSError,ValueError):
        print("SIP configuration generation failed",file=sys.stderr)
        return 1
    print("Private configuration created; no service modified")
    return 0
if __name__=="__main__":
    sys.exit(main())
