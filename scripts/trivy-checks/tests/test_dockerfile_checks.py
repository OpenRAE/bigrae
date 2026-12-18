"""Run the repository Dockerfile checks through Trivy on synthetic Dockerfiles.

Trivy must be on PATH. CI installs a pinned Trivy before this test runs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

CHECKS = Path(__file__).resolve().parents[1] / "dockerfile"
HASHED_DEPENDENCIES = "SHIFTER-DS-001"
COMPILED_MESSAGES = "SHIFTER-DS-002"

EXPORT = "uv export --frozen --no-dev --no-default-groups --no-emit-project --output-file requirements.txt"
INSTALL = "uv pip install --system --no-cache --require-hashes --only-binary :all: -r requirements.txt"


COMPILE = "DJANGO_SECRET_KEY=build python manage.py compilemessages"
COLLECT = "DJANGO_SECRET_KEY=build python manage.py collectstatic --noinput"


def _dockerfile(*runs: str) -> str:
    instructions = "".join(f"RUN {run}\n" for run in runs)
    return f"FROM python:3.14-slim\n{instructions}USER 10001\nHEALTHCHECK CMD true\n"


def _findings(dockerfile: str) -> set[str]:
    trivy = shutil.which("trivy")
    if trivy is None:
        raise AssertionError("trivy must be on PATH to run the Dockerfile checks")
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / "Dockerfile").write_text(dockerfile, encoding="utf-8")
        result = subprocess.run(  # noqa: S603 - resolved trivy path and fixed arguments
            [
                trivy,
                "config",
                "--skip-version-check",
                "--quiet",
                "--config-check",
                str(CHECKS),
                "--check-namespaces",
                "user",
                "--format",
                "json",
                directory,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        raise AssertionError(f"trivy failed: {result.stderr}")
    report = json.loads(result.stdout)
    return {
        finding["ID"]
        for target in report.get("Results") or []
        for finding in target.get("Misconfigurations") or []
        if finding.get("Status", "FAIL") == "FAIL"
    }


class HashedPythonDependenciesTests(unittest.TestCase):
    def test_frozen_hashed_export_and_install_pass(self):
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{EXPORT} && \\\n    {INSTALL}")))

    def test_either_dev_exclusion_flag_passes(self):
        for flag in ("--no-dev", "--no-default-groups"):
            export = EXPORT.replace(" --no-dev --no-default-groups", f" {flag}")
            with self.subTest(flag=flag):
                self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{export} && {INSTALL}")))

    def test_unsafe_exports_fail(self):
        cases = {
            "not frozen": EXPORT.replace(" --frozen", ""),
            "dev groups included": EXPORT.replace(" --no-dev --no-default-groups", ""),
            "hashes removed": f"{EXPORT} --no-hashes",
            "named extra": f"{EXPORT} --extra gcp",
            "inline extra": f"{EXPORT} --extra=gcp",
            "all extras": f"{EXPORT} --all-extras",
            "named group": f"{EXPORT} --group lint",
            "all groups": f"{EXPORT} --all-groups",
        }
        for name, export in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{export} && {INSTALL}")))

    def test_unhashed_installs_fail(self):
        cases = {
            "hash requirement removed": INSTALL.replace(" --require-hashes", ""),
            "package from the index": "pip install --require-hashes requests",
            "pip module": "python -m pip install -r requirements.txt",
            "pip3": "pip3 install -r requirements.txt",
        }
        for name, install in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{EXPORT} && {install}")))

    def test_command_text_outside_a_command_does_not_count(self):
        # A flag in a later command or in an echo cannot satisfy the install.
        install = INSTALL.replace(" --require-hashes", "")
        self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{install} && echo --require-hashes")))


class InstallerTests(unittest.TestCase):
    """SHIFTER-DS-001 fails closed: every other Python installer form fails."""

    def test_alternative_installers_fail(self):
        cases = {
            "uv sync": "uv sync --frozen",
            "uv add": "uv add requests",
            "uv tool": "uv tool install ruff",
            "unhashed uv pip sync": "uv pip sync requirements.txt",
            "hash verification off": INSTALL.replace("--require-hashes", "--require-hashes --no-verify-hashes"),
            "pipx": "pipx install ruff",
            "poetry": "poetry install --only main",
            "pipenv": "pipenv install --deploy",
            "pdm": "pdm install --prod",
            "easy_install": "easy_install requests",
            "conda": "conda install requests",
            "setup.py": "python setup.py install",
            "exec form": '["pip", "install", "requests"]',
        }
        for name, run in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_hashed_sync_passes(self):
        run = f"{EXPORT} && uv pip sync --require-hashes requirements.txt"
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_other_option_spellings_pass(self):
        export = EXPORT.replace("--output-file requirements.txt", "-o /tmp/requirements.txt")
        install = INSTALL.replace("-r requirements.txt", "--requirement=/tmp/requirements.txt")
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{export} && {install}")))

    def test_install_without_the_lock_export_fails(self):
        cases = {
            "no export": (INSTALL,),
            "unrelated file": (f"{EXPORT} && {INSTALL.replace('-r requirements.txt', '-r vendored.txt')}",),
            "export after install": (INSTALL, EXPORT),
            "export in an earlier instruction": (EXPORT, INSTALL),
            "sync without export": ("uv pip sync --require-hashes requirements.txt",),
        }
        for name, runs in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(*runs)))

    def test_nested_shells_fail(self):
        cases = {
            "sh -c install": "sh -c 'pip install requests'",
            "bash -ec export": 'bash -ec "uv export --output-file requirements.txt"',
            "env sh -c sync": "env PIP_NO_CACHE_DIR=1 sh -c 'uv sync'",
            "eval": 'eval "pip install requests"',
            "su -c": "su root -c 'pip install requests'",
        }
        for name, run in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_command_prefixes_do_not_hide_an_installer(self):
        self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile("env PIP_NO_CACHE_DIR=1 pip install requests")))
        run = f"{EXPORT} && env UV_NO_CACHE=1 {INSTALL}"
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_pip_removal_and_virtual_environment_pass(self):
        runs = ("uv venv /opt/venv", "python -m pip uninstall --yes --no-input pip")
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(*runs)))


class ExecutedProgramTests(unittest.TestCase):
    """Only the executed program position decides a rule (#2877 review cycle 3)."""

    def test_mentioned_commands_do_not_count(self):
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile("echo uv sync && echo pip install requests")))
        echoed_export = f"echo {EXPORT} && {INSTALL}"
        self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(echoed_export)))

    def test_other_spellings_of_an_installer_fail(self):
        cases = {
            "global option": "pip --disable-pip-version-check install requests",
            "uv global option": f"{EXPORT} && uv --quiet pip install --require-hashes -r requirements.txt",
            "path-qualified pip": "/usr/local/bin/pip install requests",
            "pip module": "python3 -m pip install requests",
            "ensurepip": "python -m ensurepip",
            "path-qualified shell": "/bin/sh -c 'pip install requests'",
            "path-qualified env": "/usr/bin/env sh -c 'uv sync'",
            "timeout prefix": "timeout 60 pip install requests",
            "xargs": "xargs pip install < packages.txt",
            "find exec": "find /wheels -name '*.whl' -exec pip install {} \\;",
            "command substitution": 'VERSION="$(pip install requests)"',
            "backticks": "VERSION=`pip install requests`",
            "nested substitution": 'VERSION="$(echo $(pip install requests))"',
            "python subprocess": "python -c \"import subprocess; subprocess.run(['pip', 'install', 'requests'])\"",
        }
        for name, run in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_repository_command_forms_pass(self):
        runs = (
            "KEY=\"$(python -c 'import secrets; print(secrets.token_urlsafe(32))')\" && echo done",
            'test "$(git rev-parse HEAD)" = "abc"',
            "find /usr/local/lib \\( -name pip -o -name 'pip-*.dist-info' \\) -exec rm -rf {} +",
            "test -z \"$(find /usr/local/lib -path '*/site-packages/pip' -print -quit)\"",
        )
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(*runs)))


class CanonicalFormTests(unittest.TestCase):
    """A prerequisite counts only in the same && chain as its consumer (#2877 review cycle 4)."""

    def test_repository_install_forms_pass(self):
        runs = (
            "uv export --no-emit-project --frozen --no-default-groups --no-dev --output-file requirements.txt && "
            "uv pip install --system --no-cache --no-config --require-hashes --only-binary :all: "
            "--no-binary py-ubjson -r requirements.txt",
            "uv export --package bootstrap --frozen --no-dev --no-emit-workspace --no-header "
            "--output-file /tmp/requirements.txt && uv venv /opt/venv --python /usr/local/bin/python3 && "
            "uv pip install --python /opt/venv/bin/python --no-cache --no-config --require-hashes "
            "--only-binary :all: -r /tmp/requirements.txt && echo /opt/lib > /opt/venv/lib/bigrae-lib.pth",
        )
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(*runs)))

    def test_skipped_or_failed_prerequisites_fail(self):
        installs = {
            "export fallback": f"{EXPORT} || true && {INSTALL}",
            "export skipped": f"test -f requirements.txt || {EXPORT} && {INSTALL}",
            "sequence": f"{EXPORT}; {INSTALL}",
            "background": f"{EXPORT} & {INSTALL}",
            "pipeline": f"{EXPORT} | cat && {INSTALL}",
        }
        for name, run in installs.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))
        collects = {
            "compile fallback": (f"{COMPILE} || true && {COLLECT}",),
            "compile skipped": (f"true || {COMPILE} && {COLLECT}",),
            "skipped compile in an earlier instruction": (f"true || {COMPILE}", COLLECT),
            "sequence": (f"{COMPILE}; {COLLECT}",),
            "pipeline": (f"{COMPILE} | cat && {COLLECT}",),
        }
        for name, runs in collects.items():
            with self.subTest(name):
                self.assertIn(COMPILED_MESSAGES, _findings(_dockerfile(*runs)))

    def test_changed_exports_fail(self):
        cases = {
            "copied over": f"{EXPORT} && cp /evil.txt requirements.txt && {INSTALL}",
            "appended": f"{EXPORT} && echo evil >> requirements.txt && {INSTALL}",
            "redirected venv": f"{EXPORT} && uv venv /opt/venv > requirements.txt && {INSTALL}",
        }
        for name, run in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))

    def test_extra_install_operands_fail(self):
        for name, install in {
            "package": f"{INSTALL} requests",
            "editable": f"{INSTALL} -e .",
            "editable option": f"{INSTALL} --editable=.",
            "second sync file": "uv pip sync --require-hashes requirements.txt extra.txt",
        }.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(f"{EXPORT} && {install}")))

    def test_build_scripts_and_helper_functions_pass(self):
        runs = (
            '${BUILD_DIR}/bin/autobuild.sh "LIBSSH2" "${BUILD_DIR}"',
            'fetch() { curl -fsSL -o "$(basename "$1")" "$1"; } && fetch org/x.jar',
            "(cd /src && make install)",
        )
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(*runs)))

    def test_indirect_installers_fail(self):
        cases = {
            "function": "f() { pip install requests; }; f",
            "subshell": "(pip install requests)",
            "if": "if true; then pip install requests; fi",
            "nice value": "nice -n 5 pip install requests",
            "timeout signal": "timeout -s KILL 60 pip install requests",
            "env unset": "env -u HOME pip install requests",
            "env split string": "env -S 'pip install requests'",
            "sudo user": "sudo -u root pip install requests",
            "xargs count": "xargs -n 1 pip install < packages.txt",
        }
        for name, run in cases.items():
            with self.subTest(name):
                self.assertIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))


class ShellQuotingTests(unittest.TestCase):
    """Shell quotes do not change what a rule sees (#2877 review core-F1)."""

    def test_quoted_safe_commands_pass(self):
        export = "uv export '--frozen' \"--no-dev\" --output-file requirements.txt"
        install = "pip install \"--require-hashes\" -r 'requirements.txt'"
        compile_then_collect = "python manage.py \"compilemessages\" && python manage.py 'collectstatic' --noinput"
        findings = _findings(_dockerfile(f"{export} && {install}", compile_then_collect))
        self.assertNotIn(HASHED_DEPENDENCIES, findings)
        self.assertNotIn(COMPILED_MESSAGES, findings)

    def test_quoted_unsafe_commands_fail(self):
        findings = _findings(_dockerfile(f'{EXPORT} "--no-hashes" && {INSTALL}', "python manage.py 'collectstatic'"))
        self.assertIn(HASHED_DEPENDENCIES, findings)
        self.assertIn(COMPILED_MESSAGES, findings)

    def test_operator_inside_quotes_does_not_start_a_command(self):
        run = "echo 'step && pip install requests' && echo \"done; uv sync\""
        self.assertNotIn(HASHED_DEPENDENCIES, _findings(_dockerfile(run)))


class CompiledMessagesTests(unittest.TestCase):
    """ADR-016-R3: the image compiles message catalogs before it collects static files."""

    def test_compile_before_collect_passes(self):
        for name, runs in {
            "one instruction": (f"{COMPILE} && \\\n    {COLLECT}",),
        }.items():
            with self.subTest(name):
                self.assertNotIn(COMPILED_MESSAGES, _findings(_dockerfile(*runs)))

    def test_image_without_static_collection_passes(self):
        self.assertNotIn(COMPILED_MESSAGES, _findings(_dockerfile("python -m compileall /app")))

    def test_collect_without_earlier_compile_fails(self):
        for name, runs in {
            "no compile": (COLLECT,),
            "compile after collect": (f"{COLLECT} && {COMPILE}",),
            "compile in a later instruction": (COLLECT, COMPILE),
            "compile only echoed": (f"echo manage.py compilemessages && {COLLECT}",),
            "compile in an earlier instruction": (COMPILE, COLLECT),
        }.items():
            with self.subTest(name):
                self.assertIn(COMPILED_MESSAGES, _findings(_dockerfile(*runs)))


if __name__ == "__main__":
    unittest.main()
