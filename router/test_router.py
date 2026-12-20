"""Offline integration tests. No root, real nftables or DNS writes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
DNS = "zero-vps-phone-dns-sync"
FW = "zero-vps-phone-fw-sync"
WIFI = "qdc-sipis-wifi-direct"

MOCK = r'''
import hashlib, json, os, sys, time, ipaddress
from pathlib import Path
tool = Path(sys.argv[0]).name
args = sys.argv[1:]
prefix = "2001" + ":db8:"
if tool == "jsonfilter":
    q = args[-1][2:]
    d = json.load(open(args[1]) if args[0] == "-i" else sys.stdin)
    if q == "records[*].id":
        for row in d["records"]:
            print(row["id"])
    else:
        v = d["records"][0][q.split(".")[-1]] if q.startswith("records[0]") else d[q]
        print(json.dumps(v) if isinstance(v,list) else v)
elif tool == "curl":
    if args[-1].endswith("v4.json"):
        print(json.dumps(dict(ip=str(ipaddress.IPv4Address(0xc0000201)),port=7654,
                              verified_at=int(time.time())-int(os.getenv("AGE","0")))))
    elif args[-1].endswith("v6.json"):
        print(json.dumps(dict(ipv6=prefix+":2")))
    else:
        data=json.load(sys.stdin)
        with open("calls","a") as f:
            print(args[-1].split("/dns/")[1],data.get("content",""),file=f)
        row=dict(id="1",content="old",ttl="600",prio="0")
        print(json.dumps(dict(status="SUCCESS",records=[row]*int(os.getenv("ROWS","0")))))
elif tool == "stat":
    print("0" if args[1]=="%u" else "600" if Path(args[-1]).is_file() else "700")
elif tool == "ip":
    print("1: test inet6",prefix+":1/64")
elif tool == "sha256sum":
    print(hashlib.sha256(Path(args[0]).read_bytes() if args else sys.stdin.buffer.read()).hexdigest())
elif tool == "nft":
    if "table" in args:
        for chain in "forward_wan openclash openclash_mangle openclash_mangle_v6 dstnat openclash_dns_redirect".split():
            print("chain",chain,"{")
    elif "chain" in args:
        print('counter comment "zero_vps_phone_in" # handle 7')
    elif args[0]=="-f":
        Path("applied").write_text(Path(args[-1]).read_text())
elif tool not in ("logger","flock"):
    sys.exit(1)
'''


class Router(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        for tool in "curl jsonfilter ip nft stat sha256sum logger flock".split():
            p = self.root / tool
            p.write_text("#!" + sys.executable + "\n" + MOCK)
            p.chmod(0o700)
        for name in (DNS, FW, WIFI, "qdc507-router-common.sh", "qdc507-config.sh", "qdc507-topology.awk"):
            s = (HERE / name).read_text().replace("/usr/libexec/", "./").replace(
                "/var/run/qdc507-router", "./state").replace("/etc/qdc-router.json", "./config")
            (self.root / name).write_text(s)
        cfg = dict(zone="example.test", host="phone", push_host="push.phone",
                   state_base="http://gateway.test", bridge_suffix="00000002", lan_interface="lan",
                   phone_mac=":".join(["02"]*6), bridge_mac=":".join(["04"]*6),
                   fake4=".".join(["198","18","0","0"])+"/16",fake6="2001"+":2::/64",
                   api_key="mock",secret_key="private-test-value")
        (self.root/"config").write_text(json.dumps(cfg))

    def invoke(self, name, *args, code=0, **env):
        p = subprocess.run(["/bin/sh", name, *args], cwd=self.root, text=True, capture_output=True,
                           env=dict(PATH=str(self.root)+":/usr/bin:/bin", **env))
        self.assertEqual(p.returncode,code,p.stderr)
        for value in ("example.test","private-test-value"):
            self.assertNotIn(value,p.stdout+p.stderr)
        return p.stdout

    def test_dns(self):
        self.assertEqual(self.invoke(DNS).count("plan"),4)
        path=self.root/"calls"
        self.assertFalse(path.exists())
        self.invoke(DNS,"--apply")
        calls=path.read_text()
        self.assertEqual(calls.count("create/"),4)
        self.assertIn("0 7654 phone.example.test",calls)
        self.assertIn("0 5060 push.phone.example.test",calls)
        self.invoke(DNS,"--apply")
        self.assertEqual(calls,path.read_text())
        self.invoke(DNS,"--apply","--force",ROWS="1")
        self.assertEqual(path.read_text().count("editByNameType/"),4)
        self.invoke(DNS,"--apply","--force",ROWS="2",code=65)
        self.invoke(DNS,"--apply",AGE="200",code=75)

    def test_rules(self):
        applied=self.root/"applied"
        self.assertIn("forward_wan",self.invoke(FW))
        self.assertIn("qdc_phone_apns_direct_v2",self.invoke(WIFI))
        self.assertFalse(applied.exists())
        self.invoke(FW,"--apply")
        self.assertIn("delete rule inet fw4 forward_wan handle 7",applied.read_text())
        self.assertIn("udp dport 5060",applied.read_text())
        self.invoke(WIFI,"--apply")
        self.assertIn("@qdc_acrobits6",applied.read_text())
        (self.root/"state/maintenance").touch()
        self.invoke(WIFI,"--apply",code=75)


if __name__ == "__main__":
    unittest.main()
