# Shared helpers for the rendered-chart policy (ADR-006, ADR-007).
#
# CI and the pre-commit hook run conftest with --combine on one rendered file
# for each supported values file. The input is then an array of
# {"path": <rendered file>, "contents": <one Kubernetes document>} elements.
# Rules group documents by path, so one profile never supplies another
# profile's missing object.
package main

rendered_paths contains f.path if {
	some f in input
}

profile_documents(path) := [f.contents |
	some f in input
	f.path == path
	is_object(f.contents)
]

has_key(obj, key) if {
	_ = obj[key]
}

document_name(doc) := name if {
	name := doc.metadata.name
	is_string(name)
} else := "<unnamed>"

# A render that holds no Deployment has nothing for the pod rules to check.
# Fail it, so an empty or broken render cannot pass silently.
deny contains msg if {
	some path in rendered_paths
	count([doc | some doc in profile_documents(path); doc.kind == "Deployment"]) == 0
	msg := sprintf("%s: render contains no Deployment; ADR-006-R2 has no workload to check", [path])
}
