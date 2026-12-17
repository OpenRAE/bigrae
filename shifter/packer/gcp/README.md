# Packer GCE Image Builds

Reproducible Google Compute Engine guest-image builds for Shifter ranges
(issue #505, PLAT-001.10). These `googlecompute` templates are the GCP parallel
to the AWS `amazon-ebs` templates in the parent directory.

> **Provider separation.** This directory is a SEPARATE Packer configuration
> from `shifter/packer/`. `packer` reads only the directory it is invoked in
> (it does not recurse), so the AWS `packer build .` / `-only='*.<type>'` flow
> never sees a `googlecompute` source, and the AWS path is unaffected.

## The image contract

There is no GCP equivalent of the AWS `/shifter/ami/*` SSM parameter. Instead:

- Each build creates image `shifter-<type>-<timestamp>` in the developer build
  project, with labels (`project`, `managed-by`, `image-type`, `source-revision`,
  `build-run`).
- `packer-gcp.yml` calls the **candidate-boot validation gate**
  (`packer-gcp-validate.yml`) for the exact candidate. The gate boots the image
  in a disposable, isolated VM and, on success, labels it `validated=passed`.
- Only after that gate passes, the same run exports the validated image and
  publishes it to `ghcr.io/<owner>/<repository>/gce-<role>` with signed build
  provenance.
- A run that does not publish deletes the image, the builder VM
  `packer-<run ID>-<run attempt>`, and its disk. To retry, start a new run. A
  re-run of only the failed jobs fails, because the image no longer exists.
- Each release names the newest verified publication of each role. The deploy
  verifies the provenance and imports those images into the range project.

## Prerequisites

- [Packer](https://www.packer.io/downloads) 1.16.3, with the `googlecompute`
  plugin that `../scripts/bake/install-packer-plugins.sh` installs from a
  hash-checked archive
- A GCP project with the Compute Engine API enabled and a build network/subnet
- A service account with image-build permissions (Compute Instance Admin,
  Service Account User on the builder VM identity, Storage)
- A builder VM service account with no IAM role. The image-build firewall rules
  select builder VMs by it.
- For `kali`: nothing extra; it converts the `debian-12` base to Kali (see below)

## Quick start

These are contributor build commands, not an operator installation path.
Use a dedicated build project and the foundation-owned private build network.
Obtain image-build authority and approve the compute, storage, and export costs before building.
Private builds require the configured IAP path and permissions.
Use the admitted workflow for validation and publication; a local build alone does not qualify an image.

```bash
bash ../scripts/bake/install-packer-plugins.sh
# Validate (uses the committed placeholder var-file)
packer validate -var-file=dev.pkrvars.hcl -only='googlecompute.ubuntu' .
# Build one image type. Real builds override the placeholder project/network/SA.
packer build -only='googlecompute.ubuntu' \
  -var="project_id=my-proj" -var="zone=us-central1-a" \
  -var="network=<private-build-network>" -var="subnetwork=<private-build-subnet>" \
  -var="builder_service_account_email=<builder-vm-sa>@my-proj.iam.gserviceaccount.com" \
  -var="image_prefix=shifter" -var="machine_type=e2-standard-2" \
  -var="use_internal_ip=true" -var="source_revision=$(git rev-parse HEAD)" \
  -var="build_id=0-1" .
```

In CI, variables are passed as `PKR_VAR_*` environment variables (never `-var`
CLI flags) so secrets cannot appear in a process list. See
`.github/workflows/packer-gcp.yml`.

## Image types

| Type | Source | Notes |
|------|--------|-------|
| `ubuntu` | `ubuntu-2204-lts` (ubuntu-os-cloud) | Reuses `../scripts/ubuntu` |
| `kali` | `debian-12` (debian-cloud), converted to Kali | No public Kali GCP image |
| `windows` | `windows-2022` (windows-cloud) | WinRM + GCESysprep |
| `dc` | `windows-2022` (windows-cloud) | AD DS via `PACKER_ROLE=dc`, GCESysprep, first-boot promotion |
| `dc-prebaked` | `windows-2022` (windows-cloud) | Pre-promoted DC baked from a `dc-profiles/<profile>` var-file; **un-sysprepped** |

### Kali (debian-12 base, converted to Kali Rolling)

GCP has no public Kali image (the AWS path uses an AWS Marketplace product
code; there is no Offensive-Security-published GCP image). The official generic-cloud disk lacks Google guest integration for metadata SSH injection and network setup. This build path therefore uses GCE-native Debian instead.

The first Kali script, `../scripts/kali/gce-debian-to-kali.sh`, converts Google's GCE-native `debian-12` base in place. It adds Kali's repository/keyring and runs `full-upgrade` onto Kali Rolling. `--force-overwrite` resolves the 64-bit `time_t` library-transition conflicts. The script restores Google's guest-environment repository so `google-guest-agent` remains available; Kali repositories omit it. No imported base
image and no `kali_source_image` / `GCP_KALI_SOURCE_IMAGE` are required:

```bash
packer build -only='googlecompute.kali' \
  -var="project_id=my-proj" -var="zone=us-central1-a" \
  -var="network=<private-build-network>" -var="subnetwork=<private-build-subnet>" \
  -var="builder_service_account_email=<builder-vm-sa>@my-proj.iam.gserviceaccount.com" \
  -var="image_prefix=shifter" -var="machine_type=e2-standard-2" \
  -var="use_internal_ip=true" -var="source_revision=$(git rev-parse HEAD)" \
  -var="build_id=0-1" .
```

See `docs/architecture/gcp-guest-images.md` for the full build, validate,
publish, and import pipeline.

### Windows / DC

The `googlecompute` builder has no auto-generated Windows password (unlike the
AWS path's `build.Password`). A throwaway local admin is created on the builder
VM from a per-build `winrm_bootstrap_password`, injected by CI via
`PKR_VAR_winrm_bootstrap_password` (never committed). The VM is generalized with
`GCESysprep` (`scripts/windows/sysprep.ps1`) and discarded, so the credential
never reaches the published image.

Packer uses WinRM over TLS on port 5986, through an IAP tunnel to
`localhost`. `../scripts/bake/winrm-tls.sh` makes a one-build CA that name
constraints limit to `localhost`, and a server certificate from it. The script
deletes the CA key. CI passes the certificate as the sensitive
`PKR_VAR_winrm_tls_pfx`, protected by the bootstrap password. The shared
`locals.pkr.hcl` bootstrap imports it, binds the HTTPS listener to it, disables
HTTP Basic and unencrypted transport, and opens only 5986. Packer verifies the
certificate against `trust.pem` through `SSL_CERT_FILE`, so the bootstrap
password goes only to the guest that holds the certificate.

#### Pre-promoted DC (`dc-prebaked`): un-sysprepped, so hygiene is explicit

The `windows` and `dc` images are sysprepped, so sysprep discards their
build-time credentials. `dc-prebaked` is captured **un-sysprepped** on purpose
(GCESysprep cannot generalize a promoted domain controller), so it performs the
equivalent hygiene by hand:

- The **DSRM** password is generated per build and injected as a sensitive
  Packer var (`PKR_VAR_dc_dsrm_password`); `promote-bake.ps1` refuses to promote
  without it. There is **no committed default DSRM secret**.
- A final `scripts/dc-prebaked/cleanup.ps1` provisioner strips the build
  transcripts, the DNS-forwarder handoff, and the staged AD-content seed
  (`C:\shifter-build\content-seed.ps1`, which carries baked passwords) before capture.
- The explicitly selected machine/domain identity is retained;
  the **live** domain Administrator credential is rotated **per range at
  runtime** by `plans/dc_setup.py` (`DC_DOMAIN_PASSWORD`), not baked.

> **Live validation.** `packer validate`, the template policy tests, and the
> script and workflow-step tests do not prove a booted guest. The
> `packer-gcp-validate.yml` candidate-boot gate is the live-guest check. It
> boots the exact built image in a disposable isolated VM (no external IP, IAP,
> Shielded VM), reboots it, verifies guest/stack/AD health, and labels the image
> `validated=passed`. `packer-gcp.yml` runs it for each build and publishes
> only a validated image.

## Guest specialization

The Linux builders reuse the shared `../scripts/**` provisioning. Those scripts
carry AWS-specific guest tuning (the SSM agent; Claude Code's Bedrock binding).
Replacing that with GCP-native equivalents (OS-management agent; Vertex) is a
guest-runtime / range-provisioning concern tracked separately from this
image-build pipeline (per the #505 architecture preflight non-goals).
