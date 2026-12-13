# BigRAE adapter SDK

Reference for independently packaged adapters, with local integration procedures.
See the [interface inventory](../../docs/reference/interfaces.md#adapter-sdk) and
[verification guide](../../docs/technical/shifter_platform/scenario-verification.md) for the separate operator API.

The wheel is `bigrae-adapter-sdk`. Its canonical imports use
`bigrae_adapter_sdk`; legacy `shifter_adapter_sdk` imports remain available in
the same wheel and expose the same classes. The runtime protocol accepts both
versioned names, and the worker accepts either exact input key, rejecting
conflicting values. A request, manifest and response must use the same protocol.
New entry points use `bigrae.runtime.plugins` and
`bigrae.scenario_verification.adapters`; legacy groups remain discoverable.
Declare one group per installed selection to avoid ambiguous metadata.

The `legacy/` project prepares the `shifter-adapter-sdk` deprecation distribution
with a dependency on the matching BigRAE wheel. Build and verify both candidates
before any publisher cutover. This tree does not claim that either new
coordinate has been published. See the
[rename ledger](../../docs/architecture/bigrae-rename-inventory.md) for the
consumer-evidence and removal gate.

Public contracts for independently packaged BigRAE adapters. The SDK contains
no scenario implementation and imports no BigRAE application modules.

The verification API is available under
`bigrae_adapter_sdk.verification`. Installations select a distribution version
and entry point explicitly; discovery does not execute adapter code.

The optional `preparation` extra provides the closed artifact preparation result
protocol under `bigrae_adapter_sdk.preparation`. Successful receipts must carry
phase-specific evidence; a failure carries only a bounded reason code. Receipt
validation does not authorize execution or admit an artifact.

Build with `uv build --out-dir dist`. Test installation in a separate environment against the
built wheel, without adding the BigRAE checkout to `PYTHONPATH`.

The optional `runtime` extra provides the independent runtime-plugin protocol.
An author image installs this extra and its own distribution, exposing a
zero-argument factory in `bigrae.runtime.plugins`. The returned object implements
`plan(RuntimeInput) -> RuntimePlan`. Its container entrypoint is
`python -m bigrae_adapter_sdk.worker`; installation selects the exact distribution,
version and entry point and pins the image by digest.

The worker receives `BIGRAE_PLUGIN_INPUT`, checks packaging compatibility for an
`inspect` request, and otherwise emits a bounded guest-action plan. It needs no
network, cloud credentials, platform modules, root privileges, or writable root
filesystem. It runs as UID/GID 65532 and may write only to its bounded `/tmp` mount.
Plugin authors must build images that run under these constraints. Host callers
use `parse_result` with their original input to reject replay and undeclared
targets. Neither a plan nor a compatibility response proves guest readiness.

## Required files

An adapter can declare `required_files`, a list of up to 16 named input files.
Administrators upload and replace these in Mission Control → Assets → Files,
then select each file in the pack's adapter assignment. Each file and their
combined size must fit 512 KiB. Files are opaque data; the portal does not
interpret them or install them as executable adapters. A missing, deleted or
unauthorized selection blocks launch. Replacement retains a logical file
identity: new ranges get the current version; existing ranges keep the version
they admitted.

`RuntimeInput.files` contains only each declared file's SHA-256 and byte length.
The host reauthorizes the original file access and mounts the verified version
read-only at `/run/plugin-inputs`, using an immutable Secret owned by the
invocation's Job. Use `bigrae_adapter_sdk.runtime.read_file_input(request, name)`
to obtain bounded, digest-checked bytes. The worker verifies all required files
before loading adapter code. Files add no network access or storage credentials
to the worker. Build the worker image against an SDK candidate containing these
contracts; older images cannot consume required file inputs.

The RAES GCE and EC2 hosts ask for `validate`, `configure` and `verify` plans before
creating resources. These requests contain declared node identities and OS
families, not realized IP addresses, keys, provider credentials or secret URLs.
Validation cannot contain guest actions; verification must contain at least one.
The host executes configuration and verification against its own guest map and
uses exit status as evidence. Each binding currently targets exactly one guest.
Guest-only cleanup is performed by core range destruction, independently of the
image registry.

## Preparation plans

An adapter can also declare `provision.prepare` with nonempty
`provisioning_concerns`. The host asks for a `prepare` plan before any provider
work. Preparation-only adapters declare `required_bindings: []`; guest adapters
retain their guest bindings and readiness verification. The request carries the
original `plan_digest` and declared parameters/files. It grants no provider API,
CMS access, or additional input discovery.

Return `provisioning_values`, each containing an authored resource `address`, a
declared `concern`, an RFC 6901 `payload_pointer` and a scalar `value`. Only an
existing payload scalar may change. New paths, collection replacement, resource
identities and operation graphs are outside this contract.

Core evaluates every
original RAES authority, including exact ancestors and recursive constraints;
unsupported or unresolved constraints refuse preparation. At most 4096 proposals
and 512 KiB of clear response are permitted by the SDK. Core additionally
requires the complete encrypted snapshot plus original input to fit its 256 KiB
operation envelope before acceptance.

Preparation cannot execute guest
actions. For example, a synthetic concern may propose:

```json
{"address":"node.example","concern":"synthetic-settings","payload_pointer":"/spec/label","value":"selected"}
```

The worker seals preparation stdout using the host-supplied
`BIGRAE_PLUGIN_RESULT_SECRET`. Authors use the standard worker entrypoint and do
not handle this key. A missing key fails without plaintext output.

Host callers
supply the invocation key to `parse_result(..., result_secret=...)`; cleartext
preparation output is refused. Guest-only output is unchanged. Accepted values
remain encrypted in core records and are reused for retries and destruction;
reports keep original plan addresses.

See the
[pre-provisioning design](../../docs/architecture/adapter-pre-provisioning-2718.md).

The worker completes all output bytes and flushes stdout before it reports
success. This includes short writes with unbuffered Python output. SDK 0.1.2
contains this correction. The response format and output limits stay the same.

A preparation response may include `secret_payloads`, each with an exact native
`version_ref` and a literal UTF-8 `value`. Core accepts a selection only for an
otherwise unspecified native payload and the installed adapter's declared
`runtime-platform-applications` concern. Explicit Content references cannot be
overridden. Values remain in the sealed response, are excluded from object
representations, and are bounded by the provider byte limit and the existing
preparation-output budget. This selection grants no cloud API or key-issuance
authority to an adapter.

SDK 0.3.0 accepts at most 2048 secret payload selections in one preparation response.
The complete clear response must still fit 512 KiB.
Each value must fit 65536 UTF-8 bytes, and version references must be unique.
The existing invocation, phase, and host authority checks apply to every selection.

## Guest runtime values

An action may request `runtime_values`, a map from local names to closed
`GuestValueReference(binding=..., field=...)` references. Supported fields are
`private_address` and `participant_ssh_public_key`. The host resolves these from
the exact realized guest bindings and supplies bounded base64 JSON in
`SHIFTER_RUNTIME_VALUES_B64` to that guest action.

All references are checked
before the first action; participant keys require declared SSH access and a
verified account credential. The management key is never a fallback. The isolated
worker does not receive these values.

Guest Python code can use the standard
library-only `bigrae_adapter_sdk.guest.read_runtime_values()` helper when the SDK
is installed, or decode the documented JSON transport directly. Treat values as
data rather than interpolating them into shell source.

Other capabilities and runtime input projections require host
support; an author must not assume they are available merely because installation
compatibility passed.

See the repository's external scenario runtime design for supported integration
and remaining extraction work. This source tree is buildable; it is not evidence
that a package release has been published.

## Building SDK candidates

Local wheel builds are sufficient for independent adapter development and runtime
qualification. SDK publication is not a prerequisite. The release and distribution
model, its implementation and author documentation belong to
[issue #2241](https://github.com/OpenRAE/bigrae/issues/2241).

Pull-request CI retains the tested wheel, source distribution and `SHA256SUMS`
in the `adapter-sdk-candidate-<revision>` artifact. Pack authors can build and test
their adapter against that exact wheel before BigRAE merges. Download the
artifact from the successful run for the reviewed revision, verify it with
`sha256sum --check SHA256SUMS`, and install the wheel in an isolated environment.
Record the exact SDK wheel hash with the adapter build inputs and the
registry-resolved worker image digest before live qualification.

### Provisional publishing scaffold

The following scaffold is dormant pending the release-model decision in #2241.
Its presence does not select PyPI as the distribution model or require a release.

The SDK has its own version in `pyproject.toml`, independent of platform release
tags. The `Publish adapter SDK` workflow accepts the exact committed version from `main`. It runs SDK checks, builds wheel and source distribution, and verifies the wheel in a fresh environment. Its publishing job downloads the exact build
artifact by ID; it does not check out or rebuild source.

If the agreed model retains this scaffold, use the canonical repository from `.ground-control.yaml`.
Configure `bigrae-adapter-sdk` with that repository's GitHub trusted publisher, workflow
`adapter-sdk-release.yml`, environment `adapter-sdk-pypi`. Configure that GitHub
environment's release reviewers and restrict it to `main`. The workflow uses
short-lived OIDC authorization and has no package-index token fallback.

Only after agreeing the release model and merging an approved SDK version,
dispatch the workflow from `main` with
the exact committed version. A successful publication makes
`pip install 'bigrae-adapter-sdk[runtime]==<version>'` available to pack authors.
Preparing this workflow does not create the publisher or publish a package.

## Guest model access

Guests reach models through keyless-direct access, as defined in [ADR-064](../../docs/adr/064-default-range-model-access.md).
The SDK has no model-access helper.
The manifest field `model_bindings` remains only so that existing manifests stay valid.
It must be empty.

## Apparatus runtime inputs

`bigrae.runtime-plugin/v2` supports administrator-bound worker software without a content pack.
Its runtime input requires `apparatus_digest` and forbids `pack_digest`.
The manifest and response must declare that same protocol.

Version 1 inputs continue to require their original pack identity.
The host still pins the installed executable, target bindings, operation, phase, and input digest.
An adapter cannot install itself through content or choose provider resources.

Apparatus planning uses the existing isolated worker and bounded guest-action contract.
A compatible installation probe does not prove guest readiness.

## Worker trial control

An apparatus plugin can declare the `trial.control` capability.
It must use `bigrae.runtime-plugin/v2` and declare `guest.configure`.
Its configure phase installs one executable at `/usr/local/libexec/bigrae/trial-control`.
BigRAE then uses that executable to run one trial on the worker.
`bigrae_adapter_sdk.trial` defines the paths, verbs, and closed models.

Before `start`, the host stages three files in `/var/lib/bigrae/trial/input`:

| File | Content |
| --- | --- |
| `trial.json` | `TrialInput`: run ID, attempt ID, UTC deadline, and the SHA-256 digests of `scenario.sdl` and `trial-unit.json` |
| `scenario.sdl` | The complete concrete trial SDL |
| `trial-unit.json` | The admitted RAES trial plan, the plan entry ID, and the entry's instantiated snapshot |

The worker image supplies the trial runtime and its environment pack.

A worker can have more than one VM. Before each `run`, the host also writes two files in `/var/lib/bigrae/trial/peers` on the trial host:

| File | Content |
| --- | --- |
| `id_ed25519` | A new private key for this trial. The root account of each other VM authorizes it. |
| `hosts.json` | `TrialPeers`: each other VM by node address, with its private address and its pinned host key |

A one-VM worker gets no peer files.

The host runs the executable as root with one verb argument:

| Verb | Behavior | Output |
| --- | --- | --- |
| `start` | Run the trial in the foreground until it ends. The host detaches this command. | None |
| `status` | Return at once. | One `TrialStatus` JSON object |
| `stop` | Request a stop and return at once. | None |
| `export` | Write one sealed archive in `/var/lib/bigrae/trial/export`. | One `TrialExport` JSON object |

Validate every staged file against `trial.json` before `start` uses it.
Use the supplied run and attempt IDs without change.
Keep output within 64 KiB; the host refuses larger or ambiguous output.
`sealed` in `TrialStatus` is an adapter claim; BigRAE validates the exported archive itself.

An apparatus that does not use LilRAE records the trial as an RAES `experiment-run/v1` record in `manifest.json`.
The record retains the admitted plan from `trial-unit.json` and is `partial`, because BigRAE performs and records cleanup after the trial.
Seal the archive with a `TrialSeal` in `seal.json`.
The seal inventory names every member except `seal.json` and the optional `checksums.sha256`.
The executable must not upload data or create cloud resources.

## Assigned trials

An apparatus plugin can declare `trial.assigned` instead of `trial.control`.
It uses the same executable, paths, and verbs, but BigRAE is then the RAES coordinator for the trial.
The RAES runtime on the worker decides what runs. The adapter supplies the backend components and the trial services.

Before `start`, the host stages these files in `/var/lib/bigrae/trial/input`:

| File | Content |
| --- | --- |
| `assigned-trial.json` | `AssignedTrialInput`: run ID, attempt ID, UTC deadline, and the SHA-256 digests of `assignment.json` and `inputs.json` |
| `assignment.json` | The RAES `assigned-trial/v1` assignment, with the sealed plan |
| `inputs.json` | `AssignedTrialInputs`: the original realization inputs except the scenario family |

The adapter loads the scenario family from its installed pack and refuses a family whose digest differs from `family_digest`.
Before `stop`, the host also stages `control.json`, the RAES coordinator's `assigned-trial-control/v1` intent.

`start` binds the assignment with `bind_assigned_trial` and advances it until the runtime reports a terminal state.
`export` writes one archive with `outcome.json`, the RAES `trial-outcome/v1` at that lifecycle cut, and the evidence that the outcome references.
Seal the archive with an `AssignedTrialSeal` in `seal.json`. The outcome stays untrusted until the coordinator verifies and ingests it.
