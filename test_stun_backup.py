import unittest
from unittest.mock import patch

import sipis_relay as relay
from sipis_config import from_dict


class BackupTest(unittest.TestCase):
    config = dict(listen_v4=["192.0.2.1", 5060], listen_v6=["2001:db8::1", 5060],
                  asterisk=["127.0.0.1", 5060], account="test",
                  sipis_sources=["2001:db8::2/128"], stun=["192.0.2.2", 3478])

    def test_config(self):
        self.assertIsNone(from_dict(self.config).stun_backup)
        with self.assertRaises(ValueError):
            from_dict(dict(self.config, stun_backup=self.config["stun"]))
        with self.assertRaises(ValueError):
            from_dict(dict(self.config, stun=None, stun_backup=["192.0.2.3", 3478]))
        self.assertEqual(from_dict(dict(self.config, stun_backup=["192.0.2.3", 3478])).stun_backup,
                         ("192.0.2.3", 3478))

    def test_timeout_and_confirmation(self):
        primary = dict(name="active", addr=("192.0.2.2", 3478))
        backup = dict(name="backup", addr=("192.0.2.3", 3478))
        mapping = ("198.51.100.2", 5000)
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
