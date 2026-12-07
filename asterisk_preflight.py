"""Read-only Asterisk capability probe. Never dumps configuration or CLI output."""
import argparse
import json
import re
import shutil
import subprocess
import sys

MODULES=("chan_pjsip.so","res_pjsip.so","res_pjsip_registrar.so","res_pjsip_messaging.so",
         "res_agi.so","app_audiosocket.so","res_audiosocket.so","app_exec.so","app_echo.so","func_uuid.so","func_base64.so")
def probe(executable,runner=subprocess.run):
    checks={}
    for name in MODULES+("chan_quectel.so",):
        try:
            r=runner([executable,"-rx","module show like "+name],capture_output=True,text=True,timeout=5)
            checks[name]=r.returncode==0 and bool(re.search(r"(?m)^"+re.escape(name)+r"\s+[^\n]*?(?<!Not )\bRunning\b",r.stdout))
        except (OSError,subprocess.TimeoutExpired):
            checks[name]=False
    return checks

def main():
    p=argparse.ArgumentParser(description="Probe loaded modules without changing Asterisk")
    p.add_argument("--require-modem",action="store_true")
    a=p.parse_args()
    executable=shutil.which("asterisk")
    result=probe(executable) if executable else {m:False for m in MODULES+("chan_quectel.so",)}
    required=MODULES+(("chan_quectel.so",) if a.require_modem else ())
    print(json.dumps({"scope":"loaded_modules_only","checks":result,"required_ready":all(result[m] for m in required)},sort_keys=True))
    return 0 if all(result[m] for m in required) else 1

if __name__=="__main__":
    sys.exit(main())
