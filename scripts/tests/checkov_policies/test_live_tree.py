"""The Shifter Checkov policies on the repository's own Terraform.

The Checkov CI scan fails on a failed policy. This test also proves that each
policy reaches its subject: a policy that a moved file or a renamed resource
puts out of scope gives no result, and so no failure.
"""

from __future__ import annotations

import unittest

from ._harness import REPO_ROOT, scan_tree
from .test_registry import EXPECTED_IDS

TREES = ("platform/terraform", "shifter/engine/provisioner/terraform")

# The policies with no subject in the tree today, with the reason.
NO_LIVE_SUBJECT = {
    # The provisioner IAM module declares no aws_iam_role. The rule stays for
    # a role that the module adds later.
    "CKV_SHIFTER_60": "platform/terraform/modules/provisioner-iam declares no aws_iam_role",
}


class LiveTreeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ids = tuple(sorted(EXPECTED_IDS))
        cls.results = [result for tree in TREES for result in scan_tree(REPO_ROOT / tree, ids)]

    def test_no_policy_fails(self) -> None:
        failures = [(r.check_id, r.resource, r.file, r.details) for r in self.results if not r.passed]
        self.assertEqual(failures, [])

    def test_each_policy_passes_on_a_subject(self) -> None:
        passed = {result.check_id for result in self.results if result.passed}
        self.assertEqual(sorted(EXPECTED_IDS - passed - NO_LIVE_SUBJECT.keys()), [])


if __name__ == "__main__":
    unittest.main()
