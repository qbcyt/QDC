import ipaddress
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import asterisk_preflight as pre
import sip_setup

PRIVATE=str(ipaddress.IPv4Address(10<<24|1))
PUBLIC=str(ipaddress.IPv4Address(8<<24|8<<16|8<<8|8))
class SetupTests(unittest.TestCase):
    def test_safe_configuration(self):
        value=sip_setup.render(PRIVATE,5060,"a"*43)
        self.assertIn("context=qdc-handset-restricted",value)
        self.assertIn("auth=qdc-handset-auth",value)
        self.assertIn("allow_transfer=no",value)
        self.assertIn("bind="+PRIVATE+":5060",value)
        with self.assertRaises(ValueError):sip_setup.render(PUBLIC,5060,"a"*43)
        with self.assertRaises(ValueError):sip_setup.render(PRIVATE,5060,"a"*32+"\ncontext=bad")
    def test_exclusive_private_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"sip.conf"
            sip_setup.generate(p,PRIVATE,5060)
            self.assertEqual(p.stat().st_mode&0o777,0o600)
            old=p.read_text()
            with self.assertRaises(FileExistsError):sip_setup.generate(p,PRIVATE,5060)
            self.assertEqual(p.read_text(),old)
    def test_git_directory_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/".git").mkdir()
            with self.assertRaises(ValueError):sip_setup.generate(root/"private.conf",PRIVATE,5060)
            self.assertFalse((root/"private.conf").exists())
    def test_probe_only_running_modules(self):
        def runner(args,**kwargs):
            name=args[-1].split()[-1]
            state="Not Running" if name=="chan_quectel.so" else "Running"
            return subprocess.CompletedProcess(args,0,stdout=f"{name} example 0 {state} core\n",stderr="")
        values=pre.probe("asterisk",runner)
        self.assertTrue(all(values[x] for x in pre.MODULES))
        self.assertFalse(values["chan_quectel.so"])
    def test_unavailable_cli(self):
        def runner(*a,**kw):raise OSError()
        self.assertFalse(any(pre.probe("asterisk",runner).values()))
