# Paved-road Terraform for the AI Infrastructure Plane

These modules describe a private serving VPC, EKS cluster, IRSA workload identity, and VPC endpoints.

CI runs `terraform fmt -check` and `terraform validate` only. This repository never runs `terraform apply` and never provisions paid cloud resources.

## Layout

- `modules/vpc` — public/private subnets, NAT, flow logs
- `modules/eks` — private API endpoint, CPU node group, optional GPU node group definition
- `modules/iam_irsa` — service-account scoped IAM role for model serving
- `modules/private_endpoints` — S3 gateway plus ECR, STS, Logs, Monitoring, Secrets Manager, and KMS interface endpoints
- `envs/dev`, `envs/staging`, `envs/prod` — environment compositions

## Validate locally

```bash
terraform fmt -check -recursive
for env in dev staging prod; do
  terraform -chdir=envs/$env init -backend=false
  terraform -chdir=envs/$env validate
done
```
