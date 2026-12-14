# User acceptance and qualification

This landing page routes operators and contributors to current protocols and harnesses.
Live runs need authority for the target tenant and the workload.
Do not run them merely to verify documentation.

## Current how-to guides

- [QA protocols](../docs/qa/index.md): select the required behavior and evidence.
- [Range functional smoke](../docs/qa/range-functional-smoke.md): exercise an existing range without provisioning or destroying it.
- [Event capacity](../docs/ops/gcp-event-capacity.md): qualify the selected GCP shared-service profile.

## Harness reference and explanation

- [Range functional smoke implementation](range-functional-smoke/README.md): exact pass evidence, actor sources, safety, and targeted tests.
- [Event load harness](event-load-harness/README.md): traffic profiles, identity sources, metric adapters, and report limits.
- [Sample envelope report](event-load-harness/sample-envelope-report.md): illustrative values, not measured capacity evidence.
