"""Public service facade for the workspaces tenancy domain (ADR-046-R1/R8).

This module is the *only* surface other layers may import. They must not import
``workspaces.models`` and must not hold a cross-layer ForeignKey to a workspace;
they carry a validated scalar ``workspace_id`` instead (ADR-001-R2).

Membership mutation is exposed only through the transactional functions below;
callers never write tenancy models directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from shared.workspace_invitation_handoff import WorkspaceInvitationClaim
from workspaces.roles import WorkspaceOperation

if TYPE_CHECKING:
    from django.contrib.admin import ModelAdmin
    from django.db.models import Model

from ._account import (
    AccountScopeError,
    AccountView,
    OrganizationView,
    ResolvedResourceScope,
    WorkspaceOptionView,
    WorkspaceView,
    active_workspace_ids_for_organization,
    add_account_member,
    assert_scope_principal_member,
    create_account,
    create_account_organization,
    create_account_workspace,
    ensure_default_hierarchy,
    event_placement_scope,
    hierarchy_target_scope,
    individual_account_scope,
    resolve_range_scope_binding,
    resolve_resource_scope,
    resource_scope_from_ids,
    resource_scope_parent_name,
    workspace_id_for_uuid,
    workspace_option,
    workspace_scope_for_id,
)
from ._account_policy_admin import (
    AccountAdminPage,
    AccountAdminView,
    AccountMemberPage,
    AccountMemberView,
    admin_add_account_member,
    admin_create_account,
    admin_create_organization,
    admin_create_workspace,
    admin_individual_account,
    admin_list_account_members,
    admin_list_accounts,
    admin_remove_account_member,
    admin_set_workspace_egress_policy,
    admin_set_workspace_quota_policy,
)
from ._account_policy_lifecycle import (
    admin_archive_workspace,
    admin_rename_workspace,
    admin_restore_workspace,
    policy_transfer_workspace_ownership,
)
from ._account_policy_reads import (
    LaunchWorkspacePage,
    OrganizationAdminPage,
    OrganizationAdminView,
    WorkspaceAdminFilters,
    WorkspaceAdminPage,
    WorkspaceAdminView,
    admin_get_account,
    admin_get_workspace,
    admin_list_descendant_scopes,
    admin_list_integration_organizations,
    admin_list_organizations,
    admin_list_workspaces,
    list_launch_workspace_options,
)
from ._authorization import (
    WorkspaceAuthorization,
    WorkspaceAuthorizationError,
    authorize_bound_workspace,
    authorize_launch_workspace_locked,
    authorize_workspace,
    authorized_workspace_ids,
)
from ._authorization_admin import (
    AuthorizationAdminConflict,
    AuthorizationAdminError,
    AuthorizationAdminValidationError,
    AuthorizationMetadataView,
    AuthorizationOperationView,
    create_authorization_group,
    create_authorization_policy,
    get_authorization_operation,
    list_authorization_groups,
    list_authorization_policies,
    reconcile_authorization_operation,
)
from ._authorization_commands import (
    AUTHORIZATION_MUTATION_CONFIRMED,
    RetainedEventAuthorityPolicyMutationRequest,
    RetainedEventOwnershipTransferMutationRequest,
)
from ._authorization_policy import (
    AuthorizationMutationConflict,
    EventOwnershipHandoffPolicyMutationRequest,
    NativeRelationshipMutationRequest,
    PolicyMutationRequest,
    PolicyMutationResult,
    apply_native_relationship_mutation,
    apply_policy_mutation,
    check_authorization_delegation,
    check_authorization_mutation,
    confirm_admitted_native_mutation,
    confirm_admitted_policy_mutation,
    confirmed_authorization_effects,
    reconcile_admitted_mutation,
    reconcile_policy_mutation,
    settle_authorization_mutation,
)
from ._content_scope import content_organization_uuids
from ._content_scope_options import ContentScopeOption, ContentScopePage, list_content_scope_options
from ._egress import workspace_egress_policy
from ._hierarchy_publication import (
    HierarchyPublicationPending,
    publish_hierarchy_relationships,
    reconcile_hierarchy_publications,
)
from ._identity_cutover import (
    IdentityCutoverConflict as IdentityCutoverConflict,
)
from ._identity_cutover import (
    IdentityCutoverStateView,
    activate_identity_cutover,
    begin_identity_cutover,
    bind_identity_cutover_provider,
    get_identity_cutover_state,
    identity_cutover_disposition,
    identity_cutover_relationships,
    identity_cutover_resource_mappings,
    plan_identity_cutover_accounts,
    record_identity_cutover_bootstrap,
    record_identity_cutover_policy_intent,
    verify_identity_cutover_hierarchy,
)
from ._identity_cutover import apply_identity_cutover_sql as apply_identity_cutover_sql
from ._invitations import (
    WORKSPACE_INVITATION_DELIVERY_WINDOW_SECONDS,
    WORKSPACE_INVITATION_SIGNING_SALT,
    WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS,
    WorkspaceInvitationError,
    WorkspaceInvitationProjection,
    stage_workspace_invitation_token,
)
from ._lifecycle import (
    WorkspaceAuditContext,
    WorkspaceLifecycleError,
    WorkspaceProjection,
)
from ._memberships import (
    MembershipAuditContext,
    WorkspaceMembershipError,
)

# ``WorkspaceOperation`` is re-exported here on purpose: callers name the
# operation they want authorized, and the facade is the only module they may
# import (ADR-001-R1). The role vocabulary is NOT re-exported -- no other layer
# has business reading or comparing a role code.
from ._organization import (
    OrganizationAuditContext,
    OrganizationAuthorizationError,
    OrganizationProfile,
    OrganizationValidationError,
)
from ._personal import resolve_personal_workspace
from ._policy_context import AccountPrincipalContext, admin_principal_context
from ._policy_invitations import (
    admin_issue_workspace_invitation,
    admin_list_workspace_invitations,
    admin_resend_workspace_invitation,
    admin_revoke_workspace_invitation,
    policy_accept_workspace_invitation,
)
from ._policy_memberships import (
    WorkspaceOwnershipCandidate,
    admin_add_scope_member,
    admin_add_workspace_owner,
    admin_list_scope_members,
    admin_remove_scope_member,
    admin_remove_workspace_owner,
    admin_transfer_workspace_principal,
    policy_leave_workspace,
    policy_owned_workspace_candidates,
    policy_self_workspace_membership,
    scope_has_principal_member,
)
from ._policy_profiles import (
    admin_get_organization_profile,
    admin_update_account,
    admin_update_organization_profile,
    admin_workspace_quota_usage,
)
from ._quota import (
    QuotaVerdict,
    WorkspaceQuotaAuditContext,
    WorkspaceQuotaError,
    WorkspaceQuotaRejected,
    admit_workspace_member_seat,
    move_workspace_concurrent_range_reservation,
    open_workspace_range_reservations,
    record_workspace_quota_rejection,
    release_workspace_concurrent_range,
    reserve_workspace_concurrent_range,
)
from ._quota_admin import (
    WorkspaceQuotaDecisionView,
    WorkspaceQuotaProjection,
    WorkspaceResourceUsage,
    set_workspace_quota_policy,
)
from ._quota_move import move_workspace_range_reservation
from ._range_scope_admin import (
    PolicyRangeRebindAuthorization,
    RangeRebindSourceUnavailable,
    authorize_policy_range_rebind,
    authorize_policy_range_scope_listing,
    lock_policy_range_rebind,
)
from ._scope_locks import lock_resource_scope_bindings


def policy_admin_registrations() -> tuple[tuple[type[Model], type[ModelAdmin]], ...]:
    """Return tenancy-owned read-only admin registrations to the composition root."""
    from workspaces.models import WorkspaceInvitation, WorkspaceQuotaPolicy
    from workspaces.policy_admin import PolicyWorkspaceInvitationAdmin, PolicyWorkspaceQuotaAdmin

    return (
        (WorkspaceInvitation, PolicyWorkspaceInvitationAdmin),
        (WorkspaceQuotaPolicy, PolicyWorkspaceQuotaAdmin),
    )


__all__ = [
    "AUTHORIZATION_MUTATION_CONFIRMED",
    "WORKSPACE_INVITATION_DELIVERY_WINDOW_SECONDS",
    "WORKSPACE_INVITATION_SIGNING_SALT",
    "WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS",
    "AccountAdminPage",
    "AccountAdminView",
    "AccountMemberPage",
    "AccountMemberView",
    "AccountPrincipalContext",
    "AccountScopeError",
    "AccountView",
    "AuthorizationAdminConflict",
    "AuthorizationAdminError",
    "AuthorizationAdminValidationError",
    "AuthorizationMetadataView",
    "AuthorizationMutationConflict",
    "AuthorizationOperationView",
    "ContentScopeOption",
    "ContentScopePage",
    "EventOwnershipHandoffPolicyMutationRequest",
    "HierarchyPublicationPending",
    "IdentityCutoverConflict",
    "IdentityCutoverStateView",
    "LaunchWorkspacePage",
    "MembershipAuditContext",
    "NativeRelationshipMutationRequest",
    "OrganizationAdminPage",
    "OrganizationAdminView",
    "OrganizationAuditContext",
    "OrganizationAuthorizationError",
    "OrganizationProfile",
    "OrganizationValidationError",
    "OrganizationView",
    "PolicyMutationRequest",
    "PolicyMutationResult",
    "PolicyRangeRebindAuthorization",
    "QuotaVerdict",
    "RangeRebindSourceUnavailable",
    "ResolvedResourceScope",
    "RetainedEventAuthorityPolicyMutationRequest",
    "RetainedEventOwnershipTransferMutationRequest",
    "WorkspaceAdminFilters",
    "WorkspaceAdminPage",
    "WorkspaceAdminView",
    "WorkspaceAuditContext",
    "WorkspaceAuthorization",
    "WorkspaceAuthorizationError",
    "WorkspaceInvitationClaim",
    "WorkspaceInvitationError",
    "WorkspaceInvitationProjection",
    "WorkspaceLifecycleError",
    "WorkspaceMembershipError",
    "WorkspaceOperation",
    "WorkspaceOptionView",
    "WorkspaceOwnershipCandidate",
    "WorkspaceProjection",
    "WorkspaceQuotaAuditContext",
    "WorkspaceQuotaDecisionView",
    "WorkspaceQuotaError",
    "WorkspaceQuotaProjection",
    "WorkspaceQuotaRejected",
    "WorkspaceResourceUsage",
    "WorkspaceView",
    "activate_identity_cutover",
    "active_workspace_ids_for_organization",
    "add_account_member",
    "admin_add_account_member",
    "admin_add_scope_member",
    "admin_add_workspace_owner",
    "admin_archive_workspace",
    "admin_create_account",
    "admin_create_organization",
    "admin_create_workspace",
    "admin_get_account",
    "admin_get_organization_profile",
    "admin_get_workspace",
    "admin_individual_account",
    "admin_issue_workspace_invitation",
    "admin_list_account_members",
    "admin_list_accounts",
    "admin_list_descendant_scopes",
    "admin_list_integration_organizations",
    "admin_list_organizations",
    "admin_list_scope_members",
    "admin_list_workspace_invitations",
    "admin_list_workspaces",
    "admin_principal_context",
    "admin_remove_account_member",
    "admin_remove_scope_member",
    "admin_remove_workspace_owner",
    "admin_rename_workspace",
    "admin_resend_workspace_invitation",
    "admin_restore_workspace",
    "admin_revoke_workspace_invitation",
    "admin_set_workspace_egress_policy",
    "admin_set_workspace_quota_policy",
    "admin_transfer_workspace_principal",
    "admin_update_account",
    "admin_update_organization_profile",
    "admin_workspace_quota_usage",
    "admit_workspace_member_seat",
    "apply_identity_cutover_sql",
    "apply_native_relationship_mutation",
    "apply_policy_mutation",
    "assert_scope_principal_member",
    "authorize_bound_workspace",
    "authorize_launch_workspace_locked",
    "authorize_policy_range_rebind",
    "authorize_policy_range_scope_listing",
    "authorize_workspace",
    "authorized_workspace_ids",
    "begin_identity_cutover",
    "bind_identity_cutover_provider",
    "check_authorization_delegation",
    "check_authorization_mutation",
    "confirm_admitted_native_mutation",
    "confirm_admitted_policy_mutation",
    "confirmed_authorization_effects",
    "content_organization_uuids",
    "create_account",
    "create_account_organization",
    "create_account_workspace",
    "create_authorization_group",
    "create_authorization_policy",
    "ensure_default_hierarchy",
    "event_placement_scope",
    "get_authorization_operation",
    "get_identity_cutover_state",
    "hierarchy_target_scope",
    "identity_cutover_disposition",
    "identity_cutover_relationships",
    "identity_cutover_resource_mappings",
    "individual_account_scope",
    "list_authorization_groups",
    "list_authorization_policies",
    "list_content_scope_options",
    "list_launch_workspace_options",
    "lock_policy_range_rebind",
    "lock_resource_scope_bindings",
    "move_workspace_concurrent_range_reservation",
    "move_workspace_range_reservation",
    "open_workspace_range_reservations",
    "plan_identity_cutover_accounts",
    "policy_accept_workspace_invitation",
    "policy_admin_registrations",
    "policy_leave_workspace",
    "policy_owned_workspace_candidates",
    "policy_self_workspace_membership",
    "policy_transfer_workspace_ownership",
    "publish_hierarchy_relationships",
    "reconcile_admitted_mutation",
    "reconcile_authorization_operation",
    "reconcile_hierarchy_publications",
    "reconcile_policy_mutation",
    "record_identity_cutover_bootstrap",
    "record_identity_cutover_policy_intent",
    "record_workspace_quota_rejection",
    "release_workspace_concurrent_range",
    "reserve_workspace_concurrent_range",
    "resolve_personal_workspace",
    "resolve_range_scope_binding",
    "resolve_resource_scope",
    "resource_scope_from_ids",
    "resource_scope_parent_name",
    "scope_has_principal_member",
    "set_workspace_quota_policy",
    "settle_authorization_mutation",
    "stage_workspace_invitation_token",
    "verify_identity_cutover_hierarchy",
    "workspace_egress_policy",
    "workspace_id_for_uuid",
    "workspace_option",
    "workspace_scope_for_id",
]
