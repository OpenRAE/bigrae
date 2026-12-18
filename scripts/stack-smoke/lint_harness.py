"""Fidelity and secret-handling rules for the stack-smoke harness (#2877).

The rules read each script as a bash syntax tree (tree-sitter-bash) and read
embedded Python as a Python syntax tree. A comment, a line break, or a quoted
word in another command cannot satisfy or break a rule.

- image-user: application containers run as the image user. Only an isolated
  ownership setup (`--user`, `--entrypoint chown`, one volume) may set a user.
- production-posture: containers get no test or debug settings, no env file,
  and ENVIRONMENT=production only.
- session-minting: embedded Python cannot create session authority. It may only
  read `_auth_user_id` through `get_decoded().get(...)`. No `/dev-login` route.
- session-argv: no process argument or environment carries a session value.
  Pass its file path. A session value is the output of the real OIDC login, a
  variable whose name says session, a copy of either, or a value read back from
  a file that one was written to.
- required-operations: stack_smoke.sh keeps each security operation (strict
  mode, image checks, real OIDC login, first-login proof, session-file probes,
  worker heartbeats) as a command that runs and can fail the run. A command
  counts only by its executed program and arguments, through the harness
  wrappers (wait_for, smoke_run, docker run/exec, uv run). A command in a
  function body, a loop body, an `if`, a negation, a `&&` list, a `||` list
  other than `|| fail`, or an ignored command substitution does not count.
  `set -e -o pipefail` runs before every operation, and no `set` disables it.
  An `exit` has a literal non-zero status, `exec` does not replace the
  harness, and a trap names a harness function.
  test_harness_helpers.py runs each required helper and the worker loop
  against docker doubles.

Run: python lint_harness.py [script ...]  (default: every *.sh in this directory)
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_bash
from tree_sitter import Language, Node, Parser

DIRECTORY = Path(__file__).resolve().parent
PARSER = Parser(Language(tree_sitter_bash.language()))

# docker run / docker exec options that take a separate value.
VALUE_OPTIONS = frozenset(
    {
        "--name",
        "--network",
        "-e",
        "--env",
        "--env-file",
        "-v",
        "--volume",
        "--mount",
        "-p",
        "--publish",
        "--entrypoint",
        "--label",
        "-l",
        "--user",
        "-u",
        "-w",
        "--workdir",
        "--cap-add",
        "--hostname",
        "--platform",
    }
)
USER_OPTIONS = frozenset({"--user", "-u"})
ENV_OPTIONS = frozenset({"-e", "--env"})
VOLUME_OPTIONS = frozenset({"-v", "--volume"})
# The only options the isolated ownership setup may use.
OWNERSHIP_SETUP_OPTIONS = USER_OPTIONS | VOLUME_OPTIONS | {"--rm", "--entrypoint"}
FORWARDED = "<forwarded>"
FORBIDDEN_SETTINGS = frozenset({"TESTING", "DJANGO_DEBUG", "TEST_DB_BACKEND"})
SESSION_FACTORIES = frozenset({"SessionStore", "force_login"})
AUTH_USER_KEY = "_auth_user_id"
DEVELOPMENT_LOGIN = "/dev-login"
# Builtins run in the shell process; their arguments are not a process argv.
BUILTINS = frozenset({"printf", "echo", "test", "[", "local", "unset", "declare", "export", "read"})
PYTHON = re.compile(r"python[0-9.]*")
SHELLS = frozenset({"sh", "bash", "dash"})
# Programs that run the command in their arguments after options and assignments.
PREFIXES = frozenset({"env", "exec", "command"})
# `uv run` options that take a separate value.
UV_RUN_VALUE_OPTIONS = frozenset(
    {"--with", "--python", "-p", "--project", "--directory", "--env-file", "--with-requirements", "--group", "--extra"}
)
STRICT_OPTIONS = frozenset({"errexit", "pipefail"})

# One executed word: its value without quotes, and its node.
Word = tuple[str, Node]


@dataclass(frozen=True)
class Finding:
    """One script location that violates a harness rule."""

    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


@dataclass(frozen=True)
class Option:
    """One docker option, with its value as written and as a literal (None when computed)."""

    name: str
    text: str | None
    literal: str | None


def _walk(node: Node) -> Iterator[Node]:
    """Visit a syntax node and each descendant in source order."""
    yield node
    for child in node.children:
        yield from _walk(child)


def _text(node: Node) -> str:
    return node.text.decode()


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _unquoted(node: Node) -> str:
    """Return the source of a word without its outer quotes."""
    text = _text(node)
    return text[1:-1] if node.type in {"string", "raw_string"} else text


def _literal(node: Node) -> str | None:
    """Return the value of a word or quoted string without expansions; otherwise None."""
    if node.type in {"word", "number", "raw_string"}:
        return _unquoted(node)
    if node.type == "string" and all(child.type in {'"', "string_content"} for child in node.children):
        return _unquoted(node)
    return None


def _is_forwarded(node: Node) -> bool:
    """True for "$@" or an array expansion such as "${common_env[@]}"."""
    text = _unquoted(node)
    return text in {"$@", "$*"} or (text.startswith("${") and text.endswith("[@]}"))


def _parse_options(words: list[Node], *, stop_at_operand: bool) -> tuple[list[Option], int]:
    """Read docker options in order. Stop at the image or container unless parsing an options array.

    Return the options and the index of the operand (the length when there is none).
    """
    options: list[Option] = []
    index = 0
    while index < len(words):
        word = words[index]
        text = _unquoted(word)
        if _is_forwarded(word):
            options.append(Option(FORWARDED, text, None))
        elif not text.startswith("-"):
            if stop_at_operand:
                return options, index
        elif text.startswith("--") and "=" in text:
            name, value = text.split("=", 1)
            options.append(Option(name, value, value if _literal(word) is not None else None))
        elif text in VALUE_OPTIONS:
            value = words[index + 1] if index + 1 < len(words) else None
            options.append(Option(text, _unquoted(value) if value else None, _literal(value) if value else None))
            index += 1
        elif not text.startswith("--") and text[:2] in VALUE_OPTIONS and len(text) > 2:
            options.append(Option(text[:2], text[2:], text[2:] if _literal(word) is not None else None))
        else:
            options.append(Option(text, None, None))
        index += 1
    return options, index


def _docker_options(command: Node) -> list[Option] | None:
    """Return the options of a docker run/exec invocation (smoke_run wraps docker run)."""
    name = command.child_by_field_name("name")
    arguments = command.children_by_field_name("argument")
    program = _text(name) if name else ""
    if program == "smoke_run":
        return _parse_options(arguments, stop_at_operand=True)[0]
    if program == "docker" and arguments and _text(arguments[0]) in {"run", "exec"}:
        return _parse_options(arguments[1:], stop_at_operand=True)[0]
    return None


def _option_sets(root: Node) -> Iterator[tuple[Node, list[Option], bool]]:
    """Yield each docker option list: (node, options, is_invocation). Arrays may hold options."""
    for node in _walk(root):
        if node.type == "command":
            options = _docker_options(node)
            if options is not None:
                yield node, options, True
        elif node.type == "array":
            yield node, _parse_options(node.named_children, stop_at_operand=False)[0], False


def _is_ownership_setup(options: list[Option]) -> bool:
    entrypoint = [option.literal for option in options if option.name == "--entrypoint"]
    volumes = [option for option in options if option.name in VOLUME_OPTIONS]
    return (
        entrypoint == ["chown"]
        and len(volumes) == 1
        and all(option.name in OWNERSHIP_SETUP_OPTIONS for option in options)
    )


def _image_user(path: str, root: Node) -> list[Finding]:
    """Keep the image user for every container except the isolated ownership setup."""
    findings = []
    for node, options, is_invocation in _option_sets(root):
        if not any(option.name in USER_OPTIONS for option in options):
            continue
        if is_invocation and _is_ownership_setup(options):
            continue
        message = "application containers must run as the image user"
        findings.append(Finding(path, _line(node), "image-user", message))
    return findings


def _setting_violation(option: Option) -> str | None:
    """Return why one container environment option breaks the production posture."""
    if option.name == "--env-file":
        return "an env file can set test or debug settings"
    if option.name not in ENV_OPTIONS or option.text is None:
        return None
    name, _, _ = option.text.partition("=")
    if name in FORBIDDEN_SETTINGS:
        return f"{name} is a test or debug setting"
    if name == "ENVIRONMENT" and (option.literal or "").partition("=")[2] != "production":
        return "ENVIRONMENT must be the literal production"
    return None


def _production_posture(path: str, root: Node) -> list[Finding]:
    """Run containers with the production posture, as a real deployment does."""
    return [
        Finding(path, _line(node), "production-posture", reason)
        for node, options, _ in _option_sets(root)
        for option in options
        if (reason := _setting_violation(option)) is not None
    ]


def _command_words(command: Node) -> list[Node]:
    name = command.child_by_field_name("name")
    return [word for word in [name, *command.children_by_field_name("argument")] if word is not None]


def _program(text: str) -> str:
    """Return a program by basename, with each Python interpreter as `python`."""
    name = text.rsplit("/", 1)[-1]
    return "python" if PYTHON.fullmatch(name) else name


def _unwrap_docker(words: list[Word], *, run: bool) -> list[Word]:
    """Return the command a docker run or exec runs, with a run's entrypoint first."""
    options, operand = _parse_options([node for _, node in words], stop_at_operand=True)
    command = words[operand + 1 :]
    entrypoints = [option for option in options if option.name == "--entrypoint"]
    if run and entrypoints and entrypoints[-1].text is not None:
        return [(entrypoints[-1].text, words[0][1]), *command]
    return command


def _skip_uv_run_options(words: list[Word]) -> list[Word]:
    index = 2
    while index < len(words) and words[index][0].startswith("-"):
        index += 2 if words[index][0] in UV_RUN_VALUE_OPTIONS else 1
    return words[index:]


def _unwrap(words: list[Word]) -> list[Word] | None:
    """Return the command that one harness wrapper runs, or None when words is not a wrapper."""
    program = words[0][0]
    second = words[1][0] if len(words) > 1 else ""
    if program == "wait_for":
        return words[3:]
    if program == "smoke_run":
        return _unwrap_docker(words[1:], run=True)
    if program == "docker" and second in {"run", "exec"}:
        return _unwrap_docker(words[2:], run=second == "run")
    if program == "uv" and second == "run":
        return _skip_uv_run_options(words)
    if _program(program) in PREFIXES:
        rest = words[1:]
        while rest and (rest[0][0].startswith("-") or re.match(r"[A-Za-z_][A-Za-z0-9_]*=", rest[0][0])):
            rest = rest[1:]
        return rest
    return None


def _executed(nodes: list[Node]) -> list[Word]:
    """Return the program a command runs and its arguments, through the harness wrappers.

    The program is a basename, and each Python interpreter is `python`. An
    argument that names a program is only an argument.
    """
    words = [(_unquoted(node), node) for node in nodes]
    while words and (inner := _unwrap(words)) is not None:
        words = inner
    if not words:
        return []
    return [(_program(words[0][0]), words[0][1]), *words[1:]]


def _python_source(executed: list[Word]) -> Word | None:
    """Return the source of `python -c` or `python manage.py shell -c`."""
    if not executed or executed[0][0] != "python":
        return None
    args = executed[1:]
    texts = [text for text, _ in args]
    if texts[:2] in (["manage.py", "shell"], ["./manage.py", "shell"]):
        for index, text in enumerate(texts[2:], start=2):
            if text in {"-c", "--command"} and index + 1 < len(args):
                return args[index + 1]
            if text.startswith("--command="):
                return text.partition("=")[2], args[index][1]
        return None
    index = 0
    while index < len(texts) and texts[index].startswith("-") and texts[index] not in {"-", "-m"}:
        if re.fullmatch(r"-[A-Za-z]*c", texts[index]):
            return args[index + 1] if index + 1 < len(args) else None
        index += 2 if texts[index] in {"-W", "-X"} else 1
    return None


def _shell_source(executed: list[Word]) -> Word | None:
    """Return the script of `sh -c`, `bash -c`, or `dash -c`."""
    if not executed or executed[0][0] not in SHELLS:
        return None
    for index, (text, _) in enumerate(executed[1:-1], start=1):
        if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", text):
            return executed[index + 1]
    return None


def _embedded_python(root: Node, at: Node | None = None) -> Iterator[tuple[Node, str]]:
    """Yield each Python source a command runs, with the node to report it at.

    A nested `sh -c` script is parsed as bash, so Python inside it is checked.
    """
    for node in _walk(root):
        if node.type != "command":
            continue
        executed = _executed(_command_words(node))
        source = _python_source(executed)
        if source is not None:
            yield at or source[1], source[0]
        script = _shell_source(executed)
        if script is not None:
            yield from _embedded_python(PARSER.parse(script[0].encode()).root_node, at or script[1])


def _is_decoded_session_read(key: ast.Constant, parent: ast.AST | None) -> bool:
    """The auth key may only be the argument of <session>.get_decoded().get(key)."""
    if not (isinstance(parent, ast.Call) and parent.args and parent.args[0] is key):
        return False
    method = parent.func
    if not (isinstance(method, ast.Attribute) and method.attr == "get"):
        return False
    decoded = method.value
    return (
        isinstance(decoded, ast.Call) and isinstance(decoded.func, ast.Attribute) and decoded.func.attr == "get_decoded"
    )


def _python_minting(source: str) -> str | None:
    """Return why embedded Python could create session authority, or None."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "embedded Python does not parse, so it cannot be checked"
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        names = {getattr(node, "id", None), getattr(node, "attr", None)}
        if isinstance(node, ast.alias):
            names.add(node.name)
        if names & SESSION_FACTORIES:
            return f"{sorted(names & SESSION_FACTORIES)[0]} creates a session without the login flow"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if DEVELOPMENT_LOGIN in node.value:
                return "the development login route bypasses the OIDC flow"
            if node.value == AUTH_USER_KEY and not _is_decoded_session_read(node, parents.get(node)):
                return f"{AUTH_USER_KEY} may only be read from get_decoded()"
    return None


def _session_minting(path: str, root: Node) -> list[Finding]:
    """Obtain sessions only through the real OIDC login flow."""
    findings = []
    for node, source in _embedded_python(root):
        reason = _python_minting(source)
        if reason is not None:
            findings.append(Finding(path, _line(node), "session-minting", reason))
    for node in _walk(root):
        if node.type in {"word", "string_content"} and DEVELOPMENT_LOGIN in _text(node):
            message = "the development login route bypasses the OIDC flow"
            findings.append(Finding(path, _line(node), "session-minting", message))
    return findings


def _variables(node: Node) -> Iterator[str]:
    """Yield the variables an argument expands, excluding nested command substitutions."""
    if node.type == "command_substitution":
        return
    if node.type == "variable_name":
        yield _text(node)
    for child in node.children:
        yield from _variables(child)


def _named_session(variable: str) -> bool:
    name = variable.lower()
    return "session" in name and not name.endswith(("file", "files"))


def _key(node: Node) -> str:
    """Return a redirect or argument target in a form that compares across uses."""
    return _unquoted(node)


def _file_reads(node: Node) -> Iterator[str]:
    """Yield the targets that a node reads with `<` or passes to a command as a word."""
    for child in _walk(node):
        if child.type == "file_redirect" and _text(child.children[-2]) == "<":
            yield _key(child.children[-1])
        elif child.type == "command":
            yield from (_key(word) for word in _command_words(child)[1:])


def _variables_all(node: Node) -> Iterator[str]:
    """Yield every variable that a node expands, nested substitutions included."""
    for child in _walk(node):
        if child.type == "variable_name":
            yield _text(child)


def _runs_login(node: Node) -> bool:
    """True when a node runs the real OIDC login."""
    return any(
        child.type == "command"
        and any(Path(word).name == "oidc_login.py" for word, _ in _executed(_command_words(child)))
        for child in _walk(node)
    )


def _redirects(node: Node, *operators: str) -> list[str]:
    """Return the targets of the node's own redirections that use one of the operators."""
    return [
        _key(child.children[-1])
        for child in node.children
        if child.type == "file_redirect" and _text(child.children[-2]) in operators
    ]


class SessionFlow:
    """The variables and files that hold a session value.

    A session value comes from the real OIDC login or from a variable whose
    name says so. It moves through assignments, through files that a command
    writes it to, and through values read back from those files.
    """

    def __init__(self, root: Node) -> None:
        self.variables: set[str] = set()
        self.files: set[str] = set()
        size = None
        while size != (len(self.variables), len(self.files)):
            size = (len(self.variables), len(self.files))
            for node in _walk(root):
                if node.type == "variable_assignment":
                    self._assignment(node)
                elif node.type == "redirected_statement":
                    self._redirected(node)

    def holds(self, variable: str) -> bool:
        return variable in self.variables or _named_session(variable)

    def expands(self, node: Node) -> bool:
        return any(map(self.holds, _variables_all(node)))

    def _assignment(self, node: Node) -> None:
        name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
        if name is None or value is None:
            return
        if self.expands(value) or _runs_login(value) or any(target in self.files for target in _file_reads(value)):
            self.variables.add(_text(name))

    def _redirected(self, node: Node) -> None:
        body = node.child_by_field_name("body") or node.children[0]
        if self.expands(body):
            self.files.update(_redirects(node, ">", ">>"))
        if not any(target in self.files for target in _redirects(node, "<")):
            return
        for command in _walk(body):
            if command.type == "command" and _words(command)[:1] in (["read"], ["mapfile"], ["readarray"]):
                self.variables.update(word for word in _words(command)[1:] if not word.startswith("-"))


def _export_findings(path: str, node: Node, flow: SessionFlow) -> list[Finding]:
    findings = []
    for child in node.named_children:
        if child.type == "variable_name":
            name, value = child, None
        elif child.type == "variable_assignment":
            name, value = child.child_by_field_name("name"), child.child_by_field_name("value")
        else:
            continue
        if flow.holds(_text(name)) or (value is not None and flow.expands(value)):
            message = f"export {_text(name)} puts a session value in every child process environment"
            findings.append(Finding(path, _line(child), "session-argv", message))
    return findings


def _command_findings(path: str, node: Node, flow: SessionFlow) -> list[Finding]:
    name = node.child_by_field_name("name")
    if name is None:
        return []
    places = [(child, "environment") for child in node.children if child.type == "variable_assignment"]
    if _text(name) not in BUILTINS:
        places += [(argument, "argv") for argument in node.children_by_field_name("argument")]
    findings = []
    for place, kind in places:
        leaked = sorted({variable for variable in _variables(place) if flow.holds(variable)})
        if leaked:
            message = f"${leaked[0]} reaches a process {kind}; pass a mode-0600 file path"
            findings.append(Finding(path, _line(place), "session-argv", message))
    return findings


def _session_argv(path: str, root: Node) -> list[Finding]:
    """Keep session values out of every process argv and environment; pass a file path instead."""
    flow = SessionFlow(root)
    findings = []
    for node in _walk(root):
        if node.type == "declaration_command" and _text(node.children[0]) == "export":
            findings.extend(_export_findings(path, node, flow))
        elif node.type == "command":
            findings.extend(_command_findings(path, node, flow))
    return findings


def _words(command: Node) -> list[str]:
    return [_unquoted(word) for word in _command_words(command)]


@dataclass(frozen=True)
class Command:
    """A command as written, and the program and arguments it runs."""

    node: Node
    words: list[str]
    executed: list[str]


def _runs_script(script: str) -> Callable[[Command], bool]:
    """The command runs `python <script>`."""
    return lambda command: command.executed[:2] == ["python", script]


def _runs_exactly(*executed: str) -> Callable[[Command], bool]:
    """The command runs exactly this program and these arguments."""
    return lambda command: command.executed == list(executed)


def _option_value(words: list[str], option: str) -> str | None:
    return next((words[index + 1] for index, word in enumerate(words[:-1]) if word == option), None)


def _session_probe(script: str) -> Callable[[Command], bool]:
    """The command runs a host probe with the session file that the OIDC login wrote."""
    return lambda command: (
        command.executed[:2] == ["python", f"${{SCRIPT_DIR}}/{script}"]
        and _option_value(command.executed, "--session-file") == "$session_file"
    )


def _helper_call(*words: str) -> Callable[[Command], bool]:
    return lambda command: command.words == list(words)


# Each operation the entry harness must run, as a test on a running command.
REQUIRED_OPERATIONS: tuple[tuple[str, Callable[[Command], bool]], ...] = (
    ("assert_skipped_migrations for the web container", _helper_call("assert_skipped_migrations", "$WEB")),
    ("assert_home_writable for the web container", _helper_call("assert_home_writable", "$WEB")),
    (
        "the image runtime dependency probe with the production export",
        _runs_exactly(
            "python",
            "/smoke/runtime_dependencies.py",
            "--requirements",
            "/smoke-export/requirements.txt",
            "--profile",
            "portal",
        ),
    ),
    ("assert_compiled_catalogs for the web container", _helper_call("assert_compiled_catalogs", "$WEB")),
    ("the real OIDC login", _runs_script("/smoke/oidc_login.py")),
    ("assert_shipped_packs_match_manifest", _helper_call("assert_shipped_packs_match_manifest", "$WEB")),
    ("assert_oidc_user_absent", _helper_call("assert_oidc_user_absent")),
    ("assert_oidc_user_provisioned", _helper_call("assert_oidc_user_provisioned")),
    ("the websocket probe with the login session file", _session_probe("ws_handshake.py")),
    ("the page probe with the login session file", _session_probe("page_smoke.py")),
    ("the worker heartbeat checks", _helper_call("check_worker_heartbeats")),
)


def _set_options(words: list[str]) -> tuple[set[str], set[str]]:
    """Return the shell options a `set` command enables and disables."""
    enabled: set[str] = set()
    disabled: set[str] = set()
    index = 1
    while index < len(words) and words[index] != "--" and words[index][:1] in {"-", "+"}:
        word = words[index]
        target = enabled if word[0] == "-" else disabled
        letters = word[1:]
        if "o" in letters and index + 1 < len(words):
            target.add(words[index + 1])
            index += 1
        if "e" in letters:
            target.add("errexit")
        index += 1
    return enabled, disabled


# Nodes that run their children unconditionally with errexit in force. A plain
# assignment fails with its command substitution; an argument or a `local`
# declaration hides that failure, so command and declaration nodes stop the walk.
PASS_THROUGH = frozenset(
    {
        "program",
        "pipeline",
        "subshell",
        "compound_statement",
        "redirected_statement",
        "string",
        "command_substitution",
        "variable_assignment",
    }
)


def _or_fallback_is_fail(operator: Node) -> bool:
    fallback = operator.next_named_sibling
    return fallback is not None and fallback.type == "command" and _words(fallback)[:1] == ["fail"]


def _list_runs(node: Node, parent: Node) -> bool:
    """A list member runs and fails the run only as the left operand of `|| fail`.

    Bash skips a `||` fallback and a `&&` right operand when the left operand
    decides, and errexit ignores a failure in a `&&` left operand.
    """
    before, after = node.prev_sibling, node.next_sibling
    if before is not None and _text(before) in {"||", "&&"}:
        return False
    if after is not None and _text(after) == "&&":
        return False
    return after is None or _text(after) != "||" or _or_fallback_is_fail(after)


def _runs_and_can_fail(node: Node) -> bool:
    """True when the command always runs and its failure stops the harness."""
    while node.parent is not None:
        parent = node.parent
        if parent.type == "list":
            if not _list_runs(node, parent):
                return False
        elif parent.type not in PASS_THROUGH:
            return False
        node = parent
    return True


def _early_stops(path: str, commands: list[Command]) -> list[Finding]:
    """Reject a command that can end the harness with success before its checks run."""
    findings = []
    for command in commands:
        program, arguments = command.words[0], command.words[1:]
        if program == "exit" and not (len(arguments) == 1 and re.fullmatch(r"[1-9][0-9]{0,2}", arguments[0])):
            message = "exit must stop the harness with a literal non-zero status"
        elif program == "exec" and arguments:
            message = "exec must not replace the harness process"
        elif (
            program == "trap"
            and arguments[:1] != ["-"]
            and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", arguments[0] if arguments else "")
        ):
            message = "a trap must name a harness function"
        else:
            continue
        findings.append(Finding(path, _line(command.node), "required-operations", message))
    return findings


def _required_operations(path: str, root: Node) -> list[Finding]:
    """Require the entry harness to run each security operation under strict mode."""
    if Path(path).name != "stack_smoke.sh":
        return []
    commands = [
        Command(node, words, [text for text, _ in _executed(_command_words(node))])
        for node in _walk(root)
        if node.type == "command" and (words := _words(node))
    ]
    findings = []
    for command in commands:
        if command.words[0] == "set" and _set_options(command.words)[1] & STRICT_OPTIONS:
            message = f"{' '.join(command.words)} disables errexit or pipefail"
            findings.append(Finding(path, _line(command.node), "required-operations", message))
    strict = next(
        (
            command.node.start_byte
            for command in commands
            if command.words[0] == "set"
            and command.node.parent is not None
            and command.node.parent.type == "program"
            and _set_options(command.words)[0] >= STRICT_OPTIONS
        ),
        None,
    )
    if strict is None:
        findings.append(Finding(path, 1, "required-operations", "the harness does not run set -e and -o pipefail"))
    findings.extend(_early_stops(path, commands))
    running = [command for command in commands if _runs_and_can_fail(command.node)]
    late = False
    for description, present in REQUIRED_OPERATIONS:
        matches = [command for command in running if present(command)]
        if not matches:
            findings.append(Finding(path, 1, "required-operations", f"the harness does not run {description}"))
        elif strict is not None and all(command.node.start_byte < strict for command in matches):
            late = True
    if late:
        message = "set -e and -o pipefail must run before every required operation"
        findings.append(Finding(path, 1, "required-operations", message))
    return findings


RULES = (_image_user, _production_posture, _session_minting, _session_argv, _required_operations)


def check_script(text: str, path: str) -> list[Finding]:
    """Return the rule findings for one harness script."""
    root = PARSER.parse(text.encode()).root_node
    if root.has_error:
        return [Finding(path, 1, "parse-error", "the script is not valid bash")]
    return [finding for rule in RULES for finding in rule(path, root)]


def main(paths: list[str]) -> int:
    """Check each script and report violations."""
    scripts = [Path(path) for path in paths] or sorted(DIRECTORY.glob("*.sh"))
    findings = [
        finding for script in scripts for finding in check_script(script.read_text(encoding="utf-8"), str(script))
    ]
    for finding in findings:
        sys.stderr.write(f"{finding}\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
