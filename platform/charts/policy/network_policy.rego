# ADR-006-R3: NetworkPolicy coverage of every Shifter namespace in one render.
package main

# The one public-egress exception (#2090): a designated credential-less
# CONNECT egress proxy may reach public HTTPS only through its own boundary
# policy. The IANA special-purpose IPv4 blocks below are deny-list data, not
# addresses that any code reaches.
designated_egress_proxies := {"content-egress", "model-provider-egress"}

required_public_egress_except := {
	"0.0.0.0/8",
	"10.0.0.0/8", # NOSONAR - RFC 1918 private range that the policy must exclude.
	"100.64.0.0/10", # NOSONAR - RFC 6598 shared range that the policy must exclude.
	"127.0.0.0/8",
	"169.254.0.0/16", # NOSONAR - RFC 3927 link-local range that the policy must exclude.
	"172.16.0.0/12", # NOSONAR - RFC 1918 private range that the policy must exclude.
	"192.168.0.0/16", # NOSONAR - RFC 1918 private range that the policy must exclude.
	"224.0.0.0/4", # NOSONAR - RFC 5771 multicast range that the policy must exclude.
	"240.0.0.0/4", # NOSONAR - RFC 1112 reserved range that the policy must exclude.
}

broad_cidrs := {"0.0.0.0/0", "::/0"}

component_label := "app.kubernetes.io/component"

shifter_namespace(name) if {
	is_string(name)
	startswith(name, "shifter-")
}

# Every Shifter namespace that a render declares or places an object in.
shifter_namespaces(path) := {name |
	some doc in profile_documents(path)
	some name in namespace_names(doc)
	shifter_namespace(name)
}

namespace_names(doc) := {doc.metadata.name | doc.kind == "Namespace"} | {doc.metadata.namespace | doc.metadata.namespace}

shifter_network_policies contains [path, doc, namespace] if {
	some path in rendered_paths
	some doc in profile_documents(path)
	doc.kind == "NetworkPolicy"
	namespace := doc.metadata.namespace
	shifter_namespace(namespace)
}

is_default_deny(doc) if {
	policy_types := doc.spec.policyTypes
	is_array(policy_types)
	{"Ingress", "Egress"} - {t | some t in policy_types} == set()
	doc.spec.podSelector == {}
	object.get(doc.spec, "ingress", []) == []
	object.get(doc.spec, "egress", []) == []
}

default_deny_namespaces(path) := {namespace |
	some [policy_path, doc, namespace] in shifter_network_policies
	policy_path == path
	is_default_deny(doc)
}

deny contains msg if {
	some path in rendered_paths
	some namespace in (shifter_namespaces(path) - default_deny_namespaces(path))
	msg := sprintf("%s: namespace %s lacks a default-deny NetworkPolicy covering both ingress and egress (ADR-006-R3)", [path, namespace])
}

# [path, policy, namespace, egress rule index, rule, destination] for each egress destination.
egress_destinations contains [path, doc, namespace, index, rule, destination] if {
	some [path, doc, namespace] in shifter_network_policies
	some index, rule in doc.spec.egress
	is_array(doc.spec.egress)
	some destination in rule.to
	is_array(rule.to)
}

selected_component(spec) := component if {
	selector := spec.podSelector
	object.keys(selector) == {"matchLabels"}
	object.keys(selector.matchLabels) == {component_label}
	component := selector.matchLabels[component_label]
}

pod_peer_rule(rule) if {
	peers := rule.from
	non_empty_array(peers)
	every peer in peers {
		is_object(peer)
		object.keys(peer) == {"podSelector"}
		names_components(peer.podSelector)
	}
}

# An empty pod selector matches every pod in the namespace. A proxy peer must
# name its client components with an exact label or an `In` requirement.
names_components(selector) if {
	name := selector.matchLabels[component_label]
	is_string(name)
	name != ""
}

names_components(selector) if {
	some requirement in selector.matchExpressions
	requirement.key == component_label
	requirement.operator == "In"
	non_empty_array(requirement.values)
}

ingress_only_from_pods(spec) if {
	"Ingress" in spec.policyTypes
	is_array(spec.policyTypes)
	is_array(spec.ingress)
	every rule in spec.ingress {
		pod_peer_rule(rule)
	}
}

designated_public_rule(spec, rule, destination) if {
	selected_component(spec) in designated_egress_proxies
	ingress_only_from_pods(spec)
	rule.ports == [{"protocol": "TCP", "port": 443}]
	excluded := destination.ipBlock.except
	is_array(excluded)
	required_public_egress_except - {x | some x in excluded} == set()
}

# Kubernetes reads an egress rule with no `to` list, or an empty one, as a
# rule that allows every destination.
open_egress_rule(rule) if not is_object(rule)

open_egress_rule(rule) if {
	is_object(rule)
	not non_empty_array(object.get(rule, "to", null))
}

deny contains msg if {
	some [path, doc, namespace] in shifter_network_policies
	is_array(doc.spec.egress)
	some index, rule in doc.spec.egress
	open_egress_rule(rule)
	msg := sprintf(
		"%s: NetworkPolicy %s/%s egress rule %d has no destination list and allows every destination; ADR-006-R3 requires explicit service ranges",
		[path, namespace, document_name(doc), index],
	)
}

deny contains msg if {
	some [path, doc, namespace, index, rule, destination] in egress_destinations
	cidr := destination.ipBlock.cidr
	cidr in broad_cidrs
	not allowed_broad_egress(doc.spec, rule, destination, cidr)
	msg := sprintf(
		"%s: NetworkPolicy %s/%s egress rule %d allows broad CIDR %s; ADR-006-R3 requires explicit service ranges",
		[path, namespace, document_name(doc), index, cidr],
	)
}

allowed_broad_egress(spec, rule, destination, cidr) if {
	cidr == "0.0.0.0/0"
	designated_public_rule(spec, rule, destination)
}
