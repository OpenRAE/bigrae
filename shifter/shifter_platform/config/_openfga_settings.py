"""OpenFGA runtime binding for the application authorization stack (#2315).

The runtime receives store/model identifiers and paths to mounted secrets.  It
does not receive model/store administration credentials and never publishes a
model. The binding is mandatory after the coordinated S8 activation.
"""

from __future__ import annotations

import os

OPENFGA_API_URL = os.environ.get("OPENFGA_API_URL", "").strip()
OPENFGA_STORE_ID = os.environ.get("OPENFGA_STORE_ID", "").strip()
OPENFGA_MODEL_ID = os.environ.get("OPENFGA_MODEL_ID", "").strip()
OPENFGA_API_TOKEN_FILE = os.environ.get("OPENFGA_API_TOKEN_FILE", "").strip()
OPENFGA_CA_CERT_PATH = os.environ.get("OPENFGA_CA_CERT_PATH", "").strip()
OPENFGA_TIMEOUT_MS = int(os.environ.get("OPENFGA_TIMEOUT_MS", "1500"))
# The server's ListObjects deadline. The chart sets this value and the server's
# OPENFGA_LIST_OBJECTS_DEADLINE from one source, so the provider can prove that a
# list returned before this time is not truncated.
OPENFGA_LIST_OBJECTS_DEADLINE_MS = int(os.environ.get("OPENFGA_LIST_OBJECTS_DEADLINE_MS", "3000"))

__all__ = [
    "OPENFGA_API_TOKEN_FILE",
    "OPENFGA_API_URL",
    "OPENFGA_CA_CERT_PATH",
    "OPENFGA_LIST_OBJECTS_DEADLINE_MS",
    "OPENFGA_MODEL_ID",
    "OPENFGA_STORE_ID",
    "OPENFGA_TIMEOUT_MS",
]
