# Platform model factories: design (#2876)

Status: implementation design. Date: 2026-12-16.

This design records the decisions for issue #2876.
The [preflight note](./platform-model-factories-preflight-2876.md) holds the boundary analysis.
Paths are relative to `shifter/shifter_platform/`.

## Baseline

The platform tests had 60 `user` fixture definitions and 7 `other_user` fixture definitions.
`tests/ctf/conftest.py` had six hand-written builders, for example `make_ctf_event`.
The models that the tests create most are the user, CTF participant, Engine range, CTF challenge, and CTF event.

## Decision

The tests use [factory_boy](https://factoryboy.readthedocs.io/en/stable/orms.html) `DjangoModelFactory` classes.
The library is the standard Django test-data tool.
It supplies sequences, related-object factories, and `create` and `build` strategies.
The six CTF builders become factories, because the library replaces their custom code.
The library is a development dependency of the platform package only.

## Components

| Component | Responsibility |
| --- | --- |
| `tests/factories/users.py` | `UserFactory`. Its `_create` hook calls the user manager's `create_user`. |
| `tests/factories/ctf.py` | Factories for the CTF event, challenge, participant, team, bracket, and scheduled task. `individual_event_scope` for a direct-account event scope. |
| `tests/factories/engine.py` | `EngineRangeFactory` for the Engine range. |
| `tests/conftest.py` | The shared `user` and `other_user` fixtures. Each returns a new `UserFactory` user. |

Each factory declares only the values that a valid row needs.
A caller supplies the values that the test examines.
A related factory uses the parent that the caller supplies, and it does not make a second graph.
A caller that needs no related row gives `None`, for example `user=None` for a participant without an account.

### Factory contracts

| Factory | Defaults | Related objects |
| --- | --- | --- |
| `UserFactory` | Unique synthetic username. The email is the username. No usable password. | None |
| `CTFEventFactory` | Registration status. A start time one day ahead and an end time eight hours after the start. | `created_by` is a new user. |
| `CTFChallengeFactory` | Web category, `easy` difficulty value, 100 points. | `event` is a new event. |
| `CTFParticipantFactory` | Active status. The email is the user's email. | `event` and `user` are new rows. |
| `CTFTeamFactory` | Unique name. The model `save()` makes the invite code. | `event` is a new team-mode event. |
| `CTFBracketFactory` | Unique name. | `event` is a new event. |
| `CTFScheduledTaskFactory` | Pending range spin-up task one hour ahead. | `event` is a new event. |
| `EngineRangeFactory` | Legacy workspace scope, workspace 1. | `user` is a new user. |

The CTF event factory sets no tenancy scope.
A caller outside `tests/ctf/` supplies the scope with `individual_event_scope`.

## Fixture consolidation

The shared `user` fixture gives an active user without staff status, policy grants, workspace, provider settings, or session.
A module that needs more uses a fixture with a different name.

| Old local `user` behavior | New fixture |
| --- | --- |
| Staff status | `staff_user`, local to the module |
| Live session credential on the user | `session_user`, local to the module, built on `user` |
| Personal workspace | `workspace_user`, local to the module, built on `user` |
| NGFW provider settings and account | `ngfw_user`, local to the module, built on `user` |
| Known password for a login | The module creates the user with `UserFactory(password=...)` |

A test that examines a username or email gives that value to the factory.
Migration tests keep their historical model rows.
`tests/ctf/factories.py` builds service-input dictionaries; it stays unchanged.
The `staff_user` fixtures are not consolidated, because they have different meanings in different modules.

## Data flow

```mermaid
flowchart LR
    subgraph TP["Test process (trust boundary)"]
        T[Test function] -->|fixture request| F[Fixture in conftest.py]
        T -->|override values| FB[Factory]
        F -->|override values| FB
        FB -->|create: field values| M[Model manager and save]
        FB -->|build: field values| U[Unsaved model instance]
        M -->|post_save| S[Identity signals: profile and principal]
        M -->|INSERT| DB[(Test database)]
        S -->|INSERT| DB
    end
    P[Production packages] -. no import .-> FB
```

## Security

| Threat | Control | Verification |
| --- | --- | --- |
| A factory default grants privilege to a test user. | `UserFactory` sets no staff status, groups, or grants. | `tests/test_model_factories.py` asserts the defaults. |
| A factory bypasses model validation or identity signals. | Factories call the model manager and `save()`; signals stay connected. | The factory tests assert the signal-created principal. |
| A factory stores a raw password. | `_create` calls `create_user`, which hashes the password. | The factory tests assert the stored hash. |
| Production code imports a factory. | `factory_boy` is a development dependency, and the runtime image installs no development group. | The image build exports with `--no-dev`. |

All factory values are synthetic. Factories make local test database writes only.
