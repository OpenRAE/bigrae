# ADR-006-R2: pod and container securityContext on every rendered Deployment.
#
# Each rule states the required condition and denies when that condition is
# not proven. An absent field, a wrong type, or a malformed level therefore
# fails closed. A negated function call gets its argument through object.get
# or a null default: an undefined argument makes the whole expression
# undefined, and the rule would then not deny.
package main

deployments contains [f.path, f.contents] if {
	some f in input
	f.contents.kind == "Deployment"
}

deployment_violation(path, doc, text) := sprintf("%s: Deployment %s: %s (ADR-006-R2)", [path, document_name(doc), text])

pod_security_context(pod) := sc if {
	sc := pod.securityContext
	is_object(sc)
} else := {}

container_security_context(container) := sc if {
	sc := container.securityContext
	is_object(sc)
} else := {}

# Kubernetes applies the pod-level value when the container does not set the field.
effective(sc, pod_sc, key) := value if {
	has_key(sc, key)
	value := sc[key]
} else := value if {
	value := pod_sc[key]
} else := null

positive_integer(value) if {
	is_number(value)
	value > 0
	regex.match(`^[0-9]+$`, json.marshal(value))
}

non_empty_array(value) if {
	is_array(value)
	count(value) > 0
}

present_non_mapping(obj, key) if {
	value := obj[key]
	value != null
	not is_object(value)
}

deny contains deployment_violation(path, doc, "spec.template.spec must be a mapping") if {
	some [path, doc] in deployments
	not is_object(object.get(doc, ["spec", "template", "spec"], null))
}

valid_pods contains [path, doc, pod] if {
	some [path, doc] in deployments
	pod := doc.spec.template.spec
	is_object(pod)
}

deny contains deployment_violation(path, doc, "spec.template.spec.securityContext must be a mapping") if {
	some [path, doc, pod] in valid_pods
	present_non_mapping(pod, "securityContext")
}

deny contains deployment_violation(path, doc, "pod-level securityContext.seccompProfile.type must be 'RuntimeDefault'") if {
	some [path, doc, pod] in valid_pods
	not pod_security_context(pod).seccompProfile.type == "RuntimeDefault"
}

deny contains deployment_violation(path, doc, "spec.template.spec.containers must be a non-empty list") if {
	some [path, doc, pod] in valid_pods
	not non_empty_array(object.get(pod, "containers", null))
}

deny contains deployment_violation(path, doc, "spec.template.spec.initContainers must be a list") if {
	some [path, doc, pod] in valid_pods
	value := pod.initContainers
	value != null
	not is_array(value)
}

container_roles := {"containers": "container", "initContainers": "initContainer"}

container_entries contains [path, doc, pod, role, entry] if {
	some [path, doc, pod] in valid_pods
	some key, role in container_roles
	entries := pod[key]
	is_array(entries)
	some entry in entries
}

deny contains deployment_violation(path, doc, sprintf("%s entry must be a mapping", [role])) if {
	some [path, doc, _, role, entry] in container_entries
	not is_object(entry)
}

# [path, doc, label, container securityContext, pod securityContext] for each container mapping.
containers contains [path, doc, label, container_security_context(entry), pod_security_context(pod)] if {
	some [path, doc, pod, role, entry] in container_entries
	is_object(entry)
	label := sprintf("%s %q", [role, object.get(entry, "name", "<unnamed>")])
}

deny contains deployment_violation(path, doc, sprintf("%s securityContext must be a mapping", [label])) if {
	some [path, doc, pod, role, entry] in container_entries
	is_object(entry)
	present_non_mapping(entry, "securityContext")
	label := sprintf("%s %q", [role, object.get(entry, "name", "<unnamed>")])
}

deny contains deployment_violation(path, doc, sprintf("%s must not set securityContext.privileged: true", [label])) if {
	some [path, doc, label, sc, _] in containers
	sc.privileged == true
}

deny contains deployment_violation(path, doc, sprintf("%s must set allowPrivilegeEscalation: false", [label])) if {
	some [path, doc, label, sc, _] in containers
	not sc.allowPrivilegeEscalation == false
}

deny contains deployment_violation(path, doc, sprintf("%s must set readOnlyRootFilesystem: true", [label])) if {
	some [path, doc, label, sc, _] in containers
	not sc.readOnlyRootFilesystem == true
}

deny contains deployment_violation(path, doc, sprintf("%s must drop ALL capabilities with capabilities.drop: [ALL]", [label])) if {
	some [path, doc, label, sc, _] in containers
	not sc.capabilities.drop == ["ALL"]
}

deny contains deployment_violation(path, doc, sprintf("%s must not set capabilities.add, which re-grants after drop ALL", [label])) if {
	some [path, doc, label, sc, _] in containers
	has_key(sc.capabilities, "add")
}

container_seccomp_allowed(profile) if profile == null

container_seccomp_allowed(profile) if {
	is_object(profile)
	object.get(profile, "type", null) == null
}

container_seccomp_allowed(profile) if profile.type == "RuntimeDefault"

deny contains deployment_violation(path, doc, sprintf("%s container-level seccompProfile.type must be 'RuntimeDefault' if set", [label])) if {
	some [path, doc, label, sc, _] in containers
	has_key(sc, "seccompProfile")
	not container_seccomp_allowed(sc.seccompProfile)
}

deny contains deployment_violation(path, doc, sprintf("%s must set runAsNonRoot: true (directly or via pod-level securityContext)", [label])) if {
	some [path, doc, label, sc, pod_sc] in containers
	not effective(sc, pod_sc, "runAsNonRoot") == true
}

deny contains deployment_violation(path, doc, sprintf("%s %s must be a positive integer (directly or via pod-level securityContext)", [label, key])) if {
	some [path, doc, label, sc, pod_sc] in containers
	some key in ["runAsUser", "runAsGroup"]
	not positive_integer(effective(sc, pod_sc, key))
}
