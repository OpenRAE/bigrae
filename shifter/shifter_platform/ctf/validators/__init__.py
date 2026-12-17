"""CTF Programmable Flag Validators.

Provides a registry of named validator functions for programmable flag types,
and an HTTP validation helper for HTTP flag types.

Validators are Python callables with the signature:
    (submitted_flag: str, params: dict[str, Any]) -> bool

The implementation is split across private submodules (``_ssrf``,
``_registry``, ``_http``) and re-exported here so callers continue to use
``from ctf.validators import X`` / ``from ctf import validators``.

Modules inside this package import from the owning private module, never
from this facade, so the package has no import cycle. The HTTP and receipt
transports look up the connection factory on ``_ssrf`` at call time.
"""

from __future__ import annotations

# Tests patch ``ctf.validators.socket.<name>``; it is the stdlib module ``_ssrf`` uses.
import socket

from ctf.validators._http import (
    _build_request,
    _coerce_headers,
    _coerce_method,
    _coerce_timeout,
    _has_header_ci,
    _parse_response,
    _resolve_target,
    _send_validation_request,
    _try_one_address,
    validate_http,
)
from ctf.validators._http_config import DEFAULT_HTTP_TIMEOUT, MAX_HTTP_TIMEOUT

from ._http_config import HTTPValidatorConfigError, normalize_http_validator_config
from ._receipt import validate_receipt
from ._receipt_profiles import (
    ReceiptProfileError,
    ReceiptVerifierProfile,
    get_receipt_profile,
    register_receipt_profile,
)
from ._registry import (
    _SERVER_CONTEXT_VALIDATORS,
    _VALIDATORS,
    ReceiptContextValidatorFunc,
    ValidatorFunc,
    _always_true,
    _contains_substring,
    get_validator,
    list_validators,
    register_validator,
    validator_supports_server_context,
)
from ._ssrf import (
    _BLOCKED_HOSTNAMES,
    _BlockedDestinationError,
    _build_https_connection,
    _is_blocked_address,
    _PinnedHTTPSConnection,
    _request_target,
    _resolve_and_validate,
    _safe_parse_url,
    is_blocked_url,
)

__all__ = (
    "DEFAULT_HTTP_TIMEOUT",
    "MAX_HTTP_TIMEOUT",
    "_BLOCKED_HOSTNAMES",
    "_SERVER_CONTEXT_VALIDATORS",
    "_VALIDATORS",
    "HTTPValidatorConfigError",
    "ReceiptContextValidatorFunc",
    "ReceiptProfileError",
    "ReceiptVerifierProfile",
    "ValidatorFunc",
    "_BlockedDestinationError",
    "_PinnedHTTPSConnection",
    "_always_true",
    "_build_https_connection",
    "_build_request",
    "_coerce_headers",
    "_coerce_method",
    "_coerce_timeout",
    "_contains_substring",
    "_has_header_ci",
    "_is_blocked_address",
    "_parse_response",
    "_request_target",
    "_resolve_and_validate",
    "_resolve_target",
    "_safe_parse_url",
    "_send_validation_request",
    "_try_one_address",
    "get_receipt_profile",
    "get_validator",
    "is_blocked_url",
    "list_validators",
    "normalize_http_validator_config",
    "register_receipt_profile",
    "register_validator",
    "socket",
    "validate_http",
    "validate_receipt",
    "validator_supports_server_context",
)
