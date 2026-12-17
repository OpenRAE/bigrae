"""Behavior checks for the websocket probe's session argument."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("ws_handshake", Path(__file__).with_name("ws_handshake.py"))
ws_handshake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ws_handshake)

URL = ["ws_handshake.py", "--url", "ws://127.0.0.1:1/ws/notifications/"]


class SessionArgumentTests(unittest.TestCase):
    def test_session_value_is_read_from_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            session_file = Path(directory) / "session"
            session_file.write_text("synthetic-session\n", encoding="utf-8")
            with mock.patch("sys.argv", [*URL, "--session-file", str(session_file)]):
                self.assertEqual(ws_handshake._parse_args().session, "synthetic-session")

    def test_session_value_argument_is_refused(self):
        argv = [*URL, "--session", "synthetic-session"]
        with mock.patch("sys.argv", argv), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
            ws_handshake._parse_args()
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
