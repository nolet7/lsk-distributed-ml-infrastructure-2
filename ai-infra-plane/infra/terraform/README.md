# Paved-road Terraform for the AI Infrastructure Plane

These modules describe a private serving VPC, EKS cluster, IRSA workload identity, and VPC endpoints. `gcp/` is a plan/validate-only GKE + VPC + Cloud NAT + Workload Identity skeleton.

CI runs `terraform fmt -check` and `terraform validate` only. This repository never runs `terraform apply` and never provisions paid cloud resources.

## Layout

- `modules/vpc` — public/private subnets, NAT, flow logs
- `modules/eks` — private API endpoint, CPU node group, optional GPU node group definition
- `modules/iam_irsa` — service-account scoped IAM role for model serving
- `modules/private_endpoints` — S3 gateway plus ECR, STS, Logs, Monitoring, Secrets Manager, and KMS interface endpoints
- `envs/dev`, `envs/staging`, `envs/prod` — AWS environment compositions
- `gcp/` — GKE cluster, custom VPC, Cloud Router/NAT, and Workload Identity binding for model serving

## Validate locally

```bash
terraform fmt -check -recursive
for env in dev staging prod; do
  terraform -chdir=envs/$env init -backend=false
  terraform -chdir=envs/$env validate
done
terraform -chdir=gcp init -backend=false
terraform -chdir=gcp validate
```
