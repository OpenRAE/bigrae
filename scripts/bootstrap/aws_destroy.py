"""Ordered, safety-contracted teardown of a GitHub-less AWS deployment (#1287, #2573).

``aws-destroy`` runs this sequence under the deploy role. Reverse-dependency
destroy order (the portal root reads the core and range state and owns
resources in the range VPC, so it goes before range):

    eks -> portal -> range -> core

Each root uses the deployment's backend config and var file from the input
bundle. The foundation root (``global/iam``) is not destroyed here, because it
owns the deploy role that this command runs as.

Pre-destroy handling:

- Lift deletion protection on the portal RDS, Cognito, and Network Firewall
  surfaces and on the range Network Firewall with a targeted apply. The
  override var file comes after the deployment var file, so its values win.
- Empty S3 buckets the stack owns (discovered from its Terraform state, then
  ownership-verified against the live Project=shifter / Environment=<env> tags
  before any deletion). The state bucket is excluded by name and never emptied.
- Empty the core ECR repositories (derived from state) only after the portal
  and range destroys.
- KMS keys converge through scheduled deletion. A genuine KMS block fails
  closed to the documented manual state-rm fallback.

Post-destroy: run ``account_recovery.py``'s opt-in sweep, then fail closed if
any tagged deployment resource in the verify set remains.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 - imported only for the run_cmd return type; this module never executes subprocess.
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from account_recovery import account_recovery
from bootstrap_core import error, info, run_cmd, subheader, success, warn

_LOCK_TIMEOUT = "-lock-timeout=5m"
_NONINTERACTIVE = "-input=false"

# Attributes parsed from `terraform state show` output.
_BUCKET_ATTR_RE = re.compile(r'^\s*bucket\s*=\s*"([^"]+)"', re.MULTILINE)
_NAME_ATTR_RE = re.compile(r'^\s*name\s*=\s*"([^"]+)"', re.MULTILINE)
_ARN_ATTR_RE = re.compile(r'^\s*arn\s*=\s*"([^"]+)"', re.MULTILINE)

# ECR accepts at most 100 image ids per batch-delete-image call.
_ECR_BATCH_SIZE = 100

# The protection override is a private var file passed after the deployment var
# file, so its values win (Terraform applies -var-file arguments in order).
_PROTECTION_OVERRIDE_FILE = "teardown-protection-override.tfvars"

# Portal root deletion-protection inputs, all declared in
# environments/aws/portal/variables.tf.
_PORTAL_PROTECTION_TFVARS = (
    "db_deletion_protection            = false",
    "db_skip_final_snapshot            = true",
    "guacamole_db_deletion_protection  = false",
    "guacamole_db_skip_final_snapshot  = true",
    "portal_inspection_delete_protection = false",
    "cognito_deletion_protection       = false",
)

# Range root deletion-protection input (environments/aws/range/variables.tf).
_RANGE_PROTECTION_TFVARS = ("network_firewall_delete_protection = false",)

# Terraform resource-type prefixes whose live protection is lifted before the
# Portal or Range destroy (targeted apply only these addresses; a no-op when off).
_PROTECTION_ADDRESS_MARKERS = (
    "aws_db_instance",
    "aws_networkfirewall_firewall",
    "aws_cognito_user_pool",
)

# resourcegroupstaggingapi resource-type filters for the protection-bearing
# resources the Portal lift targets; used to confirm live ownership before
# disabling protection.
_PROTECTION_RESOURCE_TYPES = ("rds:db", "network-firewall:firewall", "cognito-idp:userpool")

# resourcegroupstaggingapi resource-type filters for the issue's post-destroy
# verify set. AMIs/snapshots and SSM `/shifter/ami/*` are deliberately excluded
# so preserved range base images are not flagged; KMS keys pending scheduled
# deletion are not a teardown failure.
_VERIFY_RESOURCE_TYPES = (
    "ec2:instance",
    "ec2:natgateway",
    "ec2:elastic-ip",
    "ec2:network-interface",
    "rds:db",
    "elasticloadbalancing:loadbalancer",
    "secretsmanager:secret",
    "logs:log-group",
    "s3",
)


def _address_has_type(addr: str, types: tuple[str, ...]) -> bool:
    """True when a Terraform address names one of ``types``.

    Addresses are module-qualified (``module.rds.aws_db_instance.portal``) or
    top-level (``aws_kms_key.ecr``), so the resource type appears either as a
    ``.<type>.`` segment or as the address prefix ``<type>.``.
    """
    return any(f".{t}." in addr or addr.startswith(f"{t}.") for t in types)


class TeardownError(RuntimeError):
    """A teardown step failed in a way that must fail the run closed."""


@dataclass(frozen=True)
class Layer:
    """One Terraform stack in the ordered teardown."""

    name: str
    # Path under platform/terraform.
    stack_dir: str
    # Deletion-protection inputs that are lifted before this destroy.
    protection_tfvars: tuple[str, ...] = ()
    empty_s3: bool = False  # empty state-owned S3 buckets before this destroy
    empty_ecr: bool = False  # empty state-owned ECR repos before this destroy


#: Ordered teardown layers. Every layer is skipped when its state is empty.
LAYERS = (
    Layer("eks", "environments/aws/eks", empty_s3=True),
    Layer("portal", "environments/aws/portal", protection_tfvars=_PORTAL_PROTECTION_TFVARS, empty_s3=True),
    Layer("range", "environments/aws/range", protection_tfvars=_RANGE_PROTECTION_TFVARS, empty_s3=True),
    Layer("core", "environments/aws/core", empty_s3=True, empty_ecr=True),
)


@dataclass(frozen=True)
class TeardownContext:
    """Immutable inputs for one teardown run."""

    env: str
    region: str
    repo_root: Path
    # Private directory with one <root>.s3.tfbackend per layer (aws_terraform).
    backend_dir: Path
    state_bucket: str
    # Private deployment var file that every root reads (aws_terraform).
    var_file: Path
    # AWS CLI profile for the account_recovery sweep. In CI this names a
    # `credential_source = Environment` profile so the sweep uses the assumed
    # OIDC role; empty falls back to the default credential chain.
    profile: str = ""
    dry_run: bool = False


# --------------------------------------------------------------------------- #
# Terraform primitives
# --------------------------------------------------------------------------- #


def _platform_terraform_dir(repo_root: Path) -> Path:
    """Return the platform/terraform root under the checkout."""
    return repo_root / "platform" / "terraform"


def _tf_dir(ctx: TeardownContext, stack_dir: str) -> Path:
    """Return the absolute directory of a Terraform stack."""
    return _platform_terraform_dir(ctx.repo_root) / stack_dir


def _backend_config(ctx: TeardownContext, stack_dir: str) -> Path:
    """Return the deployment backend config of a stack."""
    return ctx.backend_dir / f"{Path(stack_dir).name}.s3.tfbackend"


def _terraform(
    ctx: TeardownContext,
    stack_dir: str,
    *args: str,
    check: bool = True,
    capture: bool = False,
) -> subprocess.CompletedProcess | None:
    """Run a `terraform -chdir=<stack>` command via run_cmd (None in dry-run)."""
    cmd = ["terraform", f"-chdir={_tf_dir(ctx, stack_dir)}", *args]
    return run_cmd(cmd, dry_run=ctx.dry_run, check=check, capture=capture)


def terraform_init(ctx: TeardownContext, stack_dir: str) -> None:
    """Initialize a stack against its rendered per-instance backend config."""
    _terraform(
        ctx,
        stack_dir,
        "init",
        _NONINTERACTIVE,
        "-reconfigure",
        f"-backend-config={_backend_config(ctx, stack_dir)}",
    )


def state_addresses(ctx: TeardownContext, stack_dir: str) -> list[str]:
    """Return the Terraform state resource addresses for a stack.

    Fails closed: a missing/non-zero result (backend, auth, or transient error)
    raises rather than reading as an empty state, so an unknown state can never
    be mistaken for "nothing to destroy" or a clean post-destroy check. Only a
    successful command with empty stdout is an empty state. In dry-run, run_cmd
    returns None by design, so an empty list is returned.
    """
    result = _terraform(ctx, stack_dir, "state", "list", check=False, capture=True)
    if result is None:
        return []  # dry-run no-op
    if result.returncode != 0:
        raise TeardownError(f"`terraform state list` failed for {stack_dir} (exit {result.returncode})")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


# --------------------------------------------------------------------------- #
# Pre-destroy handling
# --------------------------------------------------------------------------- #


def protection_override_path(ctx: TeardownContext, stack_dir: str) -> Path:
    """Return the private protection override var file of one root."""
    return ctx.var_file.parent / f"{Path(stack_dir).name}-{_PROTECTION_OVERRIDE_FILE}"


def lift_protection(
    ctx: TeardownContext,
    stack_dir: str,
    var_flags: tuple[str, ...] = (),
    protection_tfvars: tuple[str, ...] = _PORTAL_PROTECTION_TFVARS,
) -> None:
    """Drop live deletion protection on one root's RDS/NFW/Cognito surfaces before destroy.

    State is discovery only: a target is included in the lift apply only when its
    live resource ARN is independently confirmed env-owned (tagged Project=shifter
    + Environment=<env>). A poisoned state entry pointing at another environment's
    protected resource is skipped, so the deploy role never disables protection on
    a resource this teardown does not own.
    """
    override = protection_override_path(ctx, stack_dir)
    body = "\n".join(protection_tfvars) + "\n"
    if ctx.dry_run:
        info(f"[DRY-RUN] Would write {override} and targeted-apply protection lift")
        return
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text(body)
    owned_arns = set(env_tagged_arns(ctx, _PROTECTION_RESOURCE_TYPES))
    targets: list[str] = []
    for addr in state_addresses(ctx, stack_dir):
        if not _address_has_type(addr, _PROTECTION_ADDRESS_MARKERS):
            continue
        arn = _state_show_arn(ctx, stack_dir, addr)
        if arn and arn in owned_arns:
            targets.append(f"-target={addr}")
        else:
            warn(f"Protection target {addr} not ownership-verified (live Project/Environment tags); not lifting.")
    if not targets:
        info("No ownership-verified protection-bearing resources in state; skipping lift apply.")
        return
    info(f"Lifting deletion protection on {len(targets)} resource(s) before destroy.")
    # The deployment var file comes first and the override last, so the override wins.
    _terraform(
        ctx,
        stack_dir,
        "apply",
        "-auto-approve",
        _NONINTERACTIVE,
        _LOCK_TIMEOUT,
        *var_flags,
        f"-var-file={override}",
        *targets,
    )


def _state_show_arn(ctx: TeardownContext, stack_dir: str, addr: str) -> str:
    """Return the ``arn`` attribute of a state resource, or "" if unavailable."""
    shown = _terraform(ctx, stack_dir, "state", "show", "-no-color", addr, check=False, capture=True)
    if shown is None or shown.returncode != 0:
        return ""
    match = _ARN_ATTR_RE.search(shown.stdout)
    return match.group(1) if match else ""


def _s3(
    ctx: TeardownContext, *args: str, check: bool = True, capture: bool = False
) -> subprocess.CompletedProcess | None:
    """Run an `aws --region <region> ...` command via run_cmd (None in dry-run)."""
    cmd = ["aws", "--region", ctx.region, *args]
    return run_cmd(cmd, dry_run=ctx.dry_run, check=check, capture=capture, profile=ctx.profile or None)


def _aws_json(ctx: TeardownContext, *args: str) -> dict | list:
    """Run a read-only ``aws ... --output json`` query; raise on failure."""
    cmd = ["aws", "--region", ctx.region, *args, "--output", "json"]
    result = run_cmd(cmd, capture=True, check=False, profile=ctx.profile or None)
    if result is None or result.returncode != 0:
        rc = getattr(result, "returncode", "n/a")
        raise TeardownError(f"`aws {' '.join(args)}` failed (exit {rc})")
    if not result.stdout.strip():
        raise TeardownError(f"`aws {' '.join(args)}` returned no output")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise TeardownError(f"`aws {' '.join(args)}` returned unparseable JSON") from exc


def env_tagged_arns(ctx: TeardownContext, resource_types: tuple[str, ...]) -> list[str]:
    """Return ARNs tagged Project=shifter + Environment=<env> for the given types."""
    # `--resource-type-filters` is a single list option: emit it once with every
    # value. Repeating the option would leave only the last value effective,
    # silently narrowing the verify set to one resource type.
    args = [
        "resourcegroupstaggingapi",
        "get-resources",
        "--tag-filters",
        "Key=Project,Values=shifter",
        f"Key=Environment,Values={ctx.env}",
        "--resource-type-filters",
        *resource_types,
    ]
    data = _aws_json(ctx, *args)
    if not isinstance(data, dict):
        raise TeardownError("resourcegroupstaggingapi returned an unexpected shape")
    return [m["ResourceARN"] for m in data.get("ResourceTagMappingList", []) if m.get("ResourceARN")]


def _bucket_name_from_arn(arn: str) -> str:
    """Return the bucket name from an S3 ARN (``arn:aws:s3:::bucket-name``)."""
    return arn.rsplit(":", 1)[-1]


def _bucket_names_from_state(ctx: TeardownContext, stack_dir: str) -> list[str]:
    """Resolve aws_s3_bucket names owned by a stack from its Terraform state.

    State is authoritative (the runbook): the portal/range providers set no
    ``default_tags``, so a tag query is not a reliable bucket inventory. Each
    ``aws_s3_bucket`` address' ``bucket`` attribute is the real bucket name.
    """
    names: list[str] = []
    for addr in state_addresses(ctx, stack_dir):
        if not _address_has_type(addr, ("aws_s3_bucket",)):
            continue
        shown = _terraform(ctx, stack_dir, "state", "show", "-no-color", addr, check=False, capture=True)
        if shown is None or shown.returncode != 0:
            continue
        match = _BUCKET_ATTR_RE.search(shown.stdout)
        if match:
            names.append(match.group(1))
    return names


def _bucket_is_owned(ctx: TeardownContext, bucket: str) -> bool:
    """True only when the live bucket carries this env's ownership tags.

    State membership is discovery, not deletion authority (a poisoned/stale/
    cross-account state entry could name a foreign bucket). Before irreversibly
    emptying, confirm the live bucket in this account is tagged
    Project=shifter + Environment=<env>. get-bucket-tagging fails for a bucket
    not in the active account, so this also pins the live account identity.
    Fail closed: any error or tag mismatch means "not proven owned".
    """
    result = _s3(ctx, "s3api", "get-bucket-tagging", "--bucket", bucket, check=False, capture=True)
    if result is None or result.returncode != 0 or not result.stdout.strip():
        return False
    try:
        tags = {t["Key"]: t.get("Value", "") for t in json.loads(result.stdout).get("TagSet", [])}
    except (json.JSONDecodeError, TypeError):
        return False
    return tags.get("Project") == "shifter" and tags.get("Environment") == ctx.env


def empty_stack_s3_buckets(ctx: TeardownContext, stack_dir: str) -> None:
    """Empty each state-owned, ownership-verified S3 bucket (never the state bucket)."""
    for bucket in _bucket_names_from_state(ctx, stack_dir):
        if bucket == ctx.state_bucket:
            continue
        if ctx.dry_run:
            _empty_bucket(ctx, bucket)  # dry-run: log intent, mutate nothing
            continue
        if not _bucket_is_owned(ctx, bucket):
            warn(f"S3 bucket {bucket} is in state but not ownership-verified (Project/Environment tags); not emptying.")
            continue
        _empty_bucket(ctx, bucket)


def _empty_bucket(ctx: TeardownContext, bucket: str) -> None:
    """Delete all objects, versions, delete markers, and multipart uploads."""
    info(f"Emptying S3 bucket {bucket}")
    if ctx.dry_run:
        info(f"[DRY-RUN] Would empty s3://{bucket}")
        return
    versions = _aws_json(ctx, "s3api", "list-object-versions", "--bucket", bucket)
    objects = []
    if isinstance(versions, dict):
        for entry in versions.get("Versions", []) + versions.get("DeleteMarkers", []):
            objects.append({"Key": entry["Key"], "VersionId": entry["VersionId"]})
    for batch in _chunked(objects, 1000):
        payload = json.dumps({"Objects": batch, "Quiet": True})
        _s3(ctx, "s3api", "delete-objects", "--bucket", bucket, "--delete", payload)
    uploads = _aws_json(ctx, "s3api", "list-multipart-uploads", "--bucket", bucket)
    if isinstance(uploads, dict):
        for up in uploads.get("Uploads", []):
            _s3(
                ctx,
                "s3api",
                "abort-multipart-upload",
                "--bucket",
                bucket,
                "--key",
                up["Key"],
                "--upload-id",
                up["UploadId"],
            )


def _chunked(items: list[dict[str, str]], size: int) -> Iterator[list[dict[str, str]]]:
    """Yield successive ``size``-length slices of ``items``."""
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _ecr_repo_names_from_state(ctx: TeardownContext, stack_dir: str) -> list[str]:
    """Resolve aws_ecr_repository names owned by a stack from its state.

    Derived from state (not synthesized `shifter-<env>-*` names) so teardown
    cannot become a destructive deputy for a name-colliding, non-state-managed
    repository in the account.
    """
    names: list[str] = []
    for addr in state_addresses(ctx, stack_dir):
        if not _address_has_type(addr, ("aws_ecr_repository",)):
            continue
        shown = _terraform(ctx, stack_dir, "state", "show", "-no-color", addr, check=False, capture=True)
        if shown is None or shown.returncode != 0:
            continue
        match = _NAME_ATTR_RE.search(shown.stdout)
        if match:
            names.append(match.group(1))
    return names


def empty_stack_ecr_repos(ctx: TeardownContext, stack_dir: str) -> None:
    """Empty each state-owned, ownership-verified ECR repo before its destroy."""
    for repo in _ecr_repo_names_from_state(ctx, stack_dir):
        _empty_ecr_repo(ctx, repo)


def _ecr_repo_is_owned(ctx: TeardownContext, repo: str) -> bool:
    """True only when the live ECR repo carries this env's ownership tags.

    State names the repo (discovery); this confirms the live repo in the active
    account is tagged Project=shifter + Environment=<env> before any image
    deletion. Fail closed: absent repo, query error, or tag mismatch => not owned.
    """
    desc = _s3(
        ctx,
        "ecr",
        "describe-repositories",
        "--repository-names",
        repo,
        "--query",
        "repositories[0].repositoryArn",
        "--output",
        "text",
        check=False,
        capture=True,
    )
    if desc is None or desc.returncode != 0 or not desc.stdout.strip():
        return False
    arn = desc.stdout.strip()
    tagged = _s3(
        ctx, "ecr", "list-tags-for-resource", "--resource-arn", arn, "--output", "json", check=False, capture=True
    )
    if tagged is None or tagged.returncode != 0 or not tagged.stdout.strip():
        return False
    try:
        tags = {t["Key"]: t.get("Value", "") for t in json.loads(tagged.stdout).get("tags", [])}
    except (json.JSONDecodeError, TypeError):
        return False
    return tags.get("Project") == "shifter" and tags.get("Environment") == ctx.env


def _ecr_image_ids(ctx: TeardownContext, repo: str) -> list[dict[str, str]]:
    """Return the image ids in an ECR repo; [] if absent, raise on other error."""
    listed = _s3(
        ctx,
        "ecr",
        "list-images",
        "--repository-name",
        repo,
        "--query",
        "imageIds[*]",
        "--output",
        "json",
        check=False,
        capture=True,
    )
    if listed is None:
        return []
    if listed.returncode != 0:
        if "RepositoryNotFoundException" in (getattr(listed, "stderr", "") or ""):
            info(f"ECR repo {repo} absent; skipping.")
            return []
        raise TeardownError(f"`aws ecr list-images` failed for {repo} (exit {listed.returncode})")
    return json.loads(listed.stdout) if listed.stdout.strip() else []


def _empty_ecr_repo(ctx: TeardownContext, repo: str) -> None:
    """Delete every image in an ECR repo in bounded batches; fail closed."""
    if ctx.dry_run:
        info(f"[DRY-RUN] Would empty ECR repo {repo}")
        return
    if not _ecr_repo_is_owned(ctx, repo):
        warn(f"ECR repo {repo} absent or not ownership-verified (live Project/Environment tags); not emptying.")
        return
    for batch in _chunked(_ecr_image_ids(ctx, repo), _ECR_BATCH_SIZE):
        result = _s3(
            ctx,
            "ecr",
            "batch-delete-image",
            "--repository-name",
            repo,
            "--image-ids",
            json.dumps(batch),
            check=False,
            capture=True,
        )
        if result is not None and result.returncode != 0:
            raise TeardownError(f"`aws ecr batch-delete-image` failed for {repo} (exit {result.returncode})")


# --------------------------------------------------------------------------- #
# Destroy
# --------------------------------------------------------------------------- #


def _run_pre_destroy(ctx: TeardownContext, layer: Layer, stack_dir: str, var_flags: tuple[str, ...]) -> None:
    """Run a layer's configured pre-destroy handling (protection lift, S3/ECR empty)."""
    if layer.protection_tfvars:
        lift_protection(ctx, stack_dir, var_flags, layer.protection_tfvars)
    if layer.empty_s3:
        empty_stack_s3_buckets(ctx, stack_dir)
    if layer.empty_ecr:
        empty_stack_ecr_repos(ctx, stack_dir)


def destroy_layer(ctx: TeardownContext, layer: Layer) -> str:
    """Destroy one layer with pre-destroy handling; return an outcome string."""
    stack_dir = layer.stack_dir
    subheader(f"Layer: {layer.name} ({stack_dir})")
    terraform_init(ctx, stack_dir)

    # Every layer is skipped when its state is empty (never applied, or already
    # destroyed by an earlier attempt). This makes a re-dispatch after a partial
    # run idempotent: a cleared Portal/Range/Core is not re-entered, so Portal's
    # remote-state references to a destroyed Range/Core cannot fail on retry.
    if not ctx.dry_run and not state_addresses(ctx, stack_dir):
        info(f"{layer.name}: state is empty; already destroyed, skipping.")
        return "skipped"

    var_flags = (f"-var-file={ctx.var_file}",)
    _run_pre_destroy(ctx, layer, stack_dir, var_flags)

    destroy_args = ["destroy", "-auto-approve", _LOCK_TIMEOUT, *var_flags]
    result = _terraform(ctx, stack_dir, *destroy_args, check=False)
    if ctx.dry_run:
        return "dry-run"

    if result is None or result.returncode != 0:
        _remediate_and_retry(ctx, layer, stack_dir, destroy_args)

    remaining = state_addresses(ctx, stack_dir)
    if remaining:
        raise TeardownError(f"{layer.name}: state still has {len(remaining)} resource(s) after destroy")
    success(f"{layer.name}: destroyed.")
    return "destroyed"


def _remediate_and_retry(ctx: TeardownContext, layer: Layer, stack_dir: str, destroy_args: list[str]) -> None:
    """Apply bounded, safe remediation for a failed destroy and retry once.

    The only automatic remediation is re-emptying the stack's S3 buckets: log
    writers refill them during teardown, so a `BucketNotEmpty` failure clears on
    a re-empty + retry. AWS KMS keys converge through scheduled deletion, so they
    do not normally block destroy; a genuine KMS block is NOT auto-`state rm`'d
    here (that could hide a still-enabled key/alias behind a false success and is
    excluded from the tag verify). It fails closed to the documented manual KMS
    state-rm fallback in docs/dev/aws-teardown-runbook.md.
    """
    warn(f"{layer.name}: destroy failed; re-emptying S3 and retrying once.")
    if layer.empty_s3:
        empty_stack_s3_buckets(ctx, stack_dir)
    retry = _terraform(ctx, stack_dir, *destroy_args, check=False)
    if retry is None or retry.returncode != 0:
        raise TeardownError(f"{layer.name}: destroy failed after remediation and retry")


# --------------------------------------------------------------------------- #
# Post-destroy verify + sweep
# --------------------------------------------------------------------------- #


def run_account_recovery_sweep(ctx: TeardownContext) -> None:
    """Sweep the #1472 replaceable residue via the safety-contracted tool."""
    subheader("Post-destroy leftover sweep (account_recovery)")
    if ctx.dry_run:
        info("[DRY-RUN] Would run account_recovery sweep.")
        return
    report = account_recovery(ctx.env, ctx.profile, sweep=True, dry_run=False)
    info(report.render())
    if report.failures:
        raise TeardownError(f"account_recovery reported {len(report.failures)} failed check(s)")


def verify_env_empty(ctx: TeardownContext) -> None:
    """Fail closed if any tagged env resource in the verify set still remains."""
    subheader("Post-destroy verification")
    if ctx.dry_run:
        info("[DRY-RUN] Would verify the environment is empty.")
        return
    arns = [
        arn for arn in env_tagged_arns(ctx, _VERIFY_RESOURCE_TYPES) if _bucket_name_from_arn(arn) != ctx.state_bucket
    ]
    if arns:
        for arn in arns:
            error(f"::error::residual resource remains: {arn}")
        raise TeardownError(f"{len(arns)} tagged {ctx.env} resource(s) remain after teardown")
    success(f"Environment {ctx.env} is empty (verify set clean).")


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #


def _destroy_named(ctx: TeardownContext, name: str) -> None:
    """Destroy the single layer with the given name."""
    for layer in LAYERS:
        if layer.name == name:
            destroy_layer(ctx, layer)
            return


def teardown(ctx: TeardownContext) -> None:
    """Destroy every layer in order, then sweep and verify."""
    subheader(f"AWS teardown: env={ctx.env} region={ctx.region} bucket={ctx.state_bucket}")
    for layer in LAYERS:
        _destroy_named(ctx, layer.name)
    run_account_recovery_sweep(ctx)
    verify_env_empty(ctx)
    success(f"Teardown complete for {ctx.env}.")
