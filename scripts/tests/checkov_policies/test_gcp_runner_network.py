"""GCP runner network isolation policies (CKV_SHIFTER_10 to CKV_SHIFTER_12; ADR-008, #1546)."""

from __future__ import annotations

import unittest

from ._harness import evaluated, reasons

MODULE = "platform/terraform/gcp/modules/github-runner-network/main.tf"
OUTPUTS = "platform/terraform/gcp/modules/github-runner-network/outputs.tf"
ROOT = "platform/terraform/gcp/global/github-runner/main.tf"
IDS = ("CKV_SHIFTER_10", "CKV_SHIFTER_11", "CKV_SHIFTER_12")

# A compliant runner network module: a dedicated custom-mode VPC (never the
# default network) and SSH ingress scoped to Google's IAP relay range only.
GUARDED = """
resource "google_compute_network" "runner" {
  name                    = "shifter-gcp-runner"
  auto_create_subnetworks = false
}

resource "google_compute_firewall" "runner_iap_ssh" {
  name      = "shifter-gcp-runner-iap-ssh"
  network   = google_compute_network.runner.id
  direction = "INGRESS"

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  source_ranges           = ["35.235.240.0/20"]
  target_service_accounts = [var.runner_service_account_email]
}

resource "google_compute_firewall" "runner_egress" {
  name               = "shifter-gcp-runner-egress"
  network            = google_compute_network.runner.id
  direction          = "EGRESS"
  destination_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "all"
  }
}
"""

NO_CUSTOM_NETWORK = """
resource "google_compute_firewall" "runner_iap_ssh" {
  network       = "default"
  source_ranges = ["35.235.240.0/20"]
}
"""

AUTO_CREATE_SUBNETWORKS = """
resource "google_compute_network" "runner" {
  name = "shifter-gcp-runner"
}

resource "google_compute_firewall" "runner_iap_ssh" {
  source_ranges = ["35.235.240.0/20"]
}
"""

NO_IAP_RANGE = """
resource "google_compute_network" "runner" {
  auto_create_subnetworks = false
}

resource "google_compute_firewall" "runner_ssh" {
  source_ranges = ["10.0.0.0/8"]
}
"""

WORLD_OPEN_SSH = """
resource "google_compute_network" "runner" {
  auto_create_subnetworks = false
}

resource "google_compute_firewall" "runner_ssh" {
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
  source_ranges = ["35.235.240.0/20", "0.0.0.0/0"]
}
"""

SUBNET = """
resource "google_compute_subnetwork" "runner" {
  name    = "shifter-gcp-runner"
  network = google_compute_network.runner.id
}
"""

OUTPUT = """
output "subnet_self_link" {
  value = google_compute_subnetwork.runner.self_link
}
"""

ROOT_SOURCE = """
module "runner_network" {
  source = "../../modules/github-runner-network"
}

resource "google_compute_instance" "runner" {
  name = "runner"

  network_interface {
    subnetwork = module.runner_network.subnet_self_link
  }
}
"""

DENY_ALL = """
resource "google_compute_firewall" "runner_deny_ingress_all" {
  name          = "shifter-gcp-runner-deny-ingress-all"
  network       = google_compute_network.runner.id
  direction     = "INGRESS"
  priority      = 65000
  source_ranges = ["0.0.0.0/0"]

  deny {
    protocol = "all"
  }
}
"""


def _reasons(text: str) -> list[str]:
    return reasons({MODULE: text, OUTPUTS: OUTPUT}, *IDS)


class GcpRunnerNetworkPolicyTest(unittest.TestCase):
    def test_compliant_module_has_no_violations(self) -> None:
        results = evaluated({MODULE: GUARDED + SUBNET, OUTPUTS: OUTPUT, ROOT: ROOT_SOURCE}, *IDS)
        self.assertTrue(all(result.passed for result in results))
        self.assertEqual({result.check_id for result in results}, set(IDS))

    def test_default_network_is_rejected(self) -> None:
        found = _reasons(NO_CUSTOM_NETWORK)
        self.assertIn(
            "runner network module must declare exactly one network, google_compute_network.runner (ADR-008, #1546)",
            found,
        )

    def test_auto_create_subnetworks_is_rejected(self) -> None:
        self.assertTrue(any("auto_create_subnetworks" in reason for reason in _reasons(AUTO_CREATE_SUBNETWORKS)))

    def test_missing_iap_range_is_rejected(self) -> None:
        self.assertTrue(any("35.235.240.0/20" in reason for reason in _reasons(NO_IAP_RANGE)))

    def test_iap_range_in_a_comment_is_rejected(self) -> None:
        text = "# 35.235.240.0/20\n" + NO_IAP_RANGE
        self.assertTrue(any("35.235.240.0/20" in reason for reason in _reasons(text)))

    def test_iap_range_in_a_local_is_accepted(self) -> None:
        text = GUARDED.replace('["35.235.240.0/20"]', "[local.iap]") + '\nlocals {\n  iap = "35.235.240.0/20"\n}\n'
        self.assertEqual(_reasons(text), [])

    def test_world_open_ingress_is_rejected(self) -> None:
        self.assertTrue(any("0.0.0.0/0" in reason for reason in _reasons(WORLD_OPEN_SSH)))

    def test_world_open_ingress_through_a_local_is_rejected(self) -> None:
        text = WORLD_OPEN_SSH.replace('"0.0.0.0/0"', "local.world") + '\nlocals {\n  world = "0.0.0.0/0"\n}\n'
        self.assertTrue(any("0.0.0.0/0" in reason for reason in _reasons(text)))

    def test_deny_all_ingress_default_is_allowed(self) -> None:
        # A fail-closed default-deny ingress rule legitimately uses 0.0.0.0/0 in
        # source_ranges with a `deny` clause; it must NOT be flagged as world-open.
        self.assertEqual(_reasons(GUARDED + DENY_ALL), [])

    def test_decoy_network_does_not_cover_a_default_network_firewall(self) -> None:
        found = _reasons(GUARDED.replace("network   = google_compute_network.runner.id", 'network   = "default"', 1))
        self.assertTrue(any("runner_iap_ssh must attach to google_compute_network.runner" in r for r in found), found)

    def test_second_network_is_rejected(self) -> None:
        extra = '\nresource "google_compute_network" "other" {\n  auto_create_subnetworks = false\n}\n'
        self.assertTrue(any("exactly one network" in reason for reason in _reasons(GUARDED + extra)))

    def test_ssh_rule_must_admit_only_the_iap_range(self) -> None:
        for ranges in ('["35.235.240.0/20", "10.0.0.0/8"]', '["10.0.0.0/8"]', "[local.unused]"):
            with self.subTest(ranges=ranges):
                text = GUARDED.replace('["35.235.240.0/20"]', ranges) + '\nlocals {\n  iap = "35.235.240.0/20"\n}\n'
                found = _reasons(text)
                self.assertTrue(any("must admit ingress only from the IAP range" in r for r in found), found)

    def test_ssh_rule_must_not_admit_other_sources_or_ports(self) -> None:
        cases = {
            "source tags": GUARDED.replace(
                "  target_service_accounts", '  source_tags = ["any"]\n  target_service_accounts'
            ),
            "extra port": GUARDED.replace('ports    = ["22"]', 'ports    = ["22", "3389"]', 1),
            "no target": GUARDED.replace("  target_service_accounts = [var.runner_service_account_email]\n", ""),
        }
        for label, text in cases.items():
            with self.subTest(label=label):
                self.assertTrue(_reasons(text), label)

    def test_second_ingress_allow_rule_is_rejected(self) -> None:
        extra = """
resource "google_compute_firewall" "internal" {
  network       = google_compute_network.runner.id
  source_ranges = ["10.0.0.0/8"]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}
"""
        found = _reasons(GUARDED + extra)
        self.assertTrue(any("google_compute_firewall.internal must admit ingress only" in r for r in found), found)

    def test_module_output_must_be_the_runner_subnet(self) -> None:
        output = OUTPUT.replace("google_compute_subnetwork.runner.self_link", "var.other_subnet")
        found = reasons({MODULE: GUARDED + SUBNET, OUTPUTS: output}, *IDS)
        self.assertTrue(any("output subnet_self_link" in reason for reason in found), found)

    def test_runner_instance_must_use_the_module_subnet(self) -> None:
        for text in (
            ROOT_SOURCE.replace("module.runner_network.subnet_self_link", '"default"'),
            ROOT_SOURCE.replace("subnetwork = module.runner_network.subnet_self_link", 'network = "default"'),
            ROOT_SOURCE.replace('"../../modules/github-runner-network"', '"./decoy"'),
        ):
            with self.subTest(text=text):
                found = reasons({ROOT: text}, "CKV_SHIFTER_10")
                self.assertTrue(found, text)

    def test_ingress_in_a_sibling_file_is_in_scope(self) -> None:
        sibling = "platform/terraform/gcp/modules/github-runner-network/firewall.tf"
        cases = {
            "internal": ('["10.0.0.0/8"]', "google_compute_firewall.internal must admit ingress only"),
            "world": ('["0.0.0.0/0"]', "must not ALLOW ingress from 0.0.0.0/0"),
        }
        for label, (ranges, reason) in cases.items():
            with self.subTest(label=label):
                extra = f"""
resource "google_compute_firewall" "internal" {{
  network       = google_compute_network.runner.id
  source_ranges = {ranges}

  allow {{
    protocol = "tcp"
    ports    = ["22"]
  }}
}}
"""
                found = reasons({MODULE: GUARDED + SUBNET, OUTPUTS: OUTPUT, sibling: extra}, *IDS)
                self.assertTrue(any(reason in item for item in found), found)

    def test_other_modules_are_not_in_scope(self) -> None:
        self.assertEqual(evaluated({"platform/terraform/gcp/modules/other/main.tf": WORLD_OPEN_SSH}, *IDS), [])


if __name__ == "__main__":
    unittest.main()
