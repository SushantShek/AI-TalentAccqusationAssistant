# Terraform

Infrastructure for the regional cells and the global layer described in
`docs/DESIGN.md` section 17. **Nothing here is applied by CI**; CI runs
`terraform fmt -check` and `terraform validate` only.

```
modules/cell/     one serving region: VPC, EKS (3 node groups), RDS PG16 Multi-AZ,
                  ElastiCache Redis Multi-AZ, S3 buckets + KMS keys, IRSA roles, LiveKit NLB
modules/global/   Route 53 latency + region-pinned records, candidate-id -> region table
envs/staging/     one cell (any region) + optional global layer
envs/prod/        three cells: ap-south-1, eu-central-1, us-east-1 (home region)
```

## Usage (one cell)

```bash
cd infra/terraform/envs/prod
terraform init -backend-config=backend.hcl        # S3 state + DynamoDB lock (us-east-1)
terraform workspace select -or-create ap-south-1  # one workspace per cell
terraform plan  -var-file=ap-south-1.tfvars
terraform apply -var-file=ap-south-1.tfvars        # manual approval in the pipeline
```

Bootstrap once per environment (by hand or a tiny stack): the state bucket
`interview-agent-terraform-state-<env>` (versioned, SSE-KMS) and the lock table
`interview-agent-terraform-locks-<env>` (hash key `LockID`).

A fourth cell is a new `*.tfvars` file and a DNS record: no module change.

## Notes

- Bucket names are global: set `bucket_name_prefix` per organisation.
- The recordings bucket has Object Lock enabled at creation (irreversible). S3 default
  retention cannot be scoped to a prefix, so the audit exporter sets COMPLIANCE
  retention per object under `audit/`; `audit_default_object_lock_days` optionally
  adds a bucket-wide default.
- pgvector needs no RDS parameter change on PostgreSQL 16; migrations run
  `CREATE EXTENSION vector`.
- LiveKit UDP media bypasses the NLB (host networking on the `agent-cpu` pool); the
  NLB carries signalling (443), RTC-over-TCP (7881) and TURN (3478/UDP).
- Vendor egress allow-lists are per cell (`vendor_egress_cidrs`); a dedicated
  `vendor-allowlist` module (egress proxy / Network Firewall) is the next step.
