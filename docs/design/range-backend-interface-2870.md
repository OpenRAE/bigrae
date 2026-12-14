# Range backend interface, issue #2870

Status: implementation design. Date: 2026-12-13.
The [preflight](../architecture/range-backend-interface-preflight-2870.md) records the binding constraints.
This design adds no ADR rule, wire field, dependency, or supported backend.

Paths are relative to `shifter/engine/provisioner/`, unless they start with `shifter/shifter_platform/`.

## Components

| Component | Responsibility |
| --- | --- |
| `realization/range/ops.py` | Generation fence, input read, lifecycle results, completion evidence, and failure classification. It has no backend name and no provider import. |
| `realization/range/backend.py` | `select_range_backend`. It is the composition root that maps a backend slug to its implementation. |
| `realization/backend_interface.py` | The `RangeBackend` and `ActivatedRange` protocols, the `ProvisionedRange` value, `UnsupportedRangeBackend`, `require_live_fire_binding`, and `refuse_unimplemented`. Each backend class subclasses `RangeBackend`, so mypy checks its methods. The backends import this module, not `realization.range` (#2868). |
| `realization/range/contract.py` | Failure classification and the neutral `vpn_access` result fragment. |
| `realization/gcp/range_backend.py` | `GceRangeBackend`: placement, configuration, subnet allocation, OpenVPN, registered projects, apply, destroy, inventory, activation, and worker observation. |
| `realization/ec2/range_backend.py` | `Ec2RangeBackend`: the existing EC2 runtime functions behind the same protocol. |
| `realization/backend_interface.py::UnsupportedRangeBackend` | The refusal for a missing or unregistered slug. It never realizes a range. |
| `realization/guest/verification.py` | `verify_realized_guests`: the one ordered guest verification sequence. |
| `realization/gcp/secret_ops.py` | The GCP Secret Manager bindings for account and directory credentials. |
| `realization/errors.py` | `RaesRealizationError`, with one class identity for every backend. |
| `shifter/shifter_platform/shared/contracts/native_cloud_plan.py` | Provider-neutral readers for native cloud declarations in a plan. |

`gcp/project` keeps registered-project lowering. `realization/gcp/cloud_projects.py` and `realization/gcp/worker_observation.py` replace `realization/range/cloud.py` and `realization/range/worker_observation.py`.

## Interface

```mermaid
classDiagram
    class RangeBackend {
        <<Protocol>>
        admit_provision(operation_input)
        provision(run, effective_run, plugin_plans) ProvisionedRange
        compensate_failed_provision(run, prepared)
        destroy(run, effective_run) cleanup_inventory
        activate(activation_run) ActivatedRange
    }
    class ProvisionedRange {
        result
        worker_observations
        cloud_completion
    }
    RangeBackend <|.. GceRangeBackend
    RangeBackend <|.. Ec2RangeBackend
    RangeBackend <|.. UnsupportedRangeBackend
    RangeBackend --> ProvisionedRange
```

`select_range_backend` reads `range_backend` from the validated operation input one time for each operation.
It returns a new instance, because GCE compensation uses state from the same provision.
A mapping holds one factory for each implemented slug: `ec2` and `gce`.
The composition root imports every provider package at module level (#2868).
The registration and purpose policy stay in `shared.contracts.range_instantiation_policy.RANGE_BACKENDS` (ADR-039-R7).

The neutral `require_live_fire_binding` in `realization/backend_interface.py` replaces `_require_gce_live_fire_binding`.
It checks the binding, then the purpose, then the registered admission, then the implementation set.
For the slugs `None`, `gce`, `gdc`, and `ec2`, it returns the same `CloudError` codes as before.
The GCE backend and the worker trial call it through `require_gce_live_fire_binding`, with the implementation set `{"gce"}`.
A backend refuses an operation that it does not implement through `refuse_unimplemented`, with the same codes.

Registered-project preparation is GCP lowering.
EC2 and the unsupported backend keep the current refusal.
The composition root gives them the GCP `prepare_cloud_plan`, which refuses native cloud work for a backend other than GCE.
The EC2 package does not import a GCP module.

## Shared verification sequence

`verify_realized_guests` runs these steps in this order:

1. Realize the directory topology. Record the domain accounts.
2. Deliver the source-backed content and the features. Record their addresses.
3. Run the admitted runtime plugin.
4. Verify preconfigured-host readiness. Observe the participant SSH host keys.
5. Verify the bootstrap composition.
6. Observe and validate the operating systems.
7. Get the substrate observations from the provider callback.
8. Call `snapshot_resources` with all verified addresses.

The GCE apply, the GCE warm activation, and the EC2 apply use this function.
Activation supplies verify-only content delivery and no runtime plugin.
Each provider calls the function inside its current compensation boundary.

## Data flow

```mermaid
flowchart LR
    subgraph Engine[Engine trust zone]
        IN[(Immutable operation input)]
        RES[(Operation results)]
    end
    subgraph Prov[Provisioner job]
        OPS[ops.py lifecycle]
        SEL[select_range_backend]
        BE[GCE or EC2 backend]
        VER[verify_realized_guests]
    end
    subgraph Provider[Provider trust zone]
        API[Cloud APIs]
        SEC[(Secret store)]
        VM[Range guests]
    end
    IN -- input and backend slug --> OPS
    OPS -- operation input --> SEL
    SEL -- backend instance --> OPS
    OPS -- run and plugin plans --> BE
    BE -- create, read, delete --> API
    BE -- credential operations --> SEC
    BE -- guest outputs --> VER
    VER -- SSH commands and readback --> VM
    BE -- ProvisionedRange or inventory --> OPS
    OPS -- bounded result --> RES
```

The data flows, stores, and trust boundaries do not change.
The new interface is a process-local call. It is not a trust boundary.

## Security

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Backend binding | A missing or unregistered slug realizes on GCE by default. | `UnsupportedRangeBackend` refuses with the current codes. | Range-ops tests for `None` and `gdc`. |
| Guest credentials | The EC2 path or a neutral module uses GCP secrets by default. | Credential realizers require explicit secret operations. Only GCE binds GCP defaults. | Boundary test and credential tests. |
| Completion evidence | A provider skips a verification step. | One verification function, with fixed order. | `tests/test_guest_verification.py` and the EC2 apply order test. |
| Result diagnostics | A raw provider message goes into a result. | `_classify_failure` does not change. The class identity of `RaesRealizationError` stays one. | Classification tests. |
| Subnet reservations | Compensation releases an occupied CIDR. | GCE compensation keeps the current absence proof before release. | Release-order tests. |

The EC2 failed-provision path no longer calls the GCP OpenVPN cleanup. The EC2 backend creates no OpenVPN profile, so that call had nothing to delete.
This is the one change to the preflight's EC2 compensation constraint. The EC2 refusal itself and its timing do not change.

A failed append of the destroy result reports a terminal failure for every backend. The EC2 and no-effect destroy paths already did this.

## Architecture as code

`tests/test_range_backend_boundaries.py` parses the source of the neutral provisioner packages.
It fails when a module in `realization/range`, `realization/guest`, `realization/plan`, `realization/ec2`, or `runtime_plugin` imports a GCP-named module.
It also checks `realization/errors.py`, `realization/backend_interface.py`, and `realization/members.py`.
The composition root `realization/range/backend.py` is the one exception.
It also fails when `realization/range/ops.py` contains a backend name or reads `range_backend`.
No ADR change is necessary: ADR-039-R7 already forbids provider branches in domain workflows.
