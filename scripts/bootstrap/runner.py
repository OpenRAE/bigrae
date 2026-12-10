"""GitHub Actions runner registration token for the GCP runner (#1546).

The AWS self-hosted runner was removed with the GitHub-less AWS deployment
(#2573). The GCP runner registration (``gcp_runner.py``) still mints one
single-use registration token per runner through ``gh api``. The token is held
in memory only and is never logged, written to disk, or passed to Terraform.
"""

from dataclasses import dataclass

from bootstrap_core import error, info, run_cmd


@dataclass
class RunnerConfig:
    """Configuration for GitHub Runner setup."""

    env: str
    region: str
    github_org: str
    github_repo: str
    aws_profile: str


def get_runner_config(
    env: str,
    region: str,
    github_org: str,
    github_repo: str,
    aws_profile: str,
) -> RunnerConfig:
    """Create a RunnerConfig from deployment parameters."""
    return RunnerConfig(
        env=env,
        region=region,
        github_org=github_org,
        github_repo=github_repo,
        aws_profile=aws_profile,
    )


def mint_registration_token(config: RunnerConfig, *, dry_run: bool = False) -> str | None:
    """Mint a single-use GitHub Actions registration token via the repo API.

    Returns the token (held in memory only), or None in dry-run. `gh api` reads
    the operator's existing GitHub auth. The token is never logged (captured, not
    streamed), written to disk, or passed to Terraform. Mint one per runner.
    """
    if dry_run:
        info("[DRY-RUN] Would mint a single-use GitHub registration token (one per runner)")
        return None

    result = run_cmd(
        [
            "gh",
            "api",
            "-X",
            "POST",
            f"/repos/{config.github_org}/{config.github_repo}/actions/runners/registration-token",
            "--jq",
            ".token",
        ],
        capture=True,
    )
    token = (result.stdout or "").strip() if result else ""
    if not token:
        error("Failed to mint a GitHub Actions runner registration token (check `gh auth status`)")
        raise SystemExit(1)
    return token
