import unittest
from unittest.mock import patch

from demo import detect_zero, walkthrough
from dtmf_inband import synthetic_digit


class OfflineDemo(unittest.TestCase):
    @patch("socket.socket", side_effect=AssertionError("network access"))
    def test_walkthrough(self, socket_mock):
        self.assertEqual(list(walkthrough()), [
            ("Known caller", "human"),
            ("Unknown caller", "assistant"),
            ("Simulated assistant (local policy)", "您好，是送件还是上门取件呢？"),
            ("Key 0 detected", "request human handoff"),
            ("Missing contacts", "human"),
            ("UTF-8 SMS", "6 characters, 10 bytes"),
        ])
        socket_mock.assert_not_called()

    def test_other_key_and_silence(self):
        self.assertFalse(detect_zero(synthetic_digit(697, 1209)))
        self.assertFalse(detect_zero(bytes(320 * 10)))
