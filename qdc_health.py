"""Read-only checks of the portable component listeners; no credentials or caller data."""
import argparse
import json
import socket
import sys
from concurrent.futures import ThreadPoolExecutor

DEFAULTS={"voice":5004,"contacts":19040,"relay":19036}

def probe(port,timeout=1.0):
    try:
        with socket.create_connection(("localhost",port),timeout=timeout):
            return True
    except OSError:
        return False

def check(ports,probe_fn=probe):
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(probe_fn,ports.values()))
    return dict(zip(ports,results))

def main():
    parser=argparse.ArgumentParser(description="QDC loopback TCP readiness only")
    for name,port in DEFAULTS.items():
        parser.add_argument("--"+name,type=int,default=port)
    args=parser.parse_args()
    ports=vars(args)
    if any(not 1<=port<=65535 for port in ports.values()):
        parser.error("invalid port")
    result=check(ports)
    print(json.dumps({"checks":result,"scope":"tcp_listener_only"},sort_keys=True))
    return 0 if all(result.values()) else 1

if __name__=="__main__":
    sys.exit(main())
