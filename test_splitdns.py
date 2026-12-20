import ipaddress
import socket
import struct
import unittest
from unittest.mock import patch

import qdc_splitdns as dns


class SplitDNS(unittest.TestCase):
    public = str(ipaddress.IPv4Address(0x08080808))
    lines = ["[endpoint]", "media_address=ignored", "[transport-udp]",
             "external_signaling_address = " + public + " ; comment",
             "external_signaling_port=45060"]

    def test_transport_only(self):
        self.assertEqual(dns.signaling_ip(self.lines), self.public)
        for lines in [self.lines[:-1], self.lines[:3] + self.lines[4:],
                      self.lines + self.lines[3:], self.lines[:-1] + ["external_signaling_port=5060"],
                      self.lines[:3] + ["external_signaling_address=" + str(ipaddress.IPv4Address(1)), self.lines[4]]]:
            with self.assertRaises(ValueError):
                dns.signaling_ip(lines)

    def test_routing(self):
        name = "sip.example.invalid."
        srv = "_sip._udp." + name
        local = str(dns.TAILNET[1])
        remote = str(dns.TAILNET[2])
        lan = str(ipaddress.IPv4Address(0x0a000001))

        def query(host, kind, client):
            packet = struct.pack("!6H", 1, 256, 1, 0, 0, 0) + dns.enc_name(host) + struct.pack("!HH", kind, 1)
            return dns.reply(packet, client)

        with patch.multiple(dns, create=True, NAME=name, SRV=srv, TAILSCALE_LOCAL_IP=local,
                            HOME_LAN_IP=lan, PUBLIC_IP=self.public, _cache={}), patch.object(
                                dns, "_status_curaddr", return_value=(self.public + ":123", True)), patch.object(
                                dns, "HOME_NET", ipaddress.ip_network(lan + "/24", strict=False), create=True):
            self.assertEqual(socket.inet_ntoa(query(name, 1, local)[-4:]), lan)
            self.assertEqual(socket.inet_ntoa(query(name, 1, remote)[-4:]), self.public)
            self.assertTrue(query(srv, 33, local).endswith(struct.pack("!H", dns.PORT) + dns.enc_name(name)))
            self.assertEqual(query("other.invalid.", 1, local)[3] & 15, 5)
            self.assertIsNone(dns.reply(b"bad", local))
