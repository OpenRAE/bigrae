# Tests for the ADR-006-R2 rules in pod_security.rego.
# Run them with: conftest verify --policy platform/charts/policy
package main

hardened_container := {
	"name": "web",
	"image": "example/web:1",
	"securityContext": {
		"allowPrivilegeEscalation": false,
		"capabilities": {"drop": ["ALL"]},
		"readOnlyRootFilesystem": true,
		"runAsNonRoot": true,
		"runAsUser": 1000,
		"runAsGroup": 1000,
	},
}

hardened_pod := {
	"securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
	"containers": [hardened_container],
}

deployment(pod) := {
	"apiVersion": "apps/v1",
	"kind": "Deployment",
	"metadata": {"name": "web", "namespace": "shifter-platform"},
	"spec": {"template": {"spec": pod}},
}

# One rendered profile: the Deployment under test plus the namespace coverage that R3 needs.
render(pod) := [
	{"path": "values-test.yaml", "contents": deployment(pod)},
	{"path": "values-test.yaml", "contents": default_deny("shifter-platform")},
]

default_deny(namespace) := {
	"apiVersion": "networking.k8s.io/v1",
	"kind": "NetworkPolicy",
	"metadata": {"name": "default-deny", "namespace": namespace},
	"spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
}

# object.union merges nested objects, so replace a key by removing it first.
replace_key(obj, key, value) := object.union(object.remove(obj, [key]), {key: value})

with_container_sc(sc) := replace_key(hardened_pod, "containers", [replace_key(hardened_container, "securityContext", sc)])

without_container_field(key) := with_container_sc(object.remove(hardened_container.securityContext, [key]))

replace_container_field(key, value) := with_container_sc(object.union(hardened_container.securityContext, {key: value}))

denied_with(pod, fragment) if {
	some msg in deny with input as render(pod)
	contains(msg, fragment)
}

test_hardened_deployment_passes if {
	count(deny) == 0 with input as render(hardened_pod)
}

test_missing_pod_seccomp_fails if {
	denied_with(object.remove(hardened_pod, ["securityContext"]), "seccompProfile.type must be 'RuntimeDefault'")
}

test_wrong_pod_seccomp_fails if {
	denied_with(replace_key(hardened_pod, "securityContext", {"seccompProfile": {"type": "Unconfined"}}), "seccompProfile.type must be 'RuntimeDefault'")
}

test_container_seccomp_alone_does_not_satisfy_pod_seccomp if {
	pod := object.union(object.remove(hardened_pod, ["securityContext"]), {"containers": [object.union(hardened_container, {"securityContext": object.union(hardened_container.securityContext, {"seccompProfile": {"type": "RuntimeDefault"}})})]})
	denied_with(pod, "pod-level securityContext.seccompProfile.type")
}

test_allow_privilege_escalation_true_fails if {
	denied_with(replace_container_field("allowPrivilegeEscalation", true), "allowPrivilegeEscalation: false")
}

test_allow_privilege_escalation_missing_fails if {
	denied_with(without_container_field("allowPrivilegeEscalation"), "allowPrivilegeEscalation: false")
}

test_read_only_root_filesystem_missing_fails if {
	denied_with(without_container_field("readOnlyRootFilesystem"), "readOnlyRootFilesystem: true")
}

test_run_as_non_root_missing_fails if {
	denied_with(without_container_field("runAsNonRoot"), "runAsNonRoot: true")
}

test_privileged_container_fails if {
	denied_with(replace_container_field("privileged", true), "privileged: true")
}

test_capabilities_missing_fails if {
	denied_with(without_container_field("capabilities"), "must drop ALL capabilities")
}

test_capabilities_partial_drop_fails if {
	denied_with(replace_container_field("capabilities", {"drop": ["NET_RAW"]}), "must drop ALL capabilities")
}

test_capabilities_extra_drop_entry_fails if {
	denied_with(replace_container_field("capabilities", {"drop": ["ALL", "NET_RAW"]}), "must drop ALL capabilities")
}

test_capabilities_add_fails if {
	denied_with(replace_container_field("capabilities", {"drop": ["ALL"], "add": ["NET_BIND_SERVICE"]}), "must not set capabilities.add")
}

test_capabilities_empty_add_fails if {
	denied_with(replace_container_field("capabilities", {"drop": ["ALL"], "add": []}), "must not set capabilities.add")
}

test_container_seccomp_unconfined_fails if {
	denied_with(replace_container_field("seccompProfile", {"type": "Unconfined"}), "container-level seccompProfile.type")
}

test_container_seccomp_runtime_default_passes if {
	count(deny) == 0 with input as render(replace_container_field("seccompProfile", {"type": "RuntimeDefault"}))
}

test_container_seccomp_non_mapping_fails if {
	denied_with(replace_container_field("seccompProfile", "RuntimeDefault"), "container-level seccompProfile.type")
}

test_root_uid_fails if {
	denied_with(replace_container_field("runAsUser", 0), "runAsUser must be a positive integer")
}

test_missing_run_as_user_fails if {
	denied_with(without_container_field("runAsUser"), "runAsUser must be a positive integer")
}

test_missing_run_as_group_fails if {
	denied_with(without_container_field("runAsGroup"), "runAsGroup must be a positive integer")
}

test_zero_run_as_group_fails if {
	denied_with(replace_container_field("runAsGroup", 0), "runAsGroup must be a positive integer")
}

test_boolean_run_as_user_fails if {
	denied_with(replace_container_field("runAsUser", true), "runAsUser must be a positive integer")
}

test_boolean_run_as_group_fails if {
	denied_with(replace_container_field("runAsGroup", true), "runAsGroup must be a positive integer")
}

test_string_run_as_user_fails if {
	denied_with(replace_container_field("runAsUser", "1000"), "runAsUser must be a positive integer")
}

test_fractional_run_as_user_fails if {
	denied_with(replace_container_field("runAsUser", 1000.5), "runAsUser must be a positive integer")
}

test_pod_level_identity_inheritance_passes if {
	sc := object.remove(hardened_container.securityContext, ["runAsNonRoot", "runAsUser", "runAsGroup"])
	pod := object.union(with_container_sc(sc), {"securityContext": {
		"seccompProfile": {"type": "RuntimeDefault"},
		"runAsNonRoot": true,
		"runAsUser": 1000,
		"runAsGroup": 1000,
	}})
	count(deny) == 0 with input as render(pod)
}

test_container_override_of_inherited_identity_fails if {
	pod := object.union(replace_container_field("runAsNonRoot", false), {"securityContext": {
		"seccompProfile": {"type": "RuntimeDefault"},
		"runAsNonRoot": true,
	}})
	denied_with(pod, "runAsNonRoot: true")
}

test_unsafe_init_container_fails if {
	init := replace_key(object.union(hardened_container, {"name": "init"}), "securityContext", {"runAsNonRoot": true})
	denied_with(object.union(hardened_pod, {"initContainers": [init]}), "initContainer \"init\" must set allowPrivilegeEscalation: false")
}

test_hardened_init_container_passes if {
	init := object.union(hardened_container, {"name": "init"})
	count(deny) == 0 with input as render(object.union(hardened_pod, {"initContainers": [init]}))
}

test_empty_container_security_context_fails if {
	pod := with_container_sc({})
	count({msg | some msg in deny with input as render(pod)}) >= 4
}

test_scalar_container_security_context_fails if {
	denied_with(with_container_sc("not-a-mapping"), "securityContext must be a mapping")
}

test_scalar_pod_security_context_fails if {
	denied_with(object.union(hardened_pod, {"securityContext": "not-a-mapping"}), "spec.template.spec.securityContext must be a mapping")
}

test_missing_containers_fails if {
	denied_with(object.remove(hardened_pod, ["containers"]), "spec.template.spec.containers must be a non-empty list")
}

test_empty_containers_fails if {
	denied_with(object.union(hardened_pod, {"containers": []}), "spec.template.spec.containers must be a non-empty list")
}

test_scalar_init_containers_fails if {
	denied_with(object.union(hardened_pod, {"initContainers": "not-a-list"}), "spec.template.spec.initContainers must be a list")
}

test_non_mapping_container_entry_fails if {
	denied_with(object.union(hardened_pod, {"containers": ["web"]}), "container entry must be a mapping")
}

test_non_mapping_pod_spec_fails if {
	doc := replace_key(deployment(hardened_pod), "spec", {"template": "not-a-mapping"})
	some msg in deny with input as [{"path": "values-test.yaml", "contents": doc}]
	contains(msg, "spec.template.spec must be a mapping")
}

test_non_deployment_kinds_are_not_pod_checked if {
	job := object.union(deployment(object.remove(hardened_pod, ["securityContext"])), {"kind": "Job"})
	docs := array.concat(render(hardened_pod), [{"path": "values-test.yaml", "contents": job}])
	count(deny) == 0 with input as docs
}

test_render_without_deployment_fails if {
	some msg in deny with input as [{"path": "values-test.yaml", "contents": default_deny("shifter-platform")}]
	contains(msg, "contains no Deployment")
}
