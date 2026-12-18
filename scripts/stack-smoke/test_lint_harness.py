"""Negative and positive cases for the stack-smoke harness lint rules."""

import importlib.util
import sys
import unittest
from pathlib import Path

DIRECTORY = Path(__file__).parent
spec = importlib.util.spec_from_file_location("lint_harness", DIRECTORY / "lint_harness.py")
lint = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lint  # dataclasses resolve their module by name
spec.loader.exec_module(lint)

PRELUDE = """smoke_run() { docker run --label "$RUN_LABEL" "$@"; }
declare -a common_env=(
  -e ENVIRONMENT=production
  -e "DB_HOST=${PG}"
)
"""
WEB = 'smoke_run -d --name "$WEB" --network "$SMOKE_NETWORK" "${common_env[@]}" -e SKIP_MIGRATIONS=1 "$SMOKE_IMAGE"\n'
CHOWN = (
    'smoke_run --rm --user 0 --entrypoint chown -v "$FIXTURE_DIR/credential:/run/credential" \\\n'
    '  "$SMOKE_IMAGE" "$(smoke_run --rm --entrypoint id "$SMOKE_IMAGE" -u)" /run/credential\n'
)
SESSION_READ = (
    'docker exec -i "$WEB" python manage.py shell -c \'\n'
    "import sys\n"
    "from management.models import PrincipalSession\n"
    "session = PrincipalSession.objects.get(session_key=sys.stdin.read().strip())\n"
    'assert session.get_decoded().get("_auth_user_id") == "1"\n'
    '\' < "$session_file"\n'
)
PROBE = 'python3 page_smoke.py --base "http://127.0.0.1:18000" --session-file "$session_file" --paths /\n'
SAFE = PRELUDE + WEB + CHOWN + SESSION_READ + PROBE


def rules(script: str) -> set[str]:
    return {finding.rule for finding in lint.check_script(script, "synthetic.sh")}


class HarnessTests(unittest.TestCase):
    def test_current_harness_scripts_pass(self):
        for script in sorted(DIRECTORY.glob("*.sh")):
            with self.subTest(script=script.name):
                self.assertEqual(lint.check_script(script.read_text(encoding="utf-8"), script.name), [])

    def test_safe_synthetic_harness_passes(self):
        self.assertEqual(rules(SAFE), set())

    def test_comments_and_line_breaks_do_not_change_the_result(self):
        reformatted = SAFE.replace(' --network "$SMOKE_NETWORK"', ' \\\n  --network "$SMOKE_NETWORK"')
        self.assertEqual(rules("# smoke_run --user 0 -e TESTING=1 SessionStore()\n" + reformatted), set())

    def test_invalid_bash_fails(self):
        self.assertEqual(rules("smoke_run -d (\n"), {"parse-error"})


HARNESS = (DIRECTORY / "stack_smoke.sh").read_text(encoding="utf-8")


def harness_rules(script: str) -> set[str]:
    return {finding.rule for finding in lint.check_script(script, "stack_smoke.sh")}


def mutate(old: str, new: str, *more: str) -> str:
    """Replace each (old, new) pair in the harness. Each old text must be present."""
    script = HARNESS
    pairs = [(old, new), *zip(more[::2], more[1::2], strict=True)]
    for before, after in pairs:
        if before not in script:
            raise AssertionError(f"the harness no longer contains {before!r}")
        script = script.replace(before, after)
    return script


def missing(script: str) -> set[str]:
    """Return the required-operation messages for a harness variant."""
    findings = lint.check_script(script, "stack_smoke.sh")
    return {finding.message for finding in findings if finding.rule == "required-operations"}


class RequiredOperationTests(unittest.TestCase):
    """The harness keeps each security operation as a command that runs and can fail."""

    def test_removed_operations_fail(self):
        cases = {
            "errexit": ("set -euo pipefail", "set -uo pipefail"),
            "pipefail": ("set -euo pipefail", "set -eu"),
            "skipped migrations": ('assert_skipped_migrations "$WEB"\n', "\n"),
            "writable home": ('assert_home_writable "$WEB"\n', "\n"),
            "runtime dependencies": ("/smoke/runtime_dependencies.py", "/smoke/other.py"),
            "oidc login": ("/smoke/oidc_login.py", "/smoke/other.py"),
            "shipped packs": ('assert_shipped_packs_match_manifest "$WEB"\n', "\n"),
            "first-login absence": ("assert_oidc_user_absent\n", "\n"),
            "first-login provisioning": ("assert_oidc_user_provisioned\n", "\n"),
            "websocket probe": ('ws_handshake.py" \\\n  --url', 'other.py" \\\n  --url'),
            "page probe without the session file": ('--session-file "$session_file" \\\n  --paths', "--paths"),
            "page probe": ('page_smoke.py" \\\n', 'other.py" \\\n'),
            "worker heartbeats": ("check_worker_heartbeats\n", "\n"),
            "compiled catalogs": ('assert_compiled_catalogs "$WEB"\n', "\n"),
            "runtime dependencies with another export": (
                "--requirements /smoke-export/requirements.txt",
                "--requirements /smoke/requirements.txt",
            ),
        }
        for name, (old, new) in cases.items():
            with self.subTest(name):
                self.assertIn("required-operations", harness_rules(mutate(old, new)))

    def test_neutralized_operations_fail(self):
        page = 'python3 "${SCRIPT_DIR}/page_smoke.py"'
        cases = {
            "commented out": ('assert_home_writable "$WEB"\n', '# assert_home_writable "$WEB"\n'),
            "fallback": ('--paths "$SMOKE_PAGES"\n', '--paths "$SMOKE_PAGES" || true\n'),
            "skipped branch": (page, f"if false; then {page}; fi; true"),
            "skipped right operand": ('assert_home_writable "$WEB"\n', 'false && assert_home_writable "$WEB"\n'),
            "ignored left operand": ('assert_home_writable "$WEB"\n', 'assert_home_writable "$WEB" && true\n'),
            "negated": ('assert_home_writable "$WEB"\n', '! assert_home_writable "$WEB"\n'),
            "inside a function": ('assert_home_writable "$WEB"\n', 'unused() { assert_home_writable "$WEB"; }\n'),
            "zero-iteration loop": (
                'assert_home_writable "$WEB"\n',
                'while false; do assert_home_writable "$WEB"; done\n',
            ),
        }
        for name, (old, new) in cases.items():
            with self.subTest(name):
                self.assertIn("required-operations", harness_rules(mutate(old, new)))

    def test_mentioned_operations_fail(self):
        """A command that names an operation without running it does not count (#2877 review cycle 3)."""
        container_python = '--entrypoint python "$SMOKE_IMAGE" /smoke/'
        cases = {
            "the image runtime dependency probe with the production export": (
                container_python + "runtime_dependencies.py",
                '--entrypoint echo "$SMOKE_IMAGE" /smoke/runtime_dependencies.py',
            ),
            "the real OIDC login": (
                container_python + "oidc_login.py",
                '--entrypoint echo "$SMOKE_IMAGE" /smoke/oidc_login.py',
                '--entrypoint python \\\n    "$SMOKE_IMAGE" /smoke/oidc_login.py',
                '--entrypoint echo \\\n    "$SMOKE_IMAGE" /smoke/oidc_login.py',
            ),
            "the websocket probe with the login session file": (
                'python "${SCRIPT_DIR}/ws_handshake.py"',
                'echo "${SCRIPT_DIR}/ws_handshake.py"',
            ),
            "the page probe with the login session file": (
                'python3 "${SCRIPT_DIR}/page_smoke.py"',
                'echo "${SCRIPT_DIR}/page_smoke.py"',
            ),
            "the worker heartbeat checks": ("check_worker_heartbeats\n", "echo check_worker_heartbeats\n"),
        }
        for description, change in cases.items():
            with self.subTest(description):
                self.assertIn(f"the harness does not run {description}", missing(mutate(*change)))

    def test_probe_with_another_session_file_fails(self):
        changed = mutate('--session-file "$session_file" \\\n  --paths', "--session-file example \\\n  --paths")
        self.assertIn("the harness does not run the page probe with the login session file", missing(changed))

    def test_early_exit_fails(self):
        """A command that can end the harness with success skips the later checks (#2877 review cycle 5)."""
        probes = 'log "Proving authenticated websocket'
        cases = {
            "exit 0": "exit must stop the harness with a literal non-zero status",
            "exit": "exit must stop the harness with a literal non-zero status",
            'exit "$status"': "exit must stop the harness with a literal non-zero status",
            "true && exit 0": "exit must stop the harness with a literal non-zero status",
            "stop() { exit 0; }": "exit must stop the harness with a literal non-zero status",
            "exec true": "exec must not replace the harness process",
            "trap 'exit 0' EXIT": "a trap must name a harness function",
        }
        for command, message in cases.items():
            with self.subTest(command):
                self.assertIn(message, missing(mutate(probes, f"{command}\n{probes}")))

    def test_strict_mode_must_precede_and_stay_on(self):
        moved = mutate("set -euo pipefail\n", "\n") + "set -euo pipefail\n"
        self.assertIn("set -e and -o pipefail must run before every required operation", missing(moved))
        probes = 'log "Proving authenticated websocket'
        for disable in ("set +e", "set +o errexit", "set +o pipefail", "set +euo pipefail", "set -e +o pipefail"):
            with self.subTest(disable):
                changed = mutate(probes, f"{disable}\n{probes}")
                self.assertIn(f"{disable} disables errexit or pipefail", missing(changed))

    def test_other_scripts_have_no_required_operations(self):
        self.assertEqual(rules(SAFE), set())


class ImageUserTests(unittest.TestCase):
    def test_application_container_user_overrides_fail(self):
        for override in ("--user 0", "--user=root", "-u 0", "-uroot"):
            with self.subTest(override=override):
                self.assertEqual(
                    rules(SAFE.replace("smoke_run -d --name", f"smoke_run {override} -d --name")), {"image-user"}
                )

    def test_exec_user_override_fails(self):
        self.assertEqual(rules(SAFE.replace("docker exec -i", "docker exec -u 0 -i")), {"image-user"})

    def test_user_option_in_an_options_array_fails(self):
        self.assertEqual(
            rules(SAFE.replace("-e ENVIRONMENT=production", "--user 0 -e ENVIRONMENT=production")), {"image-user"}
        )

    def test_broadened_ownership_setup_fails(self):
        for addition in ('--network "$SMOKE_NETWORK"', "-e TOKEN=1", '"${common_env[@]}"', "-v /:/host"):
            with self.subTest(addition=addition):
                changed = SAFE.replace("--user 0 --entrypoint chown", f"--user 0 {addition} --entrypoint chown")
                self.assertIn("image-user", rules(changed))

    def test_root_with_another_entrypoint_fails(self):
        self.assertEqual(rules(SAFE.replace("--entrypoint chown", "--entrypoint sh")), {"image-user"})

    def test_arguments_after_the_image_are_not_docker_options(self):
        # `id -u` runs inside the container; it does not set the container user.
        self.assertEqual(rules(PRELUDE + 'smoke_run --rm --entrypoint id "$SMOKE_IMAGE" -u\n'), set())


class ProductionPostureTests(unittest.TestCase):
    def test_test_and_debug_environment_fails(self):
        for setting in ("-e TESTING=1", "-e DJANGO_DEBUG=true", "--env TEST_DB_BACKEND=sqlite", "-e TESTING"):
            with self.subTest(setting=setting):
                changed = SAFE.replace("-e SKIP_MIGRATIONS=1", f"-e SKIP_MIGRATIONS=1 {setting}")
                self.assertEqual(rules(changed), {"production-posture"})

    def test_non_production_environment_fails(self):
        for value in ("development", '"${SMOKE_ENVIRONMENT}"'):
            with self.subTest(value=value):
                changed = SAFE.replace("-e ENVIRONMENT=production", f"-e ENVIRONMENT={value}")
                self.assertEqual(rules(changed), {"production-posture"})

    def test_environment_file_fails(self):
        changed = SAFE.replace("-e SKIP_MIGRATIONS=1", '--env-file "$FIXTURE_DIR/env"')
        self.assertEqual(rules(changed), {"production-posture"})

    def test_quoted_production_value_passes(self):
        self.assertEqual(rules(SAFE.replace("-e ENVIRONMENT=production", '-e "ENVIRONMENT=production"')), set())


class SessionMintingTests(unittest.TestCase):
    def test_session_shortcuts_fail(self):
        for shortcut in (
            'session["_auth_user_id"] = "1"',
            'session.update({"_auth_user_id": "1"})',
            'PrincipalSession.objects.create(session_data={"_auth_user_id": "1"})',
            "SessionStore()",
            "from django.contrib.sessions.backends.db import SessionStore",
            "client.force_login(user)",
        ):
            with self.subTest(shortcut=shortcut):
                changed = SAFE + f"docker exec \"$WEB\" python manage.py shell -c '{shortcut}'\n"
                self.assertEqual(rules(changed), {"session-minting"})

    def test_direct_python_command_is_checked(self):
        self.assertEqual(rules(SAFE + "python3 -c 'from shortcuts import SessionStore'\n"), {"session-minting"})

    def test_development_login_route_fails(self):
        changed = SAFE + 'curl -fsS "http://127.0.0.1:18000/dev-login/"\n'
        self.assertEqual(rules(changed), {"session-minting"})

    def test_unparseable_embedded_python_fails(self):
        changed = SAFE + "docker exec \"$WEB\" python manage.py shell -c 'if True print(1)'\n"
        self.assertEqual(rules(changed), {"session-minting"})

    def test_python_in_wrappers_and_nested_shells_is_checked(self):
        for command in (
            "wait_for 5 \"login\" python3 -c 'SessionStore()'",
            'docker exec "$WEB" sh -c \'python -c "SessionStore()"\'',
            "smoke_run --rm --entrypoint python \"$SMOKE_IMAGE\" -c 'SessionStore()'",
            "uv run --no-project --with x python -I -c 'SessionStore()'",
        ):
            with self.subTest(command=command):
                self.assertEqual(rules(SAFE + command + "\n"), {"session-minting"})

    def test_a_python_argument_is_not_a_python_program(self):
        self.assertEqual(rules(SAFE + "printf '%s' python -c 'if True print(1)'\n"), set())

    def test_embedded_shell_code_is_not_parsed_as_python(self):
        self.assertEqual(rules(SAFE + 'docker exec "$WEB" sh -c \'test -w "$HOME"\'\n'), set())


class SessionArgvTests(unittest.TestCase):
    def test_session_value_on_a_process_argv_fails(self):
        for command in (
            'python3 page_smoke.py --session "$session_key"',
            'uv run python ws_handshake.py --cookie "sessionid=${session_key}"',
            'smoke_run --rm -e "SESSION=$operator_session" "$SMOKE_IMAGE"',
        ):
            with self.subTest(command=command):
                self.assertEqual(rules(SAFE + command + "\n"), {"session-argv"})

    def test_renamed_and_copied_session_values_fail(self):
        """Session values are tracked by data flow, not by name (#2877 review cycle 5)."""
        login = 'auth="$(smoke_run --rm --entrypoint python "$SMOKE_IMAGE" /smoke/oidc_login.py)"\n'
        cases = {
            "renamed": 'curl -H "Cookie: sessionid=$auth" http://127.0.0.1/\n',
            "alias": 'token="$auth"\ncurl --cookie "$token" http://127.0.0.1/\n',
            "file read back": 'printf \'%s\' "$auth" > "$f"\nv="$(cat "$f")"\ncurl "$v"\n',
            "file redirect read back": 'printf \'%s\' "$auth" > "$f"\nv="$(<"$f")"\ncurl "$v"\n',
            "read builtin": 'printf \'%s\' "$auth" > "$f"\nread -r v < "$f"\ncurl "$v"\n',
            "process environment": 'COOKIE="$auth" curl http://127.0.0.1/\n',
            "exported": "export auth\n",
        }
        for name, use in cases.items():
            with self.subTest(name):
                self.assertEqual(rules(SAFE + login + use), {"session-argv"})

    def test_session_file_paths_and_standard_input_pass(self):
        script = SAFE + (
            'auth="$(smoke_run --rm --entrypoint python "$SMOKE_IMAGE" /smoke/oidc_login.py)"\n'
            'printf \'%s\' "$auth" > "$f"\n'
            'python3 page_smoke.py --session-file "$f"\n'
            'docker exec -i "$WEB" python manage.py shell -c \'print(1)\' < "$f"\n'
        )
        self.assertEqual(rules(script), set())

    def test_builtins_and_file_paths_pass(self):
        script = SAFE + (
            'printf \'%s\' "$session_key" > "$session_file"\n'
            '[[ -n "$session_key" ]] || fail "no session"\n'
            'rm -f "${SESSION_FILES[@]}"\n'
            "unset session_key\n"
        )
        self.assertEqual(rules(script), set())


if __name__ == "__main__":
    unittest.main()
