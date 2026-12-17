# Tests for the ADR-006-R3 rules in network_policy.rego.
# Run them with: conftest verify --policy platform/charts/policy
package main

namespace_doc(name) := {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}}

proxy_policy(overrides) := object.union(
	{
		"apiVersion": "networking.k8s.io/v1",
		"kind": "NetworkPolicy",
		"metadata": {"name": "proxy-boundary", "namespace": "shifter-platform"},
		"spec": {
			"podSelector": {"matchLabels": {"app.kubernetes.io/component": "content-egress"}},
			"policyTypes": ["Ingress", "Egress"],
			"ingress": [{
				"from": [{"podSelector": {"matchLabels": {"app.kubernetes.io/component": "portal"}}}],
				"ports": [{"protocol": "TCP", "port": 3128}],
			}],
			"egress": [{
				"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": exact_except}}],
				"ports": [{"protocol": "TCP", "port": 443}],
			}],
		},
	},
	overrides,
)

exact_except := [
	"0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
	"172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
]

# A render with one hardened Deployment, so only the policies under test can fail.
network_render(docs) := array.concat(
	[{"path": "values-test.yaml", "contents": deployment(hardened_pod)}],
	[{"path": "values-test.yaml", "contents": doc} | some doc in docs],
)

covered := [
	namespace_doc("shifter-platform"),
	namespace_doc("shifter-jobs"),
	default_deny("shifter-platform"),
	default_deny("shifter-jobs"),
]

network_denied_with(docs, fragment) if {
	some msg in deny with input as network_render(docs)
	contains(msg, fragment)
}

proxy_spec(changes) := object.union(proxy_policy({}).spec, changes)

test_default_deny_coverage_passes if {
	count(deny) == 0 with input as network_render(covered)
}

test_declared_namespace_without_default_deny_fails if {
	network_denied_with(array.concat(covered, [namespace_doc("shifter-extra")]), "namespace shifter-extra lacks a default-deny NetworkPolicy")
}

test_referenced_namespace_without_default_deny_fails if {
	config := {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "c", "namespace": "shifter-other"}}
	network_denied_with(array.concat(covered, [config]), "namespace shifter-other lacks a default-deny NetworkPolicy")
}

test_non_shifter_namespace_is_out_of_scope if {
	count(deny) == 0 with input as network_render(array.concat(covered, [namespace_doc("kube-system")]))
}

test_default_deny_missing_egress_type_fails if {
	partial := object.union(default_deny("shifter-jobs"), {"spec": {"podSelector": {}, "policyTypes": ["Ingress"]}})
	network_denied_with([namespace_doc("shifter-platform"), namespace_doc("shifter-jobs"), default_deny("shifter-platform"), partial], "namespace shifter-jobs lacks")
}

test_default_deny_with_selector_fails if {
	partial := object.union(default_deny("shifter-jobs"), {"spec": {"podSelector": {"matchLabels": {"a": "b"}}, "policyTypes": ["Ingress", "Egress"]}})
	network_denied_with([namespace_doc("shifter-platform"), namespace_doc("shifter-jobs"), default_deny("shifter-platform"), partial], "namespace shifter-jobs lacks")
}

test_default_deny_with_allow_rule_fails if {
	partial := object.union(default_deny("shifter-jobs"), {"spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"], "egress": [{}]}})
	network_denied_with([namespace_doc("shifter-platform"), namespace_doc("shifter-jobs"), default_deny("shifter-platform"), partial], "namespace shifter-jobs lacks")
}

test_profiles_are_evaluated_independently if {
	other_profile := [{"path": "values-other.yaml", "contents": default_deny("shifter-extra")}]
	docs := array.concat(network_render(array.concat(covered, [namespace_doc("shifter-extra")])), other_profile)
	some msg in deny with input as docs
	contains(msg, "values-test.yaml: namespace shifter-extra lacks")
}

test_broad_ipv4_egress_fails if {
	policy := proxy_policy({"spec": proxy_spec({"podSelector": {"matchLabels": {"app.kubernetes.io/component": "portal"}}})})
	network_denied_with(array.concat(covered, [policy]), "allows broad CIDR 0.0.0.0/0")
}

test_broad_ipv6_egress_fails_even_for_a_proxy if {
	policy := proxy_policy({"spec": proxy_spec({"egress": [{
		"to": [{"ipBlock": {"cidr": "::/0", "except": exact_except}}],
		"ports": [{"protocol": "TCP", "port": 443}],
	}]})})
	network_denied_with(array.concat(covered, [policy]), "allows broad CIDR ::/0")
}

test_designated_proxy_boundaries_pass if {
	count(deny) == 0 with input as network_render(array.concat(covered, [proxy_policy({})]))
	model := proxy_policy({"spec": proxy_spec({"podSelector": {"matchLabels": {"app.kubernetes.io/component": "model-provider-egress"}}})})
	count(deny) == 0 with input as network_render(array.concat(covered, [model]))
}

weakened_proxies := {
	"undesignated component": proxy_spec({"podSelector": {"matchLabels": {"app.kubernetes.io/component": "portal"}}}),
	"extra selector label": proxy_spec({"podSelector": {"matchLabels": {"app.kubernetes.io/component": "content-egress", "x": "y"}}}),
	"expression selector": proxy_spec({"podSelector": {
		"matchLabels": {"app.kubernetes.io/component": "content-egress"},
		"matchExpressions": [],
	}}),
	"private range reachable": proxy_spec({"egress": [{
		"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": [x | some x in exact_except; x != "169.254.0.0/16"]}}],
		"ports": [{"protocol": "TCP", "port": 443}],
	}]}),
	"port other than 443": proxy_spec({"egress": [{
		"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": exact_except}}],
		"ports": [{"protocol": "TCP", "port": 80}],
	}]}),
	"any port": proxy_spec({"egress": [{
		"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": exact_except}}],
		"ports": [],
	}]}),
	"ingress from an address range": proxy_spec({"ingress": [{"from": [{"ipBlock": {"cidr": "10.0.0.0/8"}}]}]}),
	"ingress from no named peer": proxy_spec({"ingress": [{"from": []}]}),
	"ingress from every pod": proxy_spec({"ingress": [{"from": [{"podSelector": {}}]}]}),
	"ingress from unnamed components": proxy_spec({"ingress": [{"from": [{"podSelector": {"matchExpressions": [{
		"key": "app.kubernetes.io/component",
		"operator": "NotIn",
		"values": ["guacd"],
	}]}}]}]}),
	"ingress from any component": proxy_spec({"ingress": [{"from": [{"podSelector": {"matchExpressions": [{
		"key": "app.kubernetes.io/component",
		"operator": "Exists",
	}]}}]}]}),
	"ingress from an unrelated label": proxy_spec({"ingress": [{"from": [{"podSelector": {"matchLabels": {"tier": "web"}}}]}]}),
	"ingress not restricted": proxy_spec({"policyTypes": ["Egress"]}),
}

test_weakened_proxy_boundaries_fail if {
	every _, spec in weakened_proxies {
		network_denied_with(array.concat(covered, [proxy_policy({"spec": spec})]), "allows broad CIDR 0.0.0.0/0")
	}
}

test_proxy_ingress_named_by_in_expression_passes if {
	policy := proxy_policy({"spec": proxy_spec({"ingress": [{
		"from": [{"podSelector": {"matchExpressions": [{
			"key": "app.kubernetes.io/component",
			"operator": "In",
			"values": ["portal", "ctf-scheduler"],
		}]}}],
		"ports": [{"protocol": "TCP", "port": 3128}],
	}]})})
	count(deny) == 0 with input as network_render(array.concat(covered, [policy]))
}

app_policy(egress) := {
	"apiVersion": "networking.k8s.io/v1",
	"kind": "NetworkPolicy",
	"metadata": {"name": "portal-egress", "namespace": "shifter-platform"},
	"spec": {
		"podSelector": {"matchLabels": {"app.kubernetes.io/component": "portal"}},
		"policyTypes": ["Egress"],
		"egress": egress,
	},
}

test_egress_to_explicit_range_passes if {
	policy := app_policy([{"to": [{"ipBlock": {"cidr": "10.20.0.0/16"}}], "ports": [{"protocol": "TCP", "port": 5432}]}])
	count(deny) == 0 with input as network_render(array.concat(covered, [policy]))
}

test_egress_rule_without_destinations_fails if {
	every egress in [
		[{}],
		[{"ports": [{"protocol": "TCP", "port": 443}]}],
		[{"to": [], "ports": [{"protocol": "TCP", "port": 443}]}],
		["not-a-rule"],
	] {
		network_denied_with(array.concat(covered, [app_policy(egress)]), "egress rule 0 has no destination list")
	}
}
