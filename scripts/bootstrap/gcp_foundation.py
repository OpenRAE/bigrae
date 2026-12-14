"""Bootstrap the backend and independently owned GCP identity root.

The inputs select one of two modes:

- GitHub mode: ``purpose_contexts`` names the GitHub execution tuples. The root
  creates the Workload Identity pool and provider for the verified repository.
  A developer build project (#2668) uses this mode with only the ``build`` and
  ``validate`` purposes; after the apply, the bootstrap writes the
  ``gcp-image-build`` and ``gcp-image-validate`` Environments of that repository.
- GitHub-less mode (ADR-070): ``purpose_contexts`` is absent or empty. The root
  creates no pool or provider and needs no GitHub repository or owner IDs. The
  named ``impersonation_principals`` may impersonate the deploy, release-scan,
  and destroy identities, and the root creates the deployment config bucket.

Before the apply, the bootstrap compares the saved plan with the trust that the
inputs authorize (``check_tf_gcp_wif_trust/_resolved_plan.py``), so a plan can not
add a provider, a federated binding, or an impersonation grant that the inputs
do not name.
"""

import importlib.util
import json
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bootstrap_core import confirm, gcloud_resource_exists, get_repo_root, info, run_cmd, run_cmd_secret_stdin, warn
from gcp_image_network import (
    ImagePlacement,
    export_qualification_fingerprint,
    require_export_qualification,
    require_private_export_workers,
    verify_placement,
)
from gcp_process import ProcessRunner, scoped_environment
from gcp_terraform import transient_cause

# Purposes whose GitHub Environments the bootstrap writes (#2668, #2672, ADR-070).
# Only guest-image build and validation projects federate with GitHub Actions;
# tenant lifecycle purposes use GitHub-less impersonation_principals.
IMAGE_PURPOSES = ("build", "validate")
# packer-gcp.yml binds these Environments and calls the validation workflow,
# so both purposes run under its workflow ref on a protected branch.
IMAGE_ENVIRONMENTS = {"build": "gcp-image-build", "validate": "gcp-image-validate"}
IMAGE_WORKFLOW = "packer-gcp.yml"
IMAGE_PROTECTED_REFS = ("refs/heads/dev", "refs/heads/main")
# Service-account ID suffix of each purpose identity (modules/cicd-oidc-identity).
_SERVICE_ACCOUNT_SUFFIXES = {
    "build": "packer",
    "builder_vm": "builder",
    "validate": "validate",
    "release_scan": "scan",
    "deploy": "deploy",
    "destroy": "destroy",
}
# State addresses of the federation resources (modules/cicd-oidc-identity).
_POOL_ADDRESS = "module.cicd_oidc_identity.google_iam_workload_identity_pool.github[0]"
_PROVIDER_ADDRESS = "module.cicd_oidc_identity.google_iam_workload_identity_pool_provider.github[0]"
_PROVIDER_ID = "github"
# A new service account can be unknown to IAM for a short time after the apply
# creates it, and a new Storage service agent key grant can take time to reach the
# bucket update that sets the default key (#2564).
_APPLY_ATTEMPTS = 6
_APPLY_RETRY_SECONDS = 20
_NO_INPUT = "-input=false"

# GCP naming rules. The bucket rule matches the cicd-oidc
# terraform_state_bucket_name validation. A value that starts with "-" can
# not match, so gcloud can not parse an input as a flag.
_PROJECT_ID_RE = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_BUCKET_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
_REGION_RE = re.compile(r"[a-z]+-[a-z]+\d+", re.ASCII)

_COMMON_INPUTS = frozenset(
    {
        "project_id",
        "project_number",
        "environment",
        "name_prefix",
        "terraform_state_bucket_name",
        "release_evidence_bucket_name",
    }
)
_GITHUB_INPUTS = frozenset({"github_org", "github_repo", "github_repository_id", "github_owner_id"})
_GITHUB_LESS_INPUTS = frozenset({"impersonation_principals", "deployment_config_bucket_name"})
# The lifecycle identities that the GitHub-less commands impersonate.
IMPERSONATED_PURPOSES = ("deploy", "release_scan", "destroy")


def _require_image_context(purpose: str, context: object, workflows: str) -> None:
    """Require the fixed Environment, a protected branch, and the packer-gcp.yml workflow ref."""
    if not isinstance(context, dict):
        raise ValueError(f"{purpose} purpose contexts must be objects")
    if context.get("environment") != IMAGE_ENVIRONMENTS[purpose]:
        raise ValueError(f"{purpose} purpose context must name the {IMAGE_ENVIRONMENTS[purpose]!r} GitHub Environment")
    ref = context.get("ref")
    if ref not in IMAGE_PROTECTED_REFS:
        raise ValueError(f"{purpose} purpose context must bind {' or '.join(IMAGE_PROTECTED_REFS)}; got ref={ref!r}")
    if context.get("workflow_ref") != f"{workflows}@{ref}" or context.get("reusable_workflow_ref"):
        raise ValueError(f"{purpose} purpose context must name the workflow {workflows}@{ref}")


def _require_image_contexts(inputs: dict[str, object]) -> None:
    """Check the contexts and buckets that the image workflows need (#2668, #2672, ADR-070)."""
    contexts: dict[str, object] = inputs["purpose_contexts"]  # type: ignore[assignment]
    retired = sorted(set(contexts) - set(IMAGE_PURPOSES))
    if retired:
        raise ValueError(
            "Foundation input purpose_contexts supports only image purposes (build, validate); "
            "retired or lifecycle purposes must use GitHub-less impersonation_principals (ADR-070): "
            + ", ".join(retired)
        )
    if any(not isinstance(items, list) or not items for items in contexts.values()):
        raise ValueError("Foundation input purpose_contexts entries must be non-empty lists")
    workflows = f"{inputs['github_org']}/{inputs['github_repo']}/.github/workflows/{IMAGE_WORKFLOW}"
    for purpose in IMAGE_PURPOSES:
        for context in contexts.get(purpose, []):  # type: ignore[union-attr]
            _require_image_context(purpose, context, workflows)
    if _builds_images(inputs):
        # The image workflows store evidence in <project>-release-evidence.
        expected = f"{inputs['project_id']}-release-evidence"
        if inputs["release_evidence_bucket_name"] != expected:
            raise ValueError(
                f"Foundation input release_evidence_bucket_name must be {expected!r}; "
                "the image workflows use that bucket"
            )


def _builds_images(inputs: dict[str, object]) -> bool:
    """True when the inputs name a build or validate context."""
    contexts = inputs.get("purpose_contexts") or {}
    return any(contexts.get(purpose) for purpose in IMAGE_PURPOSES)  # type: ignore[union-attr]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object, rejecting a key that appears more than once."""
    document: dict[str, object] = {}
    for key, value in pairs:
        if key in document:
            raise ValueError(f"Foundation inputs repeat the key {key!r}")
        document[key] = value
    return document


def _load_inputs(path: Path) -> dict[str, object]:
    """Read the foundation inputs: one JSON object with unique keys."""
    try:
        inputs = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)
    except json.JSONDecodeError:
        raise ValueError("Foundation inputs are not valid JSON") from None
    if not isinstance(inputs, dict):
        raise ValueError("Foundation inputs must be a JSON object")
    if "purpose_contexts" in inputs and not isinstance(inputs["purpose_contexts"], dict):
        raise ValueError("Foundation input purpose_contexts must be an object")
    return inputs


def _require_gcp_name(field: str, value: object, pattern: re.Pattern[str]) -> str:
    """Return a foundation input value only when it is a valid GCP resource name."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Foundation input {field} is not a valid GCP name: {value!r}")
    return value


def _require_inputs(inputs: dict[str, object], required: frozenset[str]) -> None:
    """Stop when any ``required`` foundation input is missing."""
    missing = sorted(required - inputs.keys())
    if missing:
        raise ValueError("Missing foundation inputs: " + ", ".join(missing))


def _validate_github_less(inputs: dict[str, object]) -> None:
    """Check the GitHub-less inputs: named principals for every lifecycle purpose and no GitHub IDs."""
    _require_inputs(inputs, _COMMON_INPUTS | _GITHUB_LESS_INPUTS)
    github = sorted(field for field in _GITHUB_INPUTS if inputs.get(field))
    if github:
        raise ValueError(
            "A foundation without GitHub federation takes no GitHub inputs; remove "
            + ", ".join(github)
            + " or set purpose_contexts"
        )
    principals = inputs["impersonation_principals"]
    if not isinstance(principals, dict) or any(
        not isinstance(principals.get(purpose), list) or not principals.get(purpose)
        for purpose in IMPERSONATED_PURPOSES
    ):
        raise ValueError(
            "impersonation_principals must name at least one principal for each of: " + ", ".join(IMPERSONATED_PURPOSES)
        )
    _require_gcp_name("deployment_config_bucket_name", inputs["deployment_config_bucket_name"], _BUCKET_NAME_RE)
    # gcp-deploy and gcp-destroy derive these bucket names from the project.
    project = inputs["project_id"]
    for field, expected in (
        ("terraform_state_bucket_name", f"{project}-terraform-state"),
        ("release_evidence_bucket_name", f"{project}-release-evidence"),
    ):
        if inputs[field] != expected:
            raise ValueError(f"Foundation input {field} must be {expected!r}; the deploy commands use that bucket")


def _github_repository(inputs: dict[str, object]) -> str:
    """Validate the configured GitHub repository before passing it to the CLI."""
    owner, name = inputs["github_org"], inputs["github_repo"]
    if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", owner):
        raise ValueError("Invalid foundation GitHub owner.")
    if not isinstance(name, str) or name in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise ValueError("Invalid foundation GitHub repository name.")
    return f"{owner}/{name}"


def _verify_github_repository(inputs: dict[str, object]) -> None:
    """Bind the GitHub mode to the immutable repository IDs that GitHub reports."""
    with scoped_environment({"GH_REPO": _github_repository(inputs), "GH_HOST": "github.com"}):
        result = run_cmd(["gh", "api", "repos/{owner}/{repo}"], capture=True)
    repository = json.loads(result.stdout)
    if (str(repository["id"]), str(repository["owner"]["id"])) != (
        str(inputs["github_repository_id"]),
        str(inputs["github_owner_id"]),
    ):
        raise ValueError("Foundation repository IDs do not match GitHub")


def bootstrap_gcp_foundation(inputs_path: str, *, dry_run: bool = False) -> None:
    """Apply explicit foundation inputs before runners, image bakes, or platform."""
    path = Path(inputs_path).resolve(strict=True)
    inputs = _load_inputs(path)
    github_mode = bool(inputs.get("purpose_contexts"))
    _require_inputs(
        inputs,
        _COMMON_INPUTS | (_GITHUB_INPUTS | {"purpose_contexts"} if github_mode else _GITHUB_LESS_INPUTS),
    )
    project = _require_gcp_name("project_id", inputs["project_id"], _PROJECT_ID_RE)
    bucket = _require_gcp_name("terraform_state_bucket_name", inputs["terraform_state_bucket_name"], _BUCKET_NAME_RE)
    region = _require_gcp_name("region", inputs.get("region", "us-central1"), _REGION_RE)
    if github_mode:
        _require_image_contexts(inputs)
    else:
        _validate_github_less(inputs)
    with tempfile.TemporaryDirectory(prefix="shifter-gcp-foundation-") as staging:
        # Terraform, its gcs backend, and the Google client libraries run as the
        # caller's ADC. Pin the quota project to the foundation project, so a stale
        # ADC quota project cannot fail the run (#2584). A private TF_DATA_DIR keeps
        # the backend configuration out of the checkout (#2586).
        overlay = {"GOOGLE_CLOUD_QUOTA_PROJECT": project, "TF_DATA_DIR": str(Path(staging) / "terraform-data")}
        with scoped_environment(overlay):
            _apply_foundation(
                inputs, path, Path(staging), project=project, bucket=bucket, region=region, dry_run=dry_run
            )


def _apply_foundation(
    inputs: dict[str, object], path: Path, staging: Path, *, project: str, bucket: str, region: str, dry_run: bool
) -> None:
    """Enable the APIs, create the state bucket, and apply the cicd-oidc root from a saved plan."""
    root = get_repo_root() / "platform/terraform/gcp/global/cicd-oidc"
    tf = ["terraform", f"-chdir={root}"]
    if not dry_run:
        _confirm_foundation(inputs, project)
    run_cmd(
        [
            "gcloud",
            "services",
            "enable",
            "iam.googleapis.com",
            "iamcredentials.googleapis.com",
            "sts.googleapis.com",
            "compute.googleapis.com",
            "iap.googleapis.com",
            "cloudbuild.googleapis.com",
            "artifactregistry.googleapis.com",
            "storage.googleapis.com",
            "cloudkms.googleapis.com",
            "--project",
            project,
        ],
        dry_run=dry_run,
    )
    if dry_run or not gcloud_resource_exists(["gcloud", "storage", "buckets", "describe", f"gs://{bucket}"]):
        run_cmd(
            [
                "gcloud",
                "storage",
                "buckets",
                "create",
                f"gs://{bucket}",
                "--project",
                project,
                "--location",
                region,
                "--uniform-bucket-level-access",
                "--public-access-prevention",
            ],
            dry_run=dry_run,
        )
    run_cmd(["gcloud", "storage", "buckets", "update", f"gs://{bucket}", "--versioning"], dry_run=dry_run)
    run_cmd(
        [*tf, "init", "-reconfigure", f"-backend-config=bucket={bucket}", "-backend-config=prefix=cicd-oidc"],
        dry_run=dry_run,
    )
    if inputs.get("purpose_contexts") and not dry_run:
        _restore_federation(
            tf, _var_files(inputs, path, staging), project=project, pool_id=f"{inputs['name_prefix']}-github"
        )
    _plan_and_apply(tf, inputs, path, staging, dry_run=dry_run)
    outputs = {} if dry_run else _terraform_outputs(tf)
    if not dry_run:
        from gcp_storage_cmek import migrate_buckets

        # A bucket default key applies only to new writes; move the live objects too (#2564).
        migrate_buckets(ProcessRunner(), outputs.get("storage_cmek_buckets"))  # type: ignore[arg-type]
    if _builds_images(inputs):
        publish_image_environments(inputs, outputs, dry_run=dry_run)


def _apply_saved_plan(tf: list[str], plan: str) -> str | None:
    """Apply a saved plan; return None on success, or the command output on failure."""
    result = run_cmd([*tf, "apply", _NO_INPUT, plan], check=False, capture=True)
    output = "" if result is None else f"{result.stdout or ''}\n{result.stderr or ''}"
    print(output.strip())
    return None if result is not None and result.returncode == 0 else output


def _plan_and_apply(
    tf: list[str],
    inputs: dict[str, object],
    path: Path,
    staging: Path,
    *,
    dry_run: bool,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Apply a checked saved plan; after an IAM propagation error, plan, check, and apply again (#2732)."""
    plan = str(staging / "foundation.tfplan")
    for attempt in range(1, _APPLY_ATTEMPTS + 1):
        run_cmd([*tf, "plan", _NO_INPUT, *_var_files(inputs, path, staging), f"-out={plan}"], dry_run=dry_run)
        if dry_run:
            run_cmd([*tf, "apply", _NO_INPUT, plan], dry_run=True)
            return
        _verify_saved_plan(tf, plan, inputs)
        failure = _apply_saved_plan(tf, plan)
        if failure is None:
            return
        cause = transient_cause(failure)
        if attempt == _APPLY_ATTEMPTS or cause != "an IAM propagation error":
            raise SystemExit(1)
        warn(f"Foundation apply hit {cause}; planning again in {_APPLY_RETRY_SECONDS}s ({attempt}/{_APPLY_ATTEMPTS})")
        # Read time.sleep at call time, so a test that replaces it does not wait.
        (sleep or time.sleep)(_APPLY_RETRY_SECONDS)


def _restore_federation(tf: list[str], var_files: list[str], *, project: str, pool_id: str) -> None:
    """Restore a soft-deleted pool and provider, and adopt them into state (#2732).

    A foundation that turns federation off deletes the pool. GCP keeps a deleted pool
    and its ID for 30 days, so turning federation on again in that time fails with
    409 unless the bootstrap restores the pool and imports it.
    """
    pool = f"projects/{project}/locations/global/workloadIdentityPools/{pool_id}"
    pool_args = [pool_id, "--location=global", f"--project={project}"]
    provider_args = [_PROVIDER_ID, f"--workload-identity-pool={pool_id}", "--location=global", f"--project={project}"]
    resources = (
        (["gcloud", "iam", "workload-identity-pools"], pool_args, _POOL_ADDRESS, pool),
        (
            ["gcloud", "iam", "workload-identity-pools", "providers"],
            provider_args,
            _PROVIDER_ADDRESS,
            f"{pool}/providers/{_PROVIDER_ID}",
        ),
    )
    listed = run_cmd([*tf, "state", "list"], check=False, capture=True)
    in_state = set((listed.stdout or "").split()) if listed is not None and listed.returncode == 0 else set()
    for group, args, address, resource_id in resources:
        described = run_cmd([*group, "describe", *args, "--format=value(state)"], check=False, capture=True)
        if described is None or described.returncode != 0:
            return
        if described.stdout.strip() == "DELETED":
            run_cmd([*group, "undelete", *args])
            info(f"Restored the deleted federation resource {resource_id}")
        if address not in in_state:
            run_cmd([*tf, "import", _NO_INPUT, *var_files, address, resource_id])


def _confirm_foundation(inputs: dict[str, object], project: str) -> None:
    """Check the project number and the repository IDs, then ask the operator to proceed."""
    result = run_cmd(["gcloud", "projects", "describe", project, "--format=value(projectNumber)"], capture=True)
    if result.stdout.strip() != str(inputs["project_number"]):
        raise ValueError("Foundation project number does not match the selected project")
    if inputs.get("purpose_contexts"):
        _verify_github_repository(inputs)
        trusted = f"for {inputs['github_org']}/{inputs['github_repo']}"
    else:
        trusted = "without GitHub federation"
    if not confirm(f"Bootstrap foundation in {project} {trusted}? Evidence retention locks for 90 days."):
        raise SystemExit("Foundation bootstrap cancelled")


def _var_files(inputs: dict[str, object], path: Path, staging: Path) -> list[str]:
    """Return the -var-file arguments of the foundation plan."""
    qualification_fields = {"image_export_qualification_build_id", "image_export_qualification_location"}
    if qualification_fields.intersection(inputs):
        path = staging / "foundation.tfvars.json"
        terraform_values = {key: value for key, value in inputs.items() if key not in qualification_fields}
        path.write_text(json.dumps(terraform_values), encoding="utf-8")
    var_files = [f"-var-file={path}"]
    if not inputs.get("purpose_contexts"):
        # The federation inputs have no Terraform default (ADR-069), so the
        # GitHub-less mode sets them to empty values explicitly.
        federation_off = staging / "github-less.tfvars.json"
        federation_off.write_text(
            json.dumps({"purpose_contexts": {}, "github_repository_id": "", "github_owner_id": ""}),
            encoding="utf-8",
        )
        var_files.append(f"-var-file={federation_off}")
    return var_files


def _service_account_name(inputs: dict[str, object], purpose: str) -> str:
    """Return the resource name of one purpose identity."""
    project = inputs["project_id"]
    account = str(inputs["name_prefix"]).replace("-", "") + "-" + _SERVICE_ACCOUNT_SUFFIXES[purpose]
    return f"projects/{project}/serviceAccounts/{account}@{project}.iam.gserviceaccount.com"


def _subject_prefix(inputs: dict[str, object]) -> str:
    """Return the GitHub OIDC subject prefix that the provider binds."""
    org, repo = inputs["github_org"], inputs["github_repo"]
    if inputs.get("github_subject_format", "immutable") == "immutable":
        return f"repo:{org}@{inputs['github_owner_id']}/{repo}@{inputs['github_repository_id']}"
    return f"repo:{org}/{repo}"


def _trust_condition(inputs: dict[str, object]) -> str:
    """Render the provider condition exactly as the identity module does.

    Terraform iterates a map in key order and a list in list order.
    """
    contexts: dict[str, list[dict[str, str]]] = inputs.get("purpose_contexts") or {}  # type: ignore[assignment]
    prefix = _subject_prefix(inputs)
    alternatives = []
    for purpose in sorted(contexts):
        for context in contexts[purpose]:
            reusable = context.get("reusable_workflow_ref", "")
            clause = (
                f"(assertion.sub == '{prefix}:environment:{context['environment']}' && "
                f"assertion.ref == '{context['ref']}' && assertion.workflow_ref == '{context['workflow_ref']}'"
                + (f" && assertion.job_workflow_ref == '{reusable}'" if reusable else "")
                + ")"
            )
            alternatives.append(clause)
    return (
        f"assertion.repository == '{inputs['github_org']}/{inputs['github_repo']}' && "
        f"assertion.repository_id == '{inputs['github_repository_id']}' && "
        f"assertion.repository_owner_id == '{inputs['github_owner_id']}' && "
        "assertion.event_name == 'workflow_dispatch' && (" + " || ".join(alternatives) + ")"
    )


def expected_trust(inputs: dict[str, object]) -> dict[str, object]:
    """Derive the exact trust that the inputs authorize, for the saved-plan comparison."""
    contexts: dict[str, list[dict[str, str]]] = inputs.get("purpose_contexts") or {}  # type: ignore[assignment]
    impersonation: dict[str, list[str]] = inputs.get("impersonation_principals") or {}  # type: ignore[assignment]
    # The builder identity exists for a build purpose or a foundation image-build network (#2679).
    builder = {"build"} if inputs.get("enable_image_build_network") else set()
    purposes = {*builder, *contexts, *impersonation}
    # The role-less builder VM identity exists with the builder identity (#3063).
    if "build" in purposes:
        purposes.add("builder_vm")
    federated = bool(contexts)
    return {
        "attribute_condition": _trust_condition(inputs) if federated else "",
        "project_id": inputs["project_id"],
        "project_number": str(inputs["project_number"]),
        "name_prefix": inputs["name_prefix"],
        "purpose_subjects": {
            purpose: sorted({f"{_subject_prefix(inputs)}:environment:{context['environment']}" for context in items})
            for purpose, items in contexts.items()
        },
        "service_accounts": {purpose: _service_account_name(inputs, purpose) for purpose in sorted(purposes)},
        "impersonation": {purpose: list(members) for purpose, members in impersonation.items()},
    }


def _load_plan_check() -> Callable[[dict[str, Any], dict[str, Any]], list[str]]:
    """Load the product saved-plan trust check from the checkout or the deployer image."""
    path = get_repo_root() / "scripts/check_tf_gcp_wif_trust/_resolved_plan.py"
    spec = importlib.util.spec_from_file_location("bigrae_resolved_wif_policy", path)
    if spec is None or spec.loader is None:
        raise ValueError("The saved-plan trust check is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_resolved_plan


def _verify_saved_plan(tf: list[str], plan: str, inputs: dict[str, object]) -> None:
    """Stop before the apply when the saved plan differs from the authorized trust."""
    result = run_cmd([*tf, "show", "-json", plan], capture=True)
    try:
        document = json.loads(result.stdout or "")
    except json.JSONDecodeError:
        raise ValueError("The saved foundation plan is not readable") from None
    errors = _load_plan_check()(document, expected_trust(inputs))
    if errors:
        raise ValueError("The saved foundation plan differs from the authorized trust: " + "; ".join(errors))


def _terraform_outputs(tf: list[str]) -> dict[str, object]:
    """Return the root output values after the apply."""
    result = run_cmd([*tf, "output", "-json"], capture=True)
    try:
        document = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        raise ValueError("The foundation outputs are not readable") from None
    return {name: item.get("value") for name, item in document.items() if isinstance(item, dict)}


def _image_output(outputs: dict[str, object], name: str) -> str:
    """Return an image output as text, with an empty value for an unset output."""
    return str(outputs.get(name) or "")


def image_environment_values(
    inputs: dict[str, object], outputs: dict[str, object]
) -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    """Return the secrets and variables of each image Environment (#2668)."""
    common_secrets = {
        "GCP_WORKLOAD_IDENTITY_PROVIDER": _image_output(outputs, "workload_identity_provider"),
        "GCP_PROJECT_ID": str(inputs["project_id"]),
    }
    network = {
        "GCP_REGION": str(inputs.get("region", "us-central1")),
        "GCP_PACKER_NETWORK": _image_output(outputs, "image_build_network_name"),
        "GCP_PACKER_NETWORK_ID": _image_output(outputs, "image_build_network_id"),
        "GCP_PACKER_SUBNETWORK": _image_output(outputs, "image_build_subnetwork_name"),
    }
    by_purpose = {
        "build": (
            {
                **common_secrets,
                "GCP_PACKER_BUILD_SERVICE_ACCOUNT": _image_output(outputs, "packer_build_service_account_email"),
                "GCP_PACKER_BUILDER_VM_SERVICE_ACCOUNT": _image_output(
                    outputs, "packer_builder_vm_service_account_email"
                ),
            },
            {
                **network,
                "GCP_PACKER_USE_INTERNAL_IP": "true",
                "GCP_GCE_BASE_IMAGE_BUCKET": _image_output(outputs, "image_export_bucket_name"),
            },
        ),
        "validate": (
            {
                **common_secrets,
                "GCP_PACKER_VALIDATE_SERVICE_ACCOUNT": _image_output(outputs, "packer_validate_service_account_email"),
            },
            dict(network),
        ),
    }
    contexts: dict[str, list[dict[str, str]]] = inputs["purpose_contexts"]  # type: ignore[assignment]
    values: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    for purpose in IMAGE_PURPOSES:
        if contexts.get(purpose):
            values[IMAGE_ENVIRONMENTS[purpose]] = by_purpose[purpose]
    return values


def _environment_branches(inputs: dict[str, object], environment: str) -> list[str]:
    """Return the protected branches that the contexts of one Environment name."""
    contexts: dict[str, list[dict[str, str]]] = inputs["purpose_contexts"]  # type: ignore[assignment]
    refs = {
        context["ref"]
        for purpose in IMAGE_PURPOSES
        for context in contexts.get(purpose, [])
        if context["environment"] == environment
    }
    return [ref.removeprefix("refs/heads/") for ref in IMAGE_PROTECTED_REFS if ref in refs]


def _require_image_values(values: dict[str, tuple[dict[str, str], dict[str, str]]]) -> None:
    """Stop before any write when a root output that the image workflows need is empty."""
    missing = sorted(
        {
            name
            for secrets, variables in values.values()
            for name, value in {**secrets, **variables}.items()
            if not value
        }
    )
    if missing:
        raise ValueError(
            "The build project lacks image outputs (" + ", ".join(missing) + "); "
            "set enable_image_build_network and enable_image_export_storage"
        )


def _write_environment(environment: str, branches: list[str], *, dry_run: bool) -> None:
    """Create or update one Environment that admits only ``branches``."""
    api = f"repos/{{owner}}/{{repo}}/environments/{environment}"
    run_cmd(
        [
            "gh",
            "api",
            "--method",
            "PUT",
            api,
            "-F",
            "deployment_branch_policy[protected_branches]=false",
            "-F",
            "deployment_branch_policy[custom_branch_policies]=true",
        ],
        dry_run=dry_run,
        capture=True,
    )
    existing = run_cmd(
        ["gh", "api", f"{api}/deployment-branch-policies", "--jq", ".branch_policies[].name"],
        dry_run=dry_run,
        capture=True,
    )
    present = set((existing.stdout if existing else "").split())
    for branch in branches:
        if branch not in present:
            run_cmd(
                [
                    "gh",
                    "api",
                    "--method",
                    "POST",
                    f"{api}/deployment-branch-policies",
                    "-f",
                    f"name={branch}",
                    "-f",
                    "type=branch",
                ],
                dry_run=dry_run,
                capture=True,
            )


def _write_environment_values(
    environment: str, secrets: dict[str, str], variables: dict[str, str], *, dry_run: bool
) -> None:
    """Set the secrets on standard input and the variables of one Environment."""
    for name, value in secrets.items():
        status = run_cmd_secret_stdin(
            ["gh", "secret", "set", name, "--env", environment],
            secret_stdin=value,
            dry_run=dry_run,
        )
        if status != 0:
            raise ValueError(f"Cannot set the {name} secret of the {environment} Environment")
    for name, value in variables.items():
        run_cmd(
            ["gh", "variable", "set", name, "--env", environment, "--body", value],
            dry_run=dry_run,
            capture=True,
        )


def publish_image_environments(inputs: dict[str, object], outputs: dict[str, object], *, dry_run: bool) -> None:
    """Write the image Environments of the developer repository with ``gh`` (#2668).

    Each Environment admits only the protected branches of its contexts. Secret
    values travel to ``gh secret set`` on standard input, never in argv.
    """
    repository = _github_repository(inputs)
    values = image_environment_values(inputs, outputs)
    if not dry_run:
        _require_image_values(values)
        if values:
            _, placement = next(iter(values.values()))

            def read_cloud(argv: list[str]) -> str:
                """Return the readback from the cloud CLI."""
                return run_cmd(argv, capture=True).stdout

            binding = ImagePlacement(
                project=str(inputs["project_id"]),
                region=placement["GCP_REGION"],
                network=placement["GCP_PACKER_NETWORK"],
                network_id=placement["GCP_PACKER_NETWORK_ID"],
                subnet=placement["GCP_PACKER_SUBNETWORK"],
            )
            policy = require_private_export_workers(read_cloud, binding.project)
            service_account = str(outputs.get("packer_build_service_account_email") or "")
            bucket = str(outputs.get("image_export_bucket_name") or "")
            qualified_at = require_export_qualification(
                read_cloud,
                binding,
                build_id=inputs.get("image_export_qualification_build_id"),
                build_location=inputs.get("image_export_qualification_location", binding.region),
                service_account=service_account,
                bucket=bucket,
            )
            verify_placement(read_cloud, binding, created_before=qualified_at)
            for _, variables in values.values():
                if "GCP_GCE_BASE_IMAGE_BUCKET" in variables:
                    variables["GCP_PACKER_EXPORT_QUALIFICATION"] = export_qualification_fingerprint(
                        binding, service_account, bucket, policy
                    )
    with scoped_environment({"GH_REPO": repository, "GH_HOST": "github.com"}):
        for environment in IMAGE_ENVIRONMENTS.values():
            if environment in values:
                secrets, variables = values[environment]
                _write_environment(environment, _environment_branches(inputs, environment), dry_run=dry_run)
                _write_environment_values(environment, secrets, variables, dry_run=dry_run)
