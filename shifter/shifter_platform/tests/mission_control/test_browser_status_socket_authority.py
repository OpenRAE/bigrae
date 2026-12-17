"""Browser status sockets keep live range and device policy after they connect."""

from types import SimpleNamespace

import pytest

from shared.authorization import AuthorizationDecision, DecisionKind
from tests.cms.services.test_principal_range_authority import principal_range
from tests.mission_control.test_browser_terminal_authority import browser_device, browser_range

__all__ = ["browser_device", "browser_range", "principal_range"]
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.postgres]


@pytest.fixture(params=["range-status", "ngfw-status"])
def stream(request, browser_range, browser_device, settings):
    """Return one status route, the read action that admits it, and a real channel-layer update."""
    from shared.channels.groups import ngfw_event_group, range_event_group

    settings.CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    if request.param == "range-status":
        request_id = str(browser_range.fixture.request.request_id)
        return SimpleNamespace(
            path=f"/ws/range-status/{request_id}/",
            action="range.read",
            group=range_event_group(request_id),
            update=lambda status: {
                "type": "range.status",
                "request_id": request_id,
                "new_status": status,
                "error_message": None,
            },
        )
    app_id = str(browser_device.pk)
    return SimpleNamespace(
        path=f"/ws/ngfw-status/{app_id}/",
        action="account.read_devices",
        group=ngfw_event_group(app_id),
        update=lambda status: {
            "type": "ngfw.status",
            "app_id": app_id,
            "status": status,
            "state": {},
            "serial_number": None,
        },
    )


def _revoke_action(monkeypatch, action):
    """Deny only ``action`` and keep every other decision of the current provider."""
    from shared.authorization import port

    granted = port._provider_factory().check
    denied = AuthorizationDecision(DecisionKind.DENIED, "policy_denied")
    monkeypatch.setattr(
        port,
        "_provider_factory",
        lambda: SimpleNamespace(check=lambda request: denied if request.action == action else granted(request)),
    )


def _test_socket(browser_range, path):
    """Build the socket boundaries with a short idle recheck interval."""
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


def _production_socket(browser_range, path):
    """Open the socket through the production ASGI application."""
    from channels.testing import WebsocketCommunicator

    from config.asgi import application

    cookie = browser_range.client.cookies["sessionid"].value
    return WebsocketCommunicator(
        application,
        path,
        headers=[(b"cookie", f"sessionid={cookie}".encode()), (b"origin", b"http://localhost")],
    )


async def _broadcast(stream, status):
    from channels.layers import get_channel_layer

    await get_channel_layer().group_send(stream.group, stream.update(status))


def test_browser_status_revalidation_denies_after_its_read_action_is_revoked(browser_range, stream, monkeypatch):
    from config.session_credentials import validate_socket_session
    from config.socket_authority import authorize_socket_resource
    from shared.exceptions import CMSError

    scope = {"session": browser_range.client.session, "path": stream.path}
    assert validate_socket_session(scope)
    assert authorize_socket_resource(scope)
    _revoke_action(monkeypatch, stream.action)
    assert validate_socket_session(scope)
    try:
        allowed = authorize_socket_resource(scope)
    except (CMSError, PermissionError, ValueError):
        allowed = False
    assert not allowed, f"{stream.path} kept resource access after {stream.action} was revoked"


@pytest.mark.asyncio
async def test_browser_status_socket_without_read_access_is_refused(browser_range, stream, monkeypatch):
    _revoke_action(monkeypatch, stream.action)
    socket = _production_socket(browser_range, stream.path)
    try:
        connected, _code = await socket.connect(timeout=5)
        assert not connected
    finally:
        await socket.disconnect()


@pytest.mark.asyncio
async def test_idle_browser_status_stream_closes_after_its_read_action_is_revoked(browser_range, stream, monkeypatch):
    socket = _test_socket(browser_range, stream.path)
    try:
        connected, code = await socket.connect(timeout=5)
        assert connected, f"{stream.path} refused the browser session with close code {code}"
        assert (await socket.receive_json_from(timeout=5))["type"] == "status"
        _revoke_action(monkeypatch, stream.action)
        assert await socket.receive_output(timeout=5) == {"type": "websocket.close", "code": 4001}
        await socket.wait(timeout=5)
    finally:
        socket.stop()


@pytest.mark.asyncio
async def test_production_status_stream_delivers_updates_only_while_its_read_action_holds(
    browser_range, stream, monkeypatch
):
    socket = _production_socket(browser_range, stream.path)
    try:
        connected, code = await socket.connect(timeout=5)
        assert connected, f"{stream.path} refused the browser session with close code {code}"
        assert (await socket.receive_json_from(timeout=5))["type"] == "status"
        await _broadcast(stream, "provisioning")
        assert (await socket.receive_json_from(timeout=5))["status"] == "provisioning"
        _revoke_action(monkeypatch, stream.action)
        await _broadcast(stream, "ready")
        assert await socket.receive_output(timeout=5) == {"type": "websocket.close", "code": 4001}
    finally:
        await socket.disconnect()


@pytest.mark.asyncio
async def test_device_status_stream_delivers_the_destroyed_update_after_cms_soft_deletes_the_device(
    browser_range, browser_device, settings
):
    from asgiref.sync import sync_to_async
    from django.utils import timezone

    from cms.models import App, Instance, Request
    from shared.channels.groups import ngfw_event_group

    settings.CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    app_id = str(browser_device.pk)
    stream = SimpleNamespace(
        group=ngfw_event_group(app_id),
        update=lambda status: {"type": "ngfw.status", "app_id": app_id, "status": status, "state": {}},
    )

    def record_destroyed():
        """Repeat the CMS terminal mirror: terminal status soft-deletes the rows and the request."""
        for model, pk in ((Instance, browser_device.instance_id), (App, browser_device.pk)):
            row = model.all_objects.get(pk=pk)
            row.status = "destroyed"
            row.save(update_fields=["status"])
        Request.objects.filter(instances__pk=browser_device.instance_id).update(deleted_at=timezone.now())

    socket = _production_socket(browser_range, f"/ws/ngfw-status/{app_id}/")
    try:
        connected, code = await socket.connect(timeout=5)
        assert connected, f"the device stream refused the browser session with close code {code}"
        assert (await socket.receive_json_from(timeout=5))["type"] == "status"
        await sync_to_async(record_destroyed)()
        await _broadcast(stream, "destroyed")
        assert (await socket.receive_json_from(timeout=5))["status"] == "destroyed"
    finally:
        await socket.disconnect()
