"""Google Cloud SQL IAM adapter implementing DBAuth protocol."""

from __future__ import annotations

import logging

import google.auth as google_auth
import google.auth.transport.requests as google_auth_transport

from cloud.exceptions import CloudDBAuthError

logger = logging.getLogger(__name__)


class GCPDBAuth:
    """Cloud SQL IAM database auth implementation.

    For PostgreSQL IAM auth on Cloud SQL, the access token is presented as the
    password when opening the database connection.
    """

    @staticmethod
    def generate_auth_token(
        hostname: str,
        port: int,
        username: str,
    ) -> str:
        del hostname, port, username
        logger.debug("generate_auth_token: generating Cloud SQL IAM token")
        try:
            credentials, _project = google_auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            request = google_auth_transport.Request()
            credentials.refresh(request)
            token = getattr(credentials, "token", None)
            if not token:
                raise CloudDBAuthError("Google credentials did not return an access token")
            return str(token)
        # credential suppliers can put proof in exception text; class name only
        except Exception as exc:  # noqa: BLE001
            # Native credential suppliers can include proof in their errors.
            # Neither log the provider exception nor expose its traceback chain.
            logger.error(
                "generate_auth_token: native authentication failed exc_type=%s", type(exc).__name__, exc_info=False
            )
            raise CloudDBAuthError("Failed to generate Cloud SQL IAM auth token") from None
