"""
Behavior tests for the AWS image scripts.

Each test runs a checked-in script against controlled command shims and checks
its exit status, the commands it issues, and the files it produces. Template
validity is `test_packer_validate.py`, template policy is
`test_template_policy.py`, and ShellCheck and PSScriptAnalyzer run in the
packer-lint CI job.

Run with: pytest shifter/packer/tests/test_packer.py -v
"""

import base64
import fnmatch
import json
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
from powershell_harness import run_script

PACKER_DIR = Path(__file__).parent.parent
SCRIPTS_DIR = PACKER_DIR / "scripts"


SEALED_SHADOW = "root:*:19000:0:99999:7:::\nkali:*:19000:0:99999:7:::\nadmin:!:19000:0:99999:7:::\n"


class TestCleanup:
    """cleanup.sh seals a Linux image: no shared host keys, history, daemon identity, or password."""

    @pytest.fixture
    def run_cleanup(self, tmp_path):
        commands = tmp_path / "bin"
        commands.mkdir()
        log = tmp_path / "commands.jsonl"
        shim = textwrap.dedent(
            f"""\
            #!{shutil.which("python3")}
            import json, os, sys
            from pathlib import Path
            command = Path(sys.argv[0]).name
            with open(os.environ['CLEANUP_TEST_LOG'], 'a') as handle:
                handle.write(json.dumps([command, *sys.argv[1:]]) + '\\n')
            if command == 'systemctl' and os.environ['CLEANUP_TEST_STOP_FAILURE'] == '1':
                sys.exit(1)
            if command == 'getent':
                sys.stdout.write(os.environ['CLEANUP_TEST_SHADOW'])
            """
        )
        for name in ("apt-get", "rm", "find", "journalctl", "systemctl", "dockerd", "getent"):
            path = commands / name
            path.write_text(shim)
            path.chmod(0o700)

        def run(stop_failure=False, shadow=SEALED_SHADOW):
            env = {
                **os.environ,
                "PATH": str(commands),
                "CLEANUP_TEST_LOG": str(log),
                "CLEANUP_TEST_STOP_FAILURE": str(int(stop_failure)),
                "CLEANUP_TEST_SHADOW": shadow,
            }
            result = subprocess.run(  # noqa: S603  # fixed repository script with all external commands shimmed
                [shutil.which("bash"), str(SCRIPTS_DIR / "common" / "cleanup.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            return result, [json.loads(line) for line in log.read_text().splitlines()]

        return run

    @staticmethod
    def _removes(calls, pattern):
        """True when an `rm` call removes only paths that match the pattern (expanded or not)."""
        return any(
            call[0] == "rm" and len(call) > 2 and all(fnmatch.fnmatch(path, pattern) for path in call[2:])
            for call in calls
        )

    def test_host_keys_and_shell_history_are_removed(self, run_cleanup):
        result, calls = run_cleanup()
        assert result.returncode == 0, result.stderr
        assert self._removes(calls, "/etc/ssh/ssh_host_*")
        assert ["rm", "-f", "/root/.bash_history"] in calls
        assert self._removes(calls, "/home/*/.bash_history")
        assert ["apt-get", "clean"] in calls

    @pytest.mark.parametrize("stop_failure", [False, True])
    def test_daemon_identity_is_removed_only_after_successful_stop(self, run_cleanup, stop_failure):
        result, calls = run_cleanup(stop_failure)
        stop = ["systemctl", "stop", "docker.service", "docker.socket"]
        clear = ["rm", "-f", "/var/lib/docker/engine-id", "/etc/docker/key.json"]
        assert stop in calls
        assert (result.returncode != 0) == stop_failure
        if stop_failure:
            assert clear not in calls
        else:
            assert clear in calls
            assert calls.index(stop) < calls.index(clear)
        assert not any(call[0] == "rm" and "/var/lib/docker" in call[1:] for call in calls)

    @pytest.mark.parametrize(
        "entry",
        [
            "kali:$y$j9T$salt$hash:19000:0:99999:7:::",  # a hash: the account logs in with it
            "kali::19000:0:99999:7:::",  # empty: PAM nullok logs in with no password
        ],
    )
    def test_account_with_a_usable_password_fails_the_seal(self, run_cleanup, entry):
        result, _ = run_cleanup(shadow=SEALED_SHADOW + entry + "\n")
        assert result.returncode != 0
        assert "kali" in result.stderr
        assert "root" not in result.stderr

    def test_locked_and_disabled_accounts_pass_the_seal(self, run_cleanup):
        result, calls = run_cleanup()
        assert result.returncode == 0, result.stderr
        assert ["getent", "shadow"] in calls


FIXED_PHP = "8.1.2-1ubuntu2.28"
PHP81_PACKAGES = ("libapache2-mod-php8.1", "php8.1", "php8.1-cli", "php8.1-common", "php8.1-mysql")
PHP_FLOOR_SCRIPT = SCRIPTS_DIR / "ubuntu" / "php-security-floor.sh"


@pytest.fixture
def run_floor(tmp_path):
    """Run a PHP floor script against fake package state and a fixture OS release.

    A fake dpkg-query returns controlled package state, and a fake apache2ctl
    lists the loaded modules. The real `dpkg --compare-versions` does the Debian
    version ordering. The production script reads only /etc/os-release, so the
    test runs a copy that reads a fixture file instead.
    """
    if shutil.which("dpkg") is None:
        pytest.skip("dpkg is required for Debian version ordering")
    fakebin = tmp_path / "floor-bin"
    fakebin.mkdir()
    fake = fakebin / "dpkg-query"
    # Rows are: status<TAB>package<TAB>source<TAB>version.
    fake.write_text(
        "#!/bin/bash\n"
        'last="${!#}"\n'
        'if [[ "$last" == -f=* ]]; then cat "$FAKE_DPKG_ROWS"; exit "${FAKE_LIST_EXIT:-0}"; fi\n'
        'row="$(grep -P "^[^\\t]*\\t${last}\\t" "$FAKE_DPKG_ROWS" || true)"\n'
        '[[ -n "$row" ]] || exit 1\n'
        'printf "%s" "${row%%$\'\\t\'*}"\n'
    )
    fake.chmod(0o755)
    apache = fakebin / "apache2ctl"
    apache.write_text(
        '#!/bin/bash\necho "Loaded Modules:"\n[[ -n "$FAKE_PHP_MODULE" ]] && echo " php_module (shared)"\nexit 0\n'
    )
    apache.chmod(0o755)
    os_release = tmp_path / "os-release"
    script = tmp_path / "php-security-floor.sh"

    def run(rows, codename="jammy", php_module=True, list_exit=0, source=None):
        source = PHP_FLOOR_SCRIPT.read_text() if source is None else source
        script.write_text(source.replace("/etc/os-release", str(os_release)))
        script.chmod(0o755)
        rows_file = tmp_path / "rows.tsv"
        rows_file.write_text("".join(f"{state}\t{pkg}\t{src}\t{ver}\n" for state, pkg, src, ver in rows))
        os_release.write_text(f'VERSION_CODENAME="{codename}"\n')
        env = {
            **os.environ,
            "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_DPKG_ROWS": str(rows_file),
            "FAKE_PHP_MODULE": "1" if php_module else "",
            "FAKE_LIST_EXIT": str(list_exit),
        }
        return subprocess.run([str(script)], capture_output=True, text=True, env=env, check=False)  # noqa: S603

    return run


def _php81(version, state="ii "):
    return [(state, pkg, "php8.1", version) for pkg in PHP81_PACKAGES] + [
        ("ii ", "php-common", "php-defaults", "2:92ubuntu1"),
        ("ii ", "apache2", "apache2", "2.4.52-1ubuntu4.12"),
    ]


class TestUbuntuPhpSecurityFloor:
    """php-security-floor.sh fails the bake on a vulnerable PHP (#2556)."""

    def test_held_or_removal_selected_package_fails(self, run_floor):
        for state in ("hi ", "ri ", "pi ", "iH "):
            rows = _php81(FIXED_PHP)
            rows[2] = (state, "php8.1-cli", "php8.1", FIXED_PHP)
            result = run_floor(rows)
            assert result.returncode == 1, state
            assert "php8.1-cli must be installed, configured, and not held" in result.stderr

    def test_failed_inventory_query_fails_after_valid_rows(self, run_floor):
        result = run_floor(_php81(FIXED_PHP), list_exit=2)
        assert result.returncode == 1
        assert "dpkg-query could not list the installed packages" in result.stderr

    def test_apache_without_php_module_fails(self, run_floor):
        result = run_floor(_php81(FIXED_PHP), php_module=False)
        assert result.returncode == 1
        assert "Apache does not load the PHP module" in result.stderr

    def test_fixed_and_later_revisions_pass(self, run_floor):
        # 2.28 and 2.100 sort differently as strings; Debian ordering must accept both.
        for version in (FIXED_PHP, "8.1.2-1ubuntu2.100", "8.1.2-1ubuntu2.28.1"):
            result = run_floor(_php81(version))
            assert result.returncode == 0, (version, result.stderr)
            assert "OK (5 packages" in result.stdout

    def test_below_floor_fails(self, run_floor):
        for version in ("8.1.2-1ubuntu2.27", "8.1.2-1ubuntu2.3", "8.1.2-1build1"):
            result = run_floor(_php81(version))
            assert result.returncode == 1, version
            assert "below 8.1.2-1ubuntu2.28" in result.stderr

    def test_one_stale_package_fails(self, run_floor):
        rows = _php81(FIXED_PHP)
        rows[2] = ("ii ", "php8.1-cli", "php8.1", "8.1.2-1ubuntu2.20")
        result = run_floor(rows)
        assert result.returncode == 1
        assert "php8.1-cli 8.1.2-1ubuntu2.20 is below" in result.stderr

    def test_missing_or_unconfigured_module_fails(self, run_floor):
        missing = [row for row in _php81(FIXED_PHP) if row[1] != "libapache2-mod-php8.1"]
        assert run_floor(missing).returncode == 1
        unconfigured = run_floor(_php81(FIXED_PHP, state="iU "))
        assert unconfigured.returncode == 1
        assert "not installed and configured" in unconfigured.stderr

    def test_other_php_stream_fails(self, run_floor):
        rows = [*_php81(FIXED_PHP), ("ii ", "php8.3-common", "php8.3", "8.3.6-0ubuntu0.24.04.9")]
        result = run_floor(rows)
        assert result.returncode == 1
        assert "comes from php8.3" in result.stderr

    def test_removed_package_is_ignored(self, run_floor):
        rows = [*_php81(FIXED_PHP), ("rc ", "php8.1-gd", "php8.1", "8.1.2-1ubuntu2.3")]
        assert run_floor(rows).returncode == 0

    def test_other_release_fails(self, run_floor):
        result = run_floor(_php81(FIXED_PHP), codename="noble")
        assert result.returncode == 1
        assert "covers jammy only" in result.stderr


class TestBaseImageVerify:
    """base-image-verify.sh publishes an AMI only after a fresh boot and a reboot pass (#1633, #2556).

    A fake `aws` CLI plays EC2 and SSM and logs each call. The script must launch
    the candidate with IMDSv2, prove SSM registration and DNS on both boots, check
    the PHP floor, and terminate the instance on every exit.
    """

    VERIFY = SCRIPTS_DIR / "bake" / "base-image-verify.sh"

    @pytest.fixture
    def run_verify(self, tmp_path):
        fakebin = tmp_path / "bin"
        fakebin.mkdir()
        (fakebin / "sleep").write_text("#!/bin/bash\nexit 0\n")
        (fakebin / "aws").write_text(
            "#!/bin/bash\n"
            'printf "%s\\n" "$*" >> "$TEST_STATE/aws.log"\n'
            'args=("$@"); value() { for ((i = 0; i < ${#args[@]}; i++)); do\n'
            '  [[ "${args[i]}" == "$1" ]] && { echo "${args[i + 1]}"; return; }; done; }\n'
            'case "$1 $2" in\n'
            '  "ec2 run-instances") echo i-0synthetic ;;\n'
            '  "ssm describe-instance-information") echo Online ;;\n'
            '  "ssm send-command")\n'
            '    if [[ "$(value --comment)" == *PHP* ]]; then\n'
            '      value --parameters > "$TEST_STATE/php-params.json"; echo cmd-php\n'
            "    else echo cmd-dns; fi ;;\n"
            '  "ssm get-command-invocation")\n'
            '    case "$(value --command-id):$(value --query)" in\n'
            "      cmd-dns:StandardOutputContent) echo DNS_OK ;;\n"
            '      cmd-php:Status) echo "$FAKE_PHP_STATUS" ;;\n'
            '      cmd-php:StandardOutputContent) echo "$FAKE_PHP_OUT" ;;\n'
            '      cmd-php:StandardErrorContent) echo "synthetic floor failure" ;;\n'
            "    esac ;;\n"
            "esac\n"
            "exit 0\n"
        )
        for tool in fakebin.iterdir():
            tool.chmod(0o755)

        def run(ami_type, status="Success", out="PHP_FLOOR_OK"):
            env = {
                **os.environ,
                "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                "TEST_STATE": str(tmp_path),
                "FAKE_PHP_STATUS": status,
                "FAKE_PHP_OUT": out,
                "AMI_ID": "ami-0synthetic",
                "AMI_TYPE": ami_type,
                "INSTANCE_TYPE": "t3.medium",
                "SUBNET_ID": "subnet-synthetic",
                "SECURITY_GROUP_ID": "sg-synthetic",
                "INSTANCE_PROFILE": "synthetic-profile",
            }
            result = subprocess.run(  # noqa: S603
                ["/bin/bash", str(self.VERIFY)], capture_output=True, text=True, env=env, check=False, timeout=30
            )
            params = tmp_path / "php-params.json"
            log = tmp_path / "aws.log"
            calls = log.read_text().splitlines() if log.exists() else []
            return result, (json.loads(params.read_text()) if params.exists() else None), calls

        return run

    @staticmethod
    def _index(calls, prefix, start=0):
        return next(i for i, call in enumerate(calls) if i >= start and call.startswith(prefix))

    def test_candidate_proves_ssm_and_dns_on_both_boots_with_imdsv2(self, run_verify):
        result, _, calls = run_verify("kali")
        assert result.returncode == 0, result.stderr
        launch = calls[self._index(calls, "ec2 run-instances")]
        assert "--image-id ami-0synthetic" in launch
        assert "HttpTokens=required" in launch
        reboot = self._index(calls, "ec2 reboot-instances")
        for check in ("ssm describe-instance-information", "ssm send-command"):
            assert self._index(calls, check) < reboot
            assert self._index(calls, check, reboot)
        assert calls[-1] == "ec2 terminate-instances --instance-ids i-0synthetic"

    def test_failed_candidate_is_terminated_and_not_rebooted(self, run_verify):
        result, _, calls = run_verify("ubuntu", status="Failed")
        assert result.returncode == 1
        assert not any(call.startswith("ec2 reboot-instances") for call in calls)
        assert calls[-1] == "ec2 terminate-instances --instance-ids i-0synthetic"

    def test_unsupported_image_type_launches_nothing(self, run_verify):
        result, _, calls = run_verify("dc")
        assert result.returncode == 1
        assert calls == []

    def test_ubuntu_candidate_runs_a_floor_check_that_rejects_vulnerable_php(self, run_verify, run_floor):
        result, params, _ = run_verify("ubuntu")
        assert result.returncode == 0, result.stderr
        assert "PHP security floor OK" in result.stdout
        # Run the script that the generated SSM command delivers to the candidate.
        encoded = re.search(r"echo (\S+) \| base64 -d", params["commands"][0]).group(1)
        delivered = base64.b64decode(encoded).decode()
        assert run_floor(_php81(FIXED_PHP), source=delivered).returncode == 0
        vulnerable = run_floor(_php81("8.1.2-1ubuntu2.27"), source=delivered)
        assert vulnerable.returncode == 1
        assert "below 8.1.2-1ubuntu2.28" in vulnerable.stderr

    def test_failed_or_unmarked_floor_check_blocks_publication(self, run_verify):
        failed, _, _ = run_verify("ubuntu", status="Failed")
        assert failed.returncode == 1
        assert "failed the PHP security floor: synthetic floor failure" in failed.stderr
        unmarked, _, _ = run_verify("ubuntu", out="")
        assert unmarked.returncode == 1
        assert "gave no success marker" in unmarked.stderr

    @pytest.mark.parametrize(
        ("php_exit", "apache_exit", "version", "modules", "accepted"),
        [
            (0, 0, "8.2.35", "php_module (shared)", True),
            (3, 0, "8.2.35", "php_module (shared)", False),
            (0, 3, "8.2.35", "php_module (shared)", False),
            (0, 0, "8.2.12", "php_module (shared)", False),
            (0, 0, "8.2.35", "rewrite_module (shared)", False),
        ],
        ids=["safe", "php-failure", "apache-failure", "old-php", "missing-module"],
    )
    def test_windows_candidate_executes_the_floor_check(
        self, run_verify, pwsh_bin, tmp_path, php_exit, apache_exit, version, modules, accepted
    ):
        result, params, _ = run_verify("windows")
        assert result.returncode == 0, result.stderr
        script = tmp_path / "delivered-floor.ps1"
        script.write_text("\n".join(params["commands"]))
        doubles = f"""
function global:C:\\xampp\\php\\php.exe {{
    $global:LASTEXITCODE = {php_exit}
    '{version}'
}}
function global:C:\\xampp\\apache\\bin\\httpd.exe {{
    $global:LASTEXITCODE = {apache_exit}
    '{modules}'
}}
"""
        run = run_script(pwsh_bin, script, tmp_path / "guest", doubles)
        assert (run.returncode == 0) is accepted, run.output
        assert ("PHP_FLOOR_OK" in run.output) is accepted

    def test_kali_candidate_has_no_php_floor(self, run_verify):
        result, params, _ = run_verify("kali")
        assert result.returncode == 0, result.stderr
        assert params is None
