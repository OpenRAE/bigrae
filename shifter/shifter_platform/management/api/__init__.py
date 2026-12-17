"""Canonical ``/api/v1/`` management API for the Administer workspace (#1373).

``management.api.account_admin_urls`` mounts the policy-aware identity,
credential, and audit administration views. The cross-domain organizer grant
and ownership transfer live at the ``config`` composition root
(``config.api_account_administration``), because feature apps do not import the
composition root (ADR-001).
"""
