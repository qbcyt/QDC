"""Loopback FastAGI; exact contact match; fail to human on invalid data."""
import os
import pathlib
import re
import socketserver
import stat

NUMBER=re.compile(r"^\+?[0-9]{7,15}$")
def normalize(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    value=re.sub(r"[ ()-]","",value)
    return value if NUMBER.fullmatch(value) else None

def decision(caller, path):
    try:
        path=pathlib.Path(path)
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode)&0o077:
            return 1
        with path.open("r",encoding="utf-8") as f:
            text=f.read(1048577)
        if len(text)>1048576:
            return 1
        numbers=set()
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            n=normalize(line.strip())
            if n is None:
                return 1
            numbers.add(n)
        n=normalize(caller)
        return int(n in numbers) if n else 1
    except (OSError,ValueError,UnicodeError,TypeError):
        return 1

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        flag=1
        headers={}
        try:
            for _ in range(100):
                line=self.rfile.readline(4097)
                if line in (b"\n",b"\r\n"):
                    flag=decision(headers.get("agi_callerid"),os.getenv("QDC_CONTACTS_FILE",""))
                    break
                if not line or len(line)>4096:
                    raise ValueError()
                key,sep,value=line.partition(b":")
                if not sep or len(key)>60:
                    raise ValueError()
                name=key.decode("ascii")
                if name in headers:
                    raise ValueError()
                headers[name]=value.strip().decode("utf-8")
        except (OSError,ValueError,UnicodeError):
            flag=1
        try:
            self.wfile.write(("SET VARIABLE QDC_CONTACT_HUMAN %d\n"%flag).encode("ascii"))
            self.wfile.flush()
            self.rfile.readline(4097)
        except OSError:
            pass

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True
    request_queue_size=24

if __name__=="__main__":
    with Server(("localhost",int(os.getenv("QDC_CONTACT_PORT","19040"))),Handler) as server:
        server.serve_forever()
