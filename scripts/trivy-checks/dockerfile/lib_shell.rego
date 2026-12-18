# METADATA
# title: Shell command helpers for the repository Dockerfile checks
# description: >-
#   Splits a RUN instruction into simple commands and their words with POSIX
#   quote rules, so quoting does not change a word and a quoted operator does
#   not start a command. A rule classifies a command only by its executed
#   program: the first word after assignments and command prefixes, by
#   basename, with `python -m <module>` as the module.
# scope: package
package user.lib.shell

import rego.v1

# One shell token: a word made of quoted strings, escapes, file-descriptor
# redirections such as 2>&1, and plain characters, or one control operator.
token_pattern := `(?:'[^']*'|"(?:[^"\\]|\\.)*"|\\.|[0-9]*[<>]&[0-9-]*|[^\s'"\\;&|])+|&&|\|\||;|\||&`

# One part of a word: a single-quoted string, a double-quoted string, an
# escaped character, or plain characters.
part_pattern := `'[^']*'|"(?:[^"\\]|\\.)*"|\\.|[^'"\\]+`

operators := {"&&", "||", ";", "|", "&"}

tokens(text) := regex.find_n(token_pattern, text, -1)

# Simple commands of shell source text, each as its list of unquoted words.
lex(text) := [command |
	parts := tokens(text)
	bounds := array.concat(array.concat([-1], [i | some i, token in parts; token in operators]), [count(parts)])
	some b in numbers.range(0, count(bounds) - 2)
	command := [unquote(token) | some token in array.slice(parts, bounds[b] + 1, bounds[b + 1])]
	count(command) > 0
]

unquote(word) := concat("", [unquote_part(part) | some part in regex.find_n(part_pattern, word, -1)])

unquote_part(part) := substring(part, 1, count(part) - 2) if startswith(part, "'")

unquote_part(part) := regex.replace(substring(part, 1, count(part) - 2), `\\(.)`, "$1") if startswith(part, `"`)

unquote_part(part) := substring(part, 1, 1) if startswith(part, `\`)

unquote_part(part) := part if {
	not startswith(part, "'")
	not startswith(part, `"`)
	not startswith(part, `\`)
}

# An exec-form RUN gives its words directly. No shell lexes them.
exec_form(instruction) if regex.match(`^\s*(?i:run)\s+(?:--\S+\s+)*\[`, instruction.Original)

# The top-level simple commands of a RUN instruction.
commands(instruction) := [instruction.Value] if exec_form(instruction)

commands(instruction) := lex(concat(" ", instruction.Value)) if not exec_form(instruction)

# The control operators that join the commands of a RUN instruction.
run_operators(instruction) := [] if exec_form(instruction)

run_operators(instruction) := [token | some token in tokens(concat(" ", instruction.Value)); token in operators] if {
	not exec_form(instruction)
}

# Each command of the RUN runs only when every earlier command succeeds.
and_chain(instruction) if {
	every operator in run_operators(instruction) {
		operator == "&&"
	}
}

# The text of each command substitution in a word, from its first `$(` to its
# last `)`. A nested substitution stays in the text; a rule rejects it.
substitutions(word) := [match[1] | some match in regex.find_all_string_submatch_n(`\$\((.*)\)`, word, -1)]

# Commands that run inside a word: command substitutions, and `find -exec`.
embedded(words) := array.concat(
	[command | some word in words; some text in substitutions(word); some command in lex(text)],
	find_exec(words),
)

find_exec(words) := [array.slice(args, i + 1, end) |
	args := argv(words)
	basename(args[0]) == "find"
	some i, word in args
	word in {"-exec", "-execdir", "-ok", "-okdir"}
	end := min({j | some j, w in args; j > i; w in {";", "+"}} | {count(args)})
] if count(argv(words)) > 0

find_exec(words) := [] if count(argv(words)) == 0

# Every command a rule must classify: the top-level commands and the commands
# embedded in them.
all_commands(instruction) := array.concat(
	commands(instruction),
	[command | some words in commands(instruction); some command in embedded(words)],
)

# The program name of a word: no leading subshell parentheses and no directory.
basename(word) := regex.replace(regex.replace(word, `^\(+`, ""), `^.*/`, "")

# Programs and shell reserved words that run the command that follows them.
command_prefixes := {
	"env", "exec", "command", "nohup", "nice", "sudo", "time", "setsid", "stdbuf", "xargs", "timeout",
	"if", "then", "else", "elif", "do", "while", "until", "!", "{",
}

# The options of each prefix that take a separate value.
prefix_value_options := {
	"env": {"-u", "--unset", "-C", "--chdir"},
	"exec": {"-a"},
	"nice": {"-n", "--adjustment"},
	"sudo": {
		"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir", "-h", "--host",
		"-p", "--prompt", "-r", "--role", "-t", "--type", "-U", "--other-user", "-T", "--command-timeout",
	},
	"stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
	"xargs": {"-a", "--arg-file", "-d", "--delimiter", "-E", "-I", "-L", "-n", "--max-args", "-P", "--max-procs", "-s", "--max-chars"},
	"timeout": {"-s", "--signal", "-k", "--kill-after"},
}

# The program of the last prefix before word i.
nearest_prefix(words, i) := basename(words[max({j | some j, word in words; j < i; basename(word) in command_prefixes})])

prefix_word(words, i) if regex.match(`^[A-Za-z_][A-Za-z0-9_]*=`, words[i])

# A function header: the body runs the command that follows.
prefix_word(words, i) if regex.match(`^[A-Za-z_][A-Za-z0-9_-]*\(\)$`, words[i])

prefix_word(words, i) if basename(words[i]) in command_prefixes

# Options of a command prefix, their values, and the duration of `timeout`.
prefix_word(words, i) if {
	startswith(words[i], "-")
	some j, word in words
	j < i
	basename(word) in command_prefixes
}

prefix_word(words, i) if {
	i > 0
	words[i - 1] in object.get(prefix_value_options, nearest_prefix(words, i), set())
}

prefix_word(words, i) if {
	nearest_prefix(words, i) == "timeout"
	regex.match(`^[0-9.]+[smhd]?$`, words[i])
}

# The program and its arguments, after NAME=value assignments and prefixes.
argv(words) := array.slice(words, first, count(words)) if {
	first := min({i | some i, _ in words; not prefix_word(words, i)})
}

argv(words) := [] if count({i | some i, _ in words; not prefix_word(words, i)}) == 0

python(word) if regex.match(`^python[0-9.]*$`, basename(word))

# The executed program by basename, then its arguments. `python -m X` runs X.
invocation(words) := array.slice(args, 2, count(args)) if {
	args := argv(words)
	python(args[0])
	args[1] == "-m"
}

invocation(words) := array.concat([basename(args[0])], array.slice(args, 1, count(args))) if {
	args := argv(words)
	count(args) > 0
	not module_run(args)
}

invocation(words) := [] if count(argv(words)) == 0

module_run(args) if {
	python(args[0])
	args[1] == "-m"
}

# The command runs `python manage.py <subcommand>` or `manage.py <subcommand>`.
manage(words, subcommand) if {
	args := invocation(words)
	python(args[0])
	basename(args[1]) == "manage.py"
	args[2] == subcommand
}

manage(words, subcommand) if {
	args := invocation(words)
	args[0] == "manage.py"
	args[1] == subcommand
}
