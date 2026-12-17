"""Shared Terraform runner helpers.

Provides common functions used by both ngfw/terraform_runner.py (NGFW) and
range_terraform/runner.py (Range). Each caller passes a state key prefix
and label to distinguish its state path and log messages.

Backends:
- AWS uses the S3 backend with object keys like
  ``{prefix}/{request_uuid}/terraform.tfstate`` and DynamoDB locking.
- GCP uses the GCS backend with object keys like
  ``{prefix}/{request_uuid}/default.tfstate`` and no external lock table.

The private submodules own these responsibilities. This package exports the
public names:

- ``_backend``: backend type, bucket, and state-key resolution, and state
  existence checks.
- ``_workspace``: per-request workspace staging, secret purging, cleanup, and
  ``terraform init`` argument building.
- ``_run``: Terraform commands, ``terraform init`` in a staged workspace, and
  the ``apply``, ``destroy``, and ``cleanup_state`` entry points.
"""

from ._backend import (
    TerraformBackendConfig,
    get_backend_config,
    get_backend_type,
    get_locks_table,
    get_state_bucket,
    get_state_key,
    has_terraform_state,
)
from ._run import TerraformCommandError, apply, cleanup_state, destroy, run_terraform

__all__ = [
    "TerraformBackendConfig",
    "TerraformCommandError",
    "apply",
    "cleanup_state",
    "destroy",
    "get_backend_config",
    "get_backend_type",
    "get_locks_table",
    "get_state_bucket",
    "get_state_key",
    "has_terraform_state",
    "run_terraform",
]
