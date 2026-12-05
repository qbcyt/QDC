"""Basic pattern regression scanner, not a complete security audit."""
from pathlib import Path
import re
import subprocess
import sys

PATTERNS = {
    "numeric address": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    "phone-like": r"(?<!\d)(?:\+?\d[ -]?){9,15}(?!\d)",
    "user path": r"/(?:Users|home)/[^/\s]+",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "credential": r"(?i)\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})",
    "mac address": r"(?i)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}",
    "email": r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
}
def main():
    root=Path(__file__).resolve().parent.parent
    names=subprocess.check_output(["git","ls-files","-z"],cwd=root).decode().split("\0")
    errors=[]
    for name in filter(None,names):
        path=root/name
        if path.is_symlink() or path.suffix in {".db",".sqlite",".sqlite3",".wav",".pcm",".pem",".key",".log",".zip"} or (path.name==".env" or path.suffix==".env"):
            errors.append((name,"prohibited file"));continue
        try:
            data=path.read_text()
        except (OSError,UnicodeError):
            errors.append((name,"non-text or unreadable"));continue
        for kind,pattern in PATTERNS.items():
            if re.search(pattern,data):
                errors.append((name,kind))
    for name,kind in errors:
        print(name,kind)
    print("Privacy pattern scan:",len(errors),"findings")
    return bool(errors)

if __name__=="__main__":
    sys.exit(main())
