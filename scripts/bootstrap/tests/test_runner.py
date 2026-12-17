"""Tests for runner.py module."""

from unittest.mock import MagicMock

import pytest


def _cfg():
    from runner import RunnerConfig

    return RunnerConfig(
        env="dev",
        region="us-east-2",
        github_org="my-org",
        github_repo="my-repo",
        aws_profile="my-profile",
    )


class TestRunnerConfig:
    """Tests for RunnerConfig dataclass."""

    def test_creates_config_with_all_fields(self, mock_deploy):
        """Should create config with all required fields."""
        from runner import RunnerConfig

        config = RunnerConfig(
            env="dev",
            region="us-east-2",
            github_org="test-org",
            github_repo="test-repo",
            aws_profile="test-profile",
        )
        assert config.env == "dev"
        assert config.region == "us-east-2"
        assert config.github_org == "test-org"
        assert config.github_repo == "test-repo"
        assert config.aws_profile == "test-profile"


class TestGetRunnerConfig:
    """Tests for get_runner_config factory function."""

    def test_creates_config_with_params(self, mock_deploy):
        """Should create config with provided parameters."""
        from runner import get_runner_config

        config = get_runner_config(
            env="dev",
            region="us-west-2",
            github_org="my-org",
            github_repo="my-repo",
            aws_profile="my-profile",
        )
        assert config.env == "dev"
        assert config.region == "us-west-2"
        assert config.github_org == "my-org"
        assert config.github_repo == "my-repo"
        assert config.aws_profile == "my-profile"


class TestMintRegistrationToken:
    """A per-runner registration token is minted via gh api, never logged."""

    def test_dry_run_mints_nothing(self, mock_deploy):
        from runner import mint_registration_token

        token = mint_registration_token(_cfg(), dry_run=True)

        assert token is None
        mock_deploy.run_cmd.assert_not_called()

    def test_calls_repo_registration_token_endpoint(self, mock_deploy):
        from runner import mint_registration_token

        mock_deploy.run_cmd.return_value = MagicMock(stdout="AAAAREGTOKEN1234\n")

        token = mint_registration_token(_cfg())

        assert token == "AAAAREGTOKEN1234"
        argv = mock_deploy.run_cmd.call_args[0][0]
        assert argv[0] == "gh"
        assert "api" in argv
        assert any("repos/my-org/my-repo/actions/runners/registration-token" in a for a in argv)
        # Token comes back on stdout; the tool must capture (not stream) it.
        assert mock_deploy.run_cmd.call_args.kwargs.get("capture") is True


class TestMintErrors:
    """mint fails closed when the API returns no token."""

    def test_empty_token_exits(self, mock_deploy):
        from runner import mint_registration_token

        mock_deploy.run_cmd.return_value = MagicMock(stdout="\n")
        cfg = _cfg()
        with pytest.raises(SystemExit):
            mint_registration_token(cfg)
