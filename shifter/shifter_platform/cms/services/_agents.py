"""Native principal entrypoints for installer custody and projections."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from cms.assets.validation import agent_max_file_size_bytes
from cms.assets.validation import get_allowed_extensions as extensions
from cms.content_authority import require_native_content_credential
from cms.exceptions import CMSError
from shared.identity_scope import ResourceScope

from ._scoped_agents import delete_scoped_agent, get_scoped_agent, list_scoped_agents
from ._scoped_uploads import complete_scoped_upload

if TYPE_CHECKING:
    from cms.models import AgentConfig
    from shared.schemas.cms_projections import AgentListItem


def create_agent(user: object, **kwargs: object) -> AgentConfig:
    """Install only bytes validated under a recorded native upload admission."""

    credential = require_native_content_credential(user)
    if set(kwargs) != {"upload_token"}:
        raise CMSError("A verified upload is required")
    return cast("AgentConfig", complete_scoped_upload(credential, cast(str, kwargs["upload_token"])))


def delete_agent(user: object, agent_id: int) -> None:
    """Retire an installer only under current native content authority."""

    return delete_scoped_agent(require_native_content_credential(user), agent_id)


def list_agents(user: object, *, scope: ResourceScope | None = None) -> list[AgentListItem]:
    """List installers in the explicitly authorized native scope."""

    return list_scoped_agents(require_native_content_credential(user), scope)


def get_agent(user: object, agent_id: int) -> AgentConfig:
    """Resolve one installer under current native custody."""

    return get_scoped_agent(require_native_content_credential(user), agent_id)


def get_allowed_extensions() -> list[str]:
    """Public upload metadata shares the owning validator's extension policy."""

    return extensions()


def max_agent_file_size_bytes() -> int:
    """Expose the owning validator's upload-size limit."""

    return agent_max_file_size_bytes()
