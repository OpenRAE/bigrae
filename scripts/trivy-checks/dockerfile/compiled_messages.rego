# METADATA
# title: Django message catalogs compile before static collection
# description: >-
#   ADR-016-R3. A RUN that collects Django static files compiles the message
#   catalogs earlier in the same RUN, joined only by &&, so a skipped or failed
#   compile stops the build. The stack smoke checks that the built image ships
#   the compiled .mo files.
# scope: package
# schemas:
#   - input: schema["dockerfile"]
# custom:
#   id: SHIFTER-DS-002
#   avd_id: SHIFTER-DS-002
#   severity: MEDIUM
#   short_code: compiled-messages
#   recommended_actions: >-
#     Run `python manage.py compilemessages && python manage.py collectstatic`
#     in one RUN instruction.
#   input:
#     selector:
#       - type: dockerfile
package user.dockerfile.SHIFTER_DS_002

import data.user.lib.shell
import rego.v1

deny contains res if {
	some instruction in input.Stages[_].Commands
	instruction.Cmd == "run"
	commands := shell.commands(instruction)
	some k, words in commands
	shell.manage(words, "collectstatic")
	not compiled_before(commands, k)
	res := result.new("collectstatic must run after compilemessages in the same RUN", instruction)
}

deny contains res if {
	some instruction in input.Stages[_].Commands
	instruction.Cmd == "run"
	some words in shell.commands(instruction)
	shell.manage(words, "collectstatic")
	not shell.and_chain(instruction)
	res := result.new("a RUN that collects static files must join its commands with && only", instruction)
}

compiled_before(commands, k) if {
	some k2, words in commands
	k2 < k
	shell.manage(words, "compilemessages")
}
