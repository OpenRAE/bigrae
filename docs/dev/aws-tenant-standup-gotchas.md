# AWS tenant standup gotchas

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

This how-to guide records AWS setup conditions that need operator action. Fixes
that belong in the scripts or Terraform go into the code, not here. Use it with
[Deploy BigRAE on AWS](aws-deployment.md) and
[`scripts/bootstrap/README.md`](https://github.com/Brad-Edwards/bigrae/blob/dev/scripts/bootstrap/README.md).

## Validate the range images after the first deploy

`base-image-verify.sh` boots each candidate AMI in a range-equivalent subnet, so
the range root must exist before it can run. The bundle needs AMI IDs before the
first deploy. Use this order:

1. Build the AMIs and record their IDs in `range-images.json`.
2. Run `aws-deploy`.
3. Run `shifter/packer/scripts/bake/base-image-verify.sh` for each Linux and
   Windows AMI with these values:
   - `INSTANCE_PROFILE`: range output `range_instance_profile_name`
     (`shifter-<environment>-range-range-instance`).
   - `SUBNET_ID`: the range VPC's `ssm-endpoints` subnet, or any range-VPC
     subnet. The SSM interface endpoints have private DNS and allow 443 from the
     VPC CIDR.
   - `SECURITY_GROUP_ID`: a no-inbound, egress-all group in the range VPC. The
     range stack has no verifier group, and its default group has no egress.
     Create a reviewed group tagged `Project=shifter,Purpose=packer-verify`.
4. If a candidate fails, rebuild it, record the new ID, and deploy again.

## No AWS pre-promoted DC bake

The `dc` AMI must be a **pre-promoted** `internal.shifter` DC:
`_should_promote_dc_at_runtime()` is hard-disabled, so runtime promotion never
happens. AWS `dc.pkr.hcl` builds only a *generalized* Windows image (AD DS
installed, not promoted) and runs `sysprep`, which is incompatible with a
promoted DC. Do not record it as the `dc` AMI. The promoted bake `a2_setup.ps1`
is GCP-only.

AWS entries in `shifter/packer/dc-amis.json` refer to manually created,
account-scoped images. They cannot be reused in another account. A new account
therefore has no valid DC AMI.

Real fix: implement a pre-promoted DC bake for AWS (port GCP's `a2_setup`
promotion, drop sysprep) or manually promote and capture one, then record it in
`range-images.json`. Do not record a placeholder to bypass that prerequisite.

## The EKS values in the bundle

The EKS root reads these values from the bundle's `terraform.tfvars.json`. The
deploy injects `deployment_role_arn`.

- `runtime_env` (map): the keys in
  `shifter/installation/runtime_inventory_aws.py::AWS_EKS_REQUIRED_RUNTIME_ENV_KEYS`.
  The provisioner topology keys (`RANGE_*`, `*_AMI_ID`, `NGFW_*`, ...) are NOT
  supplied here; the `eks-provisioner-env` module derives them from the range
  SSM export. Sources:
  - `AWS_REGION` = the region.
  - `OIDC_AUTH_DOMAIN` / `OIDC_ISSUER_URL` / `OIDC_RP_CLIENT_ID` = portal outputs
    `cognito_domain` / `cognito_issuer_url` / `cognito_client_id`.
  - `OIDC_SECRET_ID` = SSM `/shifter/<environment>/portal/cognito-secret-arn`.
  - `QUEUE_{CMS,ENGINE,MC}_{CONSUMER,PUBLISHER}_ID` = SSM
    `/shifter/<environment>/portal/sqs-{cms,engine,mc}-url` (consumer and
    publisher share the one queue URL).
  - `RANGE_EVENTS_TOPIC_ID` = SSM
    `/shifter/<environment>/portal/range-events-topic-id` (SNS ARN).
  - `STORAGE_BUCKET_NAME` = SSM `/shifter/<environment>/portal/s3-bucket`.
- `addon_versions` (object: vpc_cni, ebs_csi, efs_csi, coredns, kube_proxy,
  secrets_store_csi), from `aws eks describe-addon-versions --kubernetes-version
  <ver>`. The secrets-store add-on name is `aws-secrets-store-csi-driver-provider`
  (not `aws-secrets-store-csi-driver`).
- `domain_name` = the public hostname.
- `edge_client_cidrs` / `provider_api_cidrs`: each requires at least one CIDR.
  `edge_client_cidrs` is the public HTTPS-ingress source allowlist (the portal
  is Cognito-gated). `provider_api_cidrs` contains pod-egress CIDRs for AWS
  APIs. Use approved regional API ranges and check their currency. Broader
  CIDRs need explicit security-owner review before deployment; they are not a
  default recovery shortcut.
- `public_https_egress_cidrs` is required. Add the approved HTTPS destinations
  for the controller registries, the gVisor archive, and permitted content
  sources to the bundle before upgrading. Include registry redirects and
  layer hosts. Refresh the ranges when those destinations change. The
  regional ECR registry and S3 layer traffic use private VPC endpoints.
  The deployer checks the scoped rules before it removes the EKS default
  outbound rule. Keep the primary group's AWS-managed self rule for
  communication inside the cluster.

The portal outputs and SSM parameters exist only after the portal root applies.
On a first install, `aws-deploy` applies the portal root and then stops at the
EKS root while `runtime_env` is incomplete. Fill `runtime_env` from the applied
portal, publish the bundle with `aws-config`, and run `aws-deploy` again.

## Debugging apply time Terraform errors

Run `aws-deploy --dry-run` to plan every root against the deployment state
without changes. Fix the reported cause, then run `aws-deploy` again.
