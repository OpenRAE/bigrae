"""Browser status sockets keep live range and device policy after they connect."""

from types import SimpleNamespace

import pytest

from shared.authorization import AuthorizationDecision, DecisionKind
from tests.cms.services.test_principal_range_authority import principal_range
from tests.mission_control.test_browser_terminal_authority import browser_device, browser_range

__all__ = ["browser_device", "browser_range", "principal_range"]
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.postgres]


@pytest.fixture(params=["range-status", "ngfw-status"])
def status_path(request, browser_range, browser_device):
    """Return the browser status route for a range or device the session principal may read."""
    if request.param == "range-status":
        return f"/ws/range-status/{browser_range.fixture.request.request_id}/"
    return f"/ws/ngfw-status/{browser_device.pk}/"


def _revoke_all_policy(monkeypatch):
    from shared.authorization import port

    denied = AuthorizationDecision(DecisionKind.DENIED, "policy_denied")
    monkeypatch.setattr(port, "_provider_factory", lambda: SimpleNamespace(check=lambda request: denied))


def _browser_socket(browser_range, path):
    from channels.auth import AuthMiddlewareStack
    from channels.routing import URLRouter
    from channels.testing import WebsocketCommunicator

    from config.websocket_auth import CredentialSessionWebSocketBoundary, CTFAccountWebSocketBoundary
    from mission_control.routing import websocket_urlpatterns

    application = AuthMiddlewareStack(
        CredentialSessionWebSocketBoundary(
            CTFAccountWebSocketBoundary(URLRouter(websocket_urlpatterns)), recheck_seconds=0.05
        )
    )
    cookie = browser_range.client.cookies["sessionid"].value
    return WebsocketCommunicator(application, path, headers=[(b"cookie", f"sessionid={cookie}".encode())])


def test_browser_status_revalidation_denies_after_policy_revocation(browser_range, status_path, monkeypatch):
    from config.session_credentials import validate_socket_session
    from config.socket_authority import authorize_socket_resource
    from shared.exceptions import CMSError

    scope = {"session": browser_range.client.session, "path": status_path}
    assert validate_socket_session(scope)
    assert authorize_socket_resource(scope)
    _revoke_all_policy(monkeypatch)
    assert validate_socket_session(scope)
    try:
        allowed = authorize_socket_resource(scope)
    except (CMSError, PermissionError, ValueError):
        allowed = False
    assert not allowed, f"{status_path} kept resource access after policy revocation"


@pytest.mark.asyncio
async def test_browser_status_socket_without_read_access_is_refused(browser_range, status_path, monkeypatch):
    _revoke_all_policy(monkeypatch)
    socket = _browser_socket(browser_range, status_path)
    try:
        connected, _code = await socket.connect(timeout=5)
        assert not connected
    finally:
        socket.stop()


@pytest.mark.asyncio
async def test_browser_status_stream_closes_after_policy_revocation(browser_range, status_path, monkeypatch):
    socket = _browser_socket(browser_range, status_path)
    try:
        connected, code = await socket.connect(timeout=5)
        assert connected, f"{status_path} refused the browser session with close code {code}"
        assert (await socket.receive_json_from(timeout=5))["type"] == "status"
        _revoke_all_policy(monkeypatch)
        assert await socket.receive_output(timeout=5) == {"type": "websocket.close", "code": 4001}
        await socket.wait(timeout=5)
    finally:
        socket.stop()
