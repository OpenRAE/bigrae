"""Amazon SES transport pieces for the django-ses email backend (ADR-071, #1525).

``shared.email`` owns the send attempt, its deadline, and its classification.
This adapter gives the SES client configuration, routes the signed SES request
through the attempt's deadline session, and reads the SES error code.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Protocol

import requests
from botocore.awsrequest import AWSResponse
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

if TYPE_CHECKING:
    from botocore.awsrequest import AWSPreparedRequest
    from botocore.client import BaseClient


class SESConnection(Protocol):
    """An open django-ses backend; ``connection`` is its SES SDK client."""

    connection: BaseClient


def ses_client_config(timeout: float) -> Config:
    """Return SES client limits of ``timeout`` seconds for connect and read, with SDK retries off.

    The caller is the only retry owner.
    """
    return Config(connect_timeout=timeout, read_timeout=timeout, retries={"total_max_attempts": 1})


def route_through_session(connection: SESConnection, session: requests.Session) -> None:
    """Send every request of the open SES ``connection`` through ``session``."""
    connection.connection.meta.events.register("before-send", partial(_send_signed_request, session))


def _send_signed_request(session: requests.Session, request: AWSPreparedRequest, **_kwargs: object) -> AWSResponse:
    """botocore ``before-send`` hook: send the signed request through ``session``.

    botocore uses the first non-None response a ``before-send`` handler returns,
    so the SES client keeps its signing, parsing, and error handling while the
    HTTP exchange shares the attempt deadline.
    """
    prepared = requests.Request(
        request.method, request.url, headers=dict(request.headers.items()), data=request.body
    ).prepare()
    response = session.send(prepared, stream=True)
    return AWSResponse(response.url, response.status_code, response.headers, response.raw)


def ses_error_code(exc: BaseException) -> str | None:
    """Return the SES error code of an SDK error, ``""`` when it has none, or ``None`` for other errors."""
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code", "")
    if isinstance(exc, BotoCoreError):
        return ""
    return None
