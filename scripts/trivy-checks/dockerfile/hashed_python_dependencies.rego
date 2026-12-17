# METADATA
# title: Python dependencies install from a frozen, hash-pinned lock export
# description: >-
#   A Python image installs its dependencies from a frozen uv.lock export with
#   hashes and without dev groups or extras. pip installs only the file that a
#   uv export earlier in the same RUN wrote, and verifies each hash. That RUN
#   joins its commands with && only, and only uv venv may run between the export
#   and the install. The install takes no other package operand. The check
#   is an allowlist on the executed program: every other use of a Python
#   installer fails. A command that hides another command from the check fails:
#   a nested shell, eval, backticks, a nested command substitution, an installer
#   inside a substitution or find -exec, and python -c code that names an
#   installer. A program that a variable or a copied script names is out of
#   reach of a static check. The stack smoke checks the installed set of each
#   built Python image against the production export.
# scope: package
# schemas:
#   - input: schema["dockerfile"]
# custom:
#   id: SHIFTER-DS-001
#   avd_id: SHIFTER-DS-001
#   severity: HIGH
#   short_code: hashed-python-dependencies
#   recommended_actions: >-
#     Use `uv export --frozen --no-dev` without --no-hashes, extras, or groups,
#     and install it with `pip install --require-hashes -r <file>`.
#   input:
#     selector:
#       - type: dockerfile
package user.dockerfile.SHIFTER_DS_001

import data.user.lib.shell
import rego.v1

# Flags that add unlocked, unhashed, or non-runtime dependencies to an export.
forbidden_export_flags := {"--no-hashes", "--extra", "--all-extras", "--group", "--all-groups", "--only-group", "--only-dev"}

dev_exclusion_flags := {"--no-dev", "--no-default-groups"}

installer_programs := {
	"pip", "pip3", "uv", "uvx", "poetry", "pipenv", "pdm", "pipx",
	"conda", "mamba", "micromamba", "easy_install", "ensurepip",
}

# An installer token in program text, such as python -c code.
installer_token := `(^|[^A-Za-z0-9_.-])(pip3?|uvx?|poetry|pipenv|pdm|pipx|conda|mamba|micromamba|easy_install|ensurepip)([^A-Za-z0-9_-]|$)`

shells := {"sh", "bash", "dash", "ash", "zsh", "ksh", "su"}

flag_name(word) := split(word, "=")[0]

has_flag(words, flag) if {
	some word in words
	flag_name(word) == flag
}

option_values(words, flags) := {words[i + 1] | some i, word in words; word in flags} | {value |
	some word in words
	some flag in flags
	startswith(word, concat("", [flag, "="]))
	value := substring(word, count(flag) + 1, -1)
}

# The approved uses of a Python installer program.
export(inv) if {
	inv[0] == "uv"
	inv[1] == "export"
}

hashed_install(inv) if {
	inv[0] == "uv"
	inv[1] == "pip"
	inv[2] in {"install", "sync"}
}

hashed_install(inv) if {
	inv[0] in {"pip", "pip3"}
	inv[1] == "install"
}

sync(inv) if {
	inv[0] == "uv"
	inv[1] == "pip"
	inv[2] == "sync"
}

approved(inv) if export(inv)

approved(inv) if hashed_install(inv)

approved(inv) if {
	inv[0] == "uv"
	inv[1] == "venv"
}

approved(inv) if {
	inv[0] == "uv"
	inv[1] == "pip"
	inv[2] == "uninstall"
}

approved(inv) if {
	inv[0] in {"pip", "pip3"}
	inv[1] == "uninstall"
}

installer(inv) if inv[0] in installer_programs

installer(inv) if {
	shell.python(inv[0])
	shell.basename(inv[1]) == "setup.py"
}

export_failures(inv) := (missing_frozen | included_dev) | forbidden if {
	missing_frozen := {"it is not --frozen" | not has_flag(inv, "--frozen")}
	included_dev := {"it includes dev groups" | count({flag | some flag in dev_exclusion_flags; has_flag(inv, flag)}) == 0}
	forbidden := {sprintf("it uses %s", [flag]) | some flag in forbidden_export_flags; has_flag(inv, flag)}
}

install_failures(inv) := (unhashed | unverified) | unlocked if {
	unhashed := {"it does not use --require-hashes" | not has_flag(inv, "--require-hashes")}
	unverified := {"it uses --no-verify-hashes" | has_flag(inv, "--no-verify-hashes")}
	unlocked := {"it does not install from a requirements file" | count(install_files(inv)) == 0}
}

install_files(inv) := option_values(inv, {"-r", "--requirement"}) | {file | sync(inv); some file in operands(inv)}

# pip and uv pip options that take a separate value.
install_value_options := {
	"-r", "--requirement", "-c", "--constraint", "--python", "-p", "--target", "-t", "--prefix", "--root",
	"-i", "--index-url", "--extra-index-url", "-f", "--find-links", "--only-binary", "--no-binary",
	"--platform", "--python-version", "--implementation", "--abi", "--cache-dir", "--python-platform",
	"--index-strategy", "--keyring-provider", "--link-mode", "--exclude-newer", "--log", "--proxy",
	"--retries", "--timeout", "--trusted-host", "--cert", "--client-cert", "--progress-bar",
}

# The words after `pip install`, `uv pip install`, or `uv pip sync`.
install_arguments(inv) := array.slice(inv, 2, count(inv)) if inv[0] in {"pip", "pip3"}

install_arguments(inv) := array.slice(inv, 3, count(inv)) if inv[0] == "uv"

operands(inv) := [word |
	args := install_arguments(inv)
	some i, word in args
	not startswith(word, "-")
	not value_of_option(args, i)
]

value_of_option(args, i) if {
	i > 0
	args[i - 1] in install_value_options
}

# Package operands and editable installs that do not come from the export.
extra_operands(inv) := {word | not sync(inv); some word in operands(inv)} | {word |
	sync(inv)
	ops := operands(inv)
	some word in array.slice(ops, 0, count(ops) - 1)
} | {word |
	some word in install_arguments(inv)
	flag_name(word) in {"-e", "--editable"}
}

# The output files of uv exports earlier in the same RUN. Only `uv venv` may run
# between the export and the install, and no command between them redirects.
exported_before(commands, k) := {file |
	some k0, words in commands
	k0 < k
	export(shell.invocation(words))
	count({m | some m, between in commands; k0 < m; m < k; not venv(between)}) == 0
	some file in option_values(shell.invocation(words), {"--output-file", "-o"})
}

venv(words) if {
	inv := shell.invocation(words)
	inv[0] == "uv"
	inv[1] == "venv"
	every word in words {
		not contains(word, ">")
	}
}

# Top-level commands of each RUN instruction.
top_level contains [instruction, commands, k, shell.invocation(words)] if {
	some instruction in input.Stages[_].Commands
	instruction.Cmd == "run"
	commands := shell.commands(instruction)
	some k, words in commands
}

deny contains res if {
	some [instruction, _, _, inv] in top_level
	installer(inv)
	not approved(inv)
	res := result.new(sprintf("%s is not an approved Python install command", [concat(" ", inv)]), instruction)
}

deny contains res if {
	some [instruction, _, _, inv] in top_level
	export(inv)
	some failure in export_failures(inv)
	res := result.new(sprintf("uv export must give a frozen, hashed runtime lock: %s", [failure]), instruction)
}

deny contains res if {
	some [instruction, _, _, inv] in top_level
	hashed_install(inv)
	some failure in install_failures(inv)
	res := result.new(sprintf("pip install must verify locked hashes: %s", [failure]), instruction)
}

# Each installed requirements file comes directly from a uv export in the RUN.
deny contains res if {
	some [instruction, commands, k, inv] in top_level
	hashed_install(inv)
	some file in install_files(inv)
	not file in exported_before(commands, k)
	res := result.new(sprintf("pip install must directly follow the uv export that writes %s", [file]), instruction)
}

deny contains res if {
	some [instruction, _, _, inv] in top_level
	hashed_install(inv)
	some word in extra_operands(inv)
	res := result.new(sprintf("pip install must install only the exported requirements file, not %s", [word]), instruction)
}

# A failed or skipped export must stop the build before the install.
deny contains res if {
	some [instruction, _, _, inv] in top_level
	hashed_install(inv)
	not shell.and_chain(instruction)
	res := result.new("a RUN with a hashed install must join its commands with && only", instruction)
}

# An installer inside a command substitution or find -exec.
deny contains res if {
	some instruction in input.Stages[_].Commands
	instruction.Cmd == "run"
	some words in shell.commands(instruction)
	some command in shell.embedded(words)
	installer(shell.invocation(command))
	res := result.new("a Python install command must be a top-level RUN command", instruction)
}

# Commands whose real command is text that no rule can read.
hidden(words) if {
	inv := shell.invocation(words)
	inv[0] in shells
	some word in array.slice(inv, 1, count(inv))
	regex.match(`^-[A-Za-z]*c[A-Za-z]*$`, word)
}

hidden(words) if shell.invocation(words)[0] == "eval"

hidden(words) if {
	some word in words
	contains(word, "`")
}

hidden(words) if {
	some word in words
	some text in shell.substitutions(word)
	contains(text, "$(")
}

# env -S runs a string as a command line.
hidden(words) if {
	some i, word in words
	shell.basename(word) == "env"
	some j, option in words
	j > i
	regex.match(`^(-S|--split-string)`, option)
}

hidden(words) if {
	inv := shell.invocation(words)
	shell.python(inv[0])
	some i, word in inv
	word == "-c"
	regex.match(installer_token, inv[i + 1])
}

deny contains res if {
	some instruction in input.Stages[_].Commands
	instruction.Cmd == "run"
	some words in shell.all_commands(instruction)
	hidden(words)
	res := result.new("RUN must not hide commands from the dependency checks (nested shell, eval, backticks, nested substitution, env -S, or python -c installer)", instruction)
}
