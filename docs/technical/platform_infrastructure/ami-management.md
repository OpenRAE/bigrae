# Machine Image Management

## AWS (AMIs)

An operator builds the AMIs with the Packer templates and records their IDs in
the deployment input bundle's `range-images.json` (ADR-073). The range root
writes them to SSM Parameter Store.

## SSM Parameters

| Parameter | Purpose |
|-----------|---------|
| `/shifter/ami/kali` | Kali attacker instance |
| `/shifter/ami/ubuntu` | Ubuntu victim instance |
| `/shifter/ami/windows` | Windows victim instance |
| `/shifter/ami/dc` | Domain Controller instance |

The range root writes each type in `range-images.json` to `/shifter/ami/<type>`;
the provisioner resolves both the legacy known types and any custom key from
that path.

Provisioner fetches AMI IDs at runtime via `shifter/engine/provisioner/range_terraform/ami.py:get_ami_id()`.

## AMI Types

### Packer-Built AMIs

The kali, ubuntu, and windows AMIs are built from base images using Packer.

| AMI | Base Image | Build Scripts |
|-----|------------|---------------|
| **kali** | Official Kali AMI | `shifter/packer/scripts/kali/` |
| **ubuntu** | Ubuntu 22.04 | `shifter/packer/scripts/ubuntu/` |
| **windows** | Windows Server 2022 | `shifter/packer/scripts/windows/` |

Build configuration: `shifter/packer/*.pkr.hcl` (one file per type).

### External image recipes

Pack-specific images and their build pipelines belong to pack authors. Register
immutable image artifacts through the supported preparation contract; core image
workflows build only platform base images.

### Prebaked DC AMI

Domain Controller uses a manually created AMI with AD DS already promoted.

| Property | Value |
|----------|-------|
| Domain | `internal.shifter` |
| NetBIOS | `INTSHIFTER` |
| Hostname | Fixed from AMI (typically `DC01`) |
| AMI IDs | `shifter/packer/dc-amis.json` |

**Critical:** The prebaked DC's Administrator password must match the
environment's domain password in AWS Secrets Manager (`shifter-{env}-portal-dc-domain`).
The portal Terraform root generates and seeds `random_password.dc_domain_password`. The AMI build reads that managed value from Secrets Manager instead of selecting another password. Victims use the same password
for domain join. The value must never be committed to `terraform.tfvars`,
workflow YAML, or any other tracked file.

DC AMI is prebaked because runtime promotion adds 15-20 minutes to provisioning. Tradeoffs:
- Fixed domain name across all ranges
- Fixed hostname (no per-range DC naming)
- The provisioner resets the domain Administrator password to the current
  secret value on each new DC (`set_admin_password`), so a rotated secret
  needs no new AMI

## Build and Update AMIs

No GitHub workflow builds AWS AMIs. To build or update one:

1. Modify the scripts in `shifter/packer/scripts/` if needed.
2. Run `packer build` for the type in the target account, with the template in
   `shifter/packer/`. The Kali build requires the free AWS Marketplace terms for
   product code `7lgvy7mt78lgoi4lant0znp5h`.
3. Validate each kali, ubuntu, and windows candidate with
   `shifter/packer/scripts/bake/base-image-verify.sh`. It boots the exact AMI
   in a range-equivalent subnet. It requires SSM registration and DNS
   resolution on first boot and after a reboot. Set `AMI_ID`, `AMI_TYPE`, `INSTANCE_TYPE`, `SUBNET_ID`,
   `SECURITY_GROUP_ID`, and `INSTANCE_PROFILE`.
4. Record the new AMI ID in the bundle's `range-images.json`.
5. Publish the bundle with `deploy.py aws-config` and run `deploy.py aws-deploy`.

The `kali`, `ubuntu`, and `windows` builds bake a deterministic
AmazonProvidedDNS upstream into the guest (issue #1633) so DNS is race-free
from first boot.

### Domain Controller

1. Record the new DC AMI ID in the bundle's `range-images.json` under `dc`.
2. Publish the bundle and deploy, as above.

To create a new DC AMI:

1. Launch Windows Server 2022 base AMI
2. Install AD DS feature
3. Promote to DC with domain `internal.shifter`, NetBIOS `INTSHIFTER`
4. Set the domain Administrator password to the value already seeded in
   `shifter-{env}-portal-dc-domain` (Terraform-managed; read it from Secrets
   Manager, do not invent one), see `dev/secrets.md`
5. Set DC DNS forwarders to link-local AmazonProvidedDNS. This makes external names, including the regional SSM endpoint, resolve deterministically (issue #1633): `Set-DnsServerForwarder -IPAddress 169.254.169.253 -PassThru`. This is
   the DC-role equivalent of the `FallbackDNS` baked into the Linux guests. Do
   not reset the DC's adapter to DHCP DNS: a promoted DC points its client at
   itself and forwards outbound queries, so a DHCP reset would break domain
   resolution.
6. Sysprep and create AMI
7. Record the AMI ID in the bundle

**Important:** The Administrator password set during promotion must match the
runtime secret referenced by the portal/engine Terraform stack for domain join
to work. Keep only non-secret identifiers in Terraform configuration; do not
store the password value in environment tfvars.

## Related Files (AWS)

| File | Purpose |
|------|---------|
| `shifter/packer/dc-amis.json` | Historical DC AMI IDs |
| `shifter/engine/provisioner/range_terraform/ami.py` | `get_ami_id()` function |
| `shifter/engine/provisioner/catalog/instances.py` | Environment-based AWS instance type getters |
| `shifter/engine/provisioner/plans/dc_setup.py` | DC verification (no promotion step) |

## GCP

GCP keeps four distinct image concepts separate (do not conflate them with AWS
AMIs):

### GCE guest images (Packer)

Compute Engine guest images are built with Packer, parallel to the AWS AMI flow
(issue #505, PLAT-001.10). They are **not** AMIs and their refs are **never**
stored in AWS SSM `/shifter/ami/*`.

- Templates: `shifter/packer/gcp/*.pkr.hcl` (`googlecompute` builders), a
  separate Packer configuration from the AWS `amazon-ebs` templates one
  directory up—`packer` invoked in either directory never sees the other.
- **Version pointer = the release manifest.** Each build creates image
  `shifter-<type>-<timestamp>` in the developer build project. Each release
  names the newest verified publication of each role, and the deploy imports
  those images into the range project (the GCP analog of the AWS
  `range-images.json`).
- Build: `.github/workflows/packer-gcp.yml` (`workflow_dispatch`,
  `ubuntu-latest` + purpose-scoped Workload Identity Federation into the
  developer build project). It calls `.github/workflows/packer-gcp-validate.yml`
  for the exact candidate. Only after validation passes, it publishes the image
  to the release registry with signed build provenance (#2668). No promotion
  step exists.
- Image types: `ubuntu`, `kali`, `dc-prebaked` (published as `dc`). **Kali** uses a GCE-native `debian-12` base converted to Kali Rolling by the first provisioning script. The official genericcloud disk lacks required GCE guest integration. See `shifter/packer/gcp/README.md`.
- Agent trigger: the `build_gce_image` MCP ops tool (`infra_mutation`),
  parallel to `build_ami`.

> Guest specialization that is AWS-specific in the shared provisioning scripts
> (the SSM agent; Claude Code's Bedrock binding) is a guest-runtime / range
> concern tracked separately from this image-build pipeline.

### Other GCP image concepts (unchanged)

- **GDC VM Runtime** - OS images stored in GCS, imported as `VirtualMachineDisk` CRDs. Image URLs configured in `GDCVMRuntimeConfig` (`GDC_*_IMAGE_URL`).
- **Scenario Pods** - Standard container images from Artifact Registry.
- **VM-Series NGFW** - OVA image stored in GCS, bootstrapped via GCS bucket.
- **Control-plane containers** - Built once for each release by `release-gcp.yml` and pushed to the release registry; `gcp-deploy` copies them into the deployment Artifact Registry. A CI deploy through `_gcp-dev.yml` builds them directly into the deployment Artifact Registry.

See [GDC Provisioning](gdc-provisioning.md) for details.
