"""Behavior checks for the authenticated smoke HTTP boundary."""

import importlib.util
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from unittest import mock

spec = importlib.util.spec_from_file_location("page_smoke", Path(__file__).with_name("page_smoke.py"))
page_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(page_smoke)


class FetchSchemeTests(unittest.TestCase):
    def test_rejects_local_file_urls_before_transport(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "synthetic.txt"
            artifact.write_text("synthetic smoke fixture", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"HTTP\(S\) on loopback"):
                page_smoke._fetch(artifact.as_uri(), "synthetic-session", "sessionid")

    def test_rejects_non_loopback_hosts_before_transport(self):
        with self.assertRaisesRegex(ValueError, r"HTTP\(S\) on loopback"):
            page_smoke._fetch("https://example.invalid/page", "synthetic-session", "sessionid")


class RedirectTests(unittest.TestCase):
    def test_rejects_redirect_before_forwarding_session_cookie(self):
        """A loopback response cannot redirect an authenticated probe elsewhere."""

        class RedirectHandler(BaseHTTPRequestHandler):
            target_requests = 0

            def do_GET(self):
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/target")
                    self.end_headers()
                    return
                type(self).target_requests += 1
                self.send_response(200)
                self.end_headers()

            def log_message(self, _format, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as raised:
                page_smoke._fetch(f"http://127.0.0.1:{server.server_port}/start", "synthetic-session", "sessionid")
            self.assertEqual(raised.exception.code, 302)
            self.assertEqual(RedirectHandler.target_requests, 0)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


class _PageHandler(BaseHTTPRequestHandler):
    """Serve one localized page and record each Cookie header it receives."""

    cookies: ClassVar[list[str | None]] = []

    def do_GET(self):
        type(self).cookies.append(self.headers.get("Cookie"))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'<html lang="en"><body>synthetic page</body></html>')

    def log_message(self, _format, *_args):
        return


class SessionArgumentTests(unittest.TestCase):
    def test_session_value_is_read_from_the_file(self):
        _PageHandler.cookies = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                session_file = Path(directory) / "session"
                session_file.write_text("synthetic-session\n", encoding="utf-8")
                argv = ["page_smoke.py", "--base", f"http://127.0.0.1:{server.server_port}"]
                argv += ["--session-file", str(session_file), "--paths", "/"]
                with mock.patch("sys.argv", argv), mock.patch("sys.stdout"):
                    self.assertEqual(page_smoke.main(), 0)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        self.assertEqual(_PageHandler.cookies, ["sessionid=synthetic-session"])

    def test_session_value_argument_is_refused(self):
        argv = ["page_smoke.py", "--base", "http://127.0.0.1:1", "--paths", "/", "--session", "synthetic-session"]
        with mock.patch("sys.argv", argv), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
            page_smoke.main()
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
