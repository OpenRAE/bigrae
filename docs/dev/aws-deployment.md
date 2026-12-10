# Deploy BigRAE on AWS

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

Use this how-to guide to stand up, update, and tear down one AWS deployment.
The deployment runs from a published release and a deployment input bundle. It
needs no GitHub access and no change to this repository.
[ADR-073](https://github.com/OpenRAE/bigrae/blob/dev/docs/adr/073-github-less-aws-deployment.md)
records the decision.

Run each command from a clean checkout of the release revision, with the
bootstrap dependency project:

```bash
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py <command>
```

## Prerequisites

- The `aws`, `terraform`, `kubectl`, `helm`, `oras`, and `trivy` tools.
  `deploy.py preflight --cloud aws --env <environment>` checks them.
- Administrator credentials in the target account for the foundation step.
- One IAM user or role for each operator. An IAM user must sign in with MFA.
- A DNS zone where you can publish validation records and the public hostname.

## 1. Apply the foundation

```bash
deploy.py aws-foundation \
  --environment <environment> \
  --region <region> \
  --state-bucket <state-bucket> \
  --config-bucket <config-bucket> \
  --operator-principal-arn <operator-arn> \
  --profile <admin-profile>
```

`<environment>` is a 3-20 character name. It prefixes every resource. The
command creates the two private, versioned, encrypted buckets and turns on EBS
encryption by default. It then applies `platform/terraform/global/iam`, which
creates the `shifter-<environment>-deploy` role. Only the named operator
principals can assume it. Repeat `--operator-principal-arn` for each operator.

## 2. Build the range images

Build the `kali`, `ubuntu`, `windows`, and `dc` AMIs with the Packer templates
in `shifter/packer`. The Kali build requires the target account to accept the
free AWS Marketplace terms for product code `7lgvy7mt78lgoi4lant0znp5h`. Record
each AMI ID for the bundle.

## 3. Write the deployment input bundle

Keep the bundle in a private local directory. It holds no secret value.

| File | Content |
| --- | --- |
| `bigrae.yaml` | Root installation config. It needs `backend: aws`, `deployment.name` equal to `<environment>`, `settings.region`, and `settings.release_trust`. See `shifter/installation/examples/aws.yaml`. |
| `terraform.tfvars.json` | The deployment values in the table below. |
| `range-images.json` | AMI IDs keyed by `kali`, `ubuntu`, `windows`, and `dc`. |

The deploy command derives `environment`, `aws_region`, the state backend,
`range_ami_ids`, and the deploy role ARN. The roots give product defaults for
every other value. Set these deployment values in `terraform.tfvars.json`:

| Key | Root | Meaning |
| --- | --- | --- |
| `terraform_state_bucket` | All | The state bucket from step 1. |
| `domain_name` | Portal, EKS | Public hostname. |
| `cognito_domain_prefix` | Portal | Cognito hosted UI prefix, unique in the region. |
| `user_storage_bucket` | Portal | User artifact bucket name, globally unique. |
| `ses_domain` | Portal | Mail sender domain. |
| `alarm_email` | Portal | Alarm notification address. |
| `agent_s3_bucket` | Range | Range agent artifact bucket. |
| `availability_zones` | EKS | Availability zones of the cluster. |
| `edge_client_cidrs` | EKS | Public source CIDRs that may reach HTTPS ingress. |
| `ngfw_management_egress` | Range | Approved IPv4 CIDR and TCP port pairs for NGFW management. A deployment with an appliance AMI must supply the pairs. |
| `provider_api_cidrs` | EKS | Scoped IPv4 CIDRs for HTTPS to AWS APIs. The EKS security group and pod NetworkPolicies use these ranges. |
| `public_https_egress_cidrs` | EKS | Approved IPv4 CIDRs for HTTPS to public controller registries, gVisor downloads, and permitted content endpoints. |
| `addon_versions` | EKS | EKS add-on versions for the cluster's Kubernetes version. |
| `runtime_env` | EKS | Non-secret runtime bindings for the chart. |

Validate and publish the bundle:

```bash
deploy.py aws-config --inputs <bundle-directory> --store s3://<config-bucket> --profile <admin-profile>
```

## 4. Deploy

Assume the deploy role with your operator credentials, then run:

```bash
deploy.py aws-deploy --store s3://<config-bucket> --profile <deploy-profile>
```

The command takes the deployment lock, verifies the release provenance through
`settings.release_trust`, and scans each exact image digest. It copies each
image into the deployment's ECR repositories by digest. It applies the core,
range, portal, and EKS roots, each from a saved plan, and then rolls out the
Helm chart. Use `--dry-run` to plan without changes. Use the same command for
each update.

On the first deploy, publish the DNS records:

1. ACM validation records come from `ingress_certificate_dns_records` in the
   EKS root output `bundle_outputs`.
2. SES records come from `aws ses get-identity-verification-attributes` and
   `aws ses get-identity-dkim-attributes`.
3. Point the public hostname at the EKS ingress target.
4. Verify DNS, the certificate, and HTTPS health.

In Cloudflare, keep the ACM and DKIM CNAMEs DNS-only.

## 5. Tear down

```bash
deploy.py aws-destroy --store s3://<config-bucket> --confirm <environment> --profile <deploy-profile>
```

The command destroys the EKS, portal, range, and core roots in that order, and
then fails if any resource tagged with the deployment remains. It keeps the
state bucket, the config bucket, and the foundation. The
[teardown runbook](aws-teardown-runbook.md) covers residue and recovery.

## Credential rotation

Every product secret rotates automatically, and the provisioner rotates the
per-range credentials of each ready range. See the
[secrets rotation runbook](secrets-rotation-runbook.md).
