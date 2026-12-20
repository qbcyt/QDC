import ipaddress
import unittest
from unittest.mock import patch

import sipis_relay as relay
from sipis_config import from_dict


# Synthetic loopback endpoints. These tests never send network traffic.
LOCAL = str(ipaddress.IPv4Address(0x7f000001))
LOCAL6 = str(ipaddress.IPv6Address(1))


class BackupTest(unittest.TestCase):
    config = dict(listen_v4=[LOCAL, 5060], listen_v6=[LOCAL6, 5060],
                  asterisk=[LOCAL, 5061], account="test",
                  sipis_sources=[LOCAL6 + "/128"], stun=[LOCAL, 3478])

    def test_config(self):
        self.assertIsNone(from_dict(self.config).stun_backup)
        with self.assertRaises(ValueError):
            from_dict(dict(self.config, stun_backup=self.config["stun"]))
        with self.assertRaises(ValueError):
            from_dict(dict(self.config, stun=None, stun_backup=[LOCAL, 3479]))
        self.assertEqual(from_dict(dict(self.config, stun_backup=[LOCAL, 3479])).stun_backup,
                         (LOCAL, 3479))

    def test_timeout_and_confirmation(self):
        primary = dict(name="active", addr=(LOCAL, 3478))
        backup = dict(name="backup", addr=(LOCAL, 3479))
        mapping = (LOCAL, 5000)
        for previous, peer, expected in [(mapping, backup, True), (None, backup, False),
                                         ((mapping[0], 5001), backup, False), (mapping, primary, False)]:
            with self.subTest(previous=previous, peer=peer), patch.multiple(
                    relay, create=True, BRIDGE_STUN_ACTIVE=primary, BRIDGE_STUN_BACKUP=backup,
                    BRIDGE_STUN_OBSERVE=[backup], pending_stun={}, stun_active_mapping=previous,
                    stun_active_failures=0, stun_active_last_success=None), patch.object(
                    relay, "save_bridge_v4_state") as save, patch.object(relay, "parse_stun_response") as parse:
                tx = relay.new_stun_transaction(primary, "active")
                relay.pending_stun[tx]["deadline"] = 0
                relay.service_stun_transactions()
                confirm, = relay.pending_stun
                parse.return_value = confirm, mapping
                relay.accept_stun_response(b"", peer["addr"])
                self.assertEqual(save.called, expected)
                self.assertEqual(relay.stun_active_failures, 0 if expected else 1)
                self.assertEqual(relay.stun_active_mapping, previous)
