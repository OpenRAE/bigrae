# On-premises messaging services reference

This reference summarizes the P06 implementation delivered for [issue #3098](https://github.com/OpenRAE/bigrae/issues/3098).
See the [architecture explanation](../../architecture/on-prem-messaging.md) for topology and security design.

## Modules

- `shifter/installation/settings_onprem.py`: closed Pydantic models `MessagingSettings`, `RabbitmqSettings`, `RabbitmqQueueDuty`, and `RedisSettings`.
- `shifter/installation/onprem_release.py`: `MessagingArtifacts` pinned archives and configuration on `OnpremReleaseManifest`.
- `scripts/bootstrap/onprem_state.py`: value-free `MessagingCustodyState` (`messaging-state.json`) and `_rebind_messaging_predecessor`.
- `scripts/bootstrap/onprem_artifacts.py`: `stage_messaging_artifacts` SHA-256 verification.
- `scripts/bootstrap/onprem_messaging_config.py`: TLS-only config renderers, URI-safe secret generator, and one-time `0600` credential custody.
- `scripts/bootstrap/onprem_messaging_kube.py`: `restricted` Pod Security manifests, anti-affinity, PDB (`minAvailable: 2`), and default-deny NetworkPolicies.
- `scripts/bootstrap/onprem_messaging_probes.py`: probe contracts for quorum placement, confirmed/mandatory publish, DLQ bounds, auth denials, and Redis DB 0/1 isolation.
- `scripts/bootstrap/onprem_messaging.py`: `run_messaging` orchestrator gated through `cli.py`, `deploy.py`, and `verified-deploy.sh`.

## Verification commands

```bash
uv run --directory shifter/shifter_platform pytest \
  ../installation/tests/test_onprem_messaging.py \
  ../../scripts/bootstrap/tests/test_onprem_messaging.py \
  ../../scripts/bootstrap/tests/test_onprem_messaging_kube.py \
  ../../scripts/bootstrap/tests/test_onprem_messaging_probes.py -v
python3 scripts/adr_guard/adr_guard.py --all --level ci
```
