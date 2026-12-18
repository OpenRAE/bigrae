"""Behavior checks for the failure-log redaction filter (#988)."""

import shutil
import subprocess
import unittest
from pathlib import Path

FILTER = Path(__file__).with_name("redact.sed")
SECRET_FIELDS = ("code", "state", "nonce", "access_token", "id_token", "sessionid", "client_secret")


def redact(text: str) -> str:
    sed = shutil.which("sed")
    if sed is None:
        raise AssertionError("sed must be on PATH")
    result = subprocess.run(  # noqa: S603 - resolved sed path and the repository filter
        [sed, "-E", "-f", str(FILTER)], input=text, capture_output=True, text=True, check=True
    )
    return result.stdout


class RedactionTests(unittest.TestCase):
    def test_each_secret_field_is_redacted(self):
        for field in SECRET_FIELDS:
            with self.subTest(field=field):
                line = f'GET /oidc/callback/?{field}=synthetic-secret-value HTTP/1.1" 302\n'
                output = redact(line)
                self.assertNotIn("synthetic-secret-value", output)
                self.assertIn(f"{field}=REDACTED", output)

    def test_every_value_in_a_query_string_is_redacted(self):
        output = redact("/oauth2/token?code=one-secret&state=two-secret&nonce=three-secret\n")
        self.assertEqual(output, "/oauth2/token?code=REDACTED&state=REDACTED&nonce=REDACTED\n")

    def test_quoted_and_cookie_values_end_at_their_delimiter(self):
        output = redact('Cookie: sessionid=cookie-secret; csrftoken=public "client_secret=form-secret"\n')
        self.assertEqual(output, 'Cookie: sessionid=REDACTED; csrftoken=public "client_secret=REDACTED"\n')

    def test_other_log_text_is_kept(self):
        line = "[2026-12-16 10:00:00] GET /health/ 200 worker=1 path=/mission-control/\n"
        self.assertEqual(redact(line), line)


if __name__ == "__main__":
    unittest.main()
