# Cloud Deployment Guide

Operator runbook for deploying this repository to Amazon EKS and Google GKE.

This repository's CI formats and validates Terraform, lints Helm charts, and schema-checks rendered manifests. It never runs `terraform apply`, never talks to a live cloud account, and never creates paid resources. The commands below are for an operator workstation that already has credentials. Running `terraform apply` provisions billable VPCs, NAT gateways, Kubernetes control planes, node pools, load-balanced endpoints, and related IAM.

Local laptop development stays CPU-only and does not need this guide. See [`README.md`](README.md).

## Prerequisites

Install these CLIs and confirm versions before any cloud step:

| Tool | Used for |
| --- | --- |
| `aws` | ECR login, EKS kubeconfig (`aws eks update-kubeconfig`) |
| `gcloud` | Artifact Registry login, GKE kubeconfig (`gcloud container clusters get-credentials`) |
| `terraform` (>= 1.5.0; CI uses 1.9.8) | `fmt`, `validate`, `plan`, `apply`, `destroy` |
| `docker` | Build and push `genai-control-plane` and `ai-infra-plane` images |
| `kubectl` | Namespaces, secrets, port-forward, rollout status |
| `helm` (CI uses v3.16.2) | Install both charts |
| `kubeconform` | Optional local schema check of rendered manifests |

```bash
aws --version
gcloud --version
terraform version
docker version
kubectl version --client
helm version
```

Clone the repository and work from the repo root unless a step says otherwise:

```bash
git clone https://github.com/nolet7/lsk-distributed-ml-infrastructure-2.git
cd lsk-distributed-ml-infrastructure-2
```

### Cost warning

`terraform apply` creates paid cloud resources, including:

- AWS: VPC, NAT gateway, Elastic IP, EKS control plane, EC2 node groups, VPC interface endpoints, CloudWatch log groups
- GCP: custom VPC, GKE control plane, node pool, Workload Identity service account

Validate without creating anything:

```bash
# AWS
terraform -chdir=ai-infra-plane/infra/terraform/envs/dev init -backend=false
terraform -chdir=ai-infra-plane/infra/terraform/envs/dev validate

# GCP
terraform -chdir=ai-infra-plane/infra/terraform/gcp init -backend=false
terraform -chdir=ai-infra-plane/infra/terraform/gcp validate
```

Destroy every stack you apply. Leftover NAT gateways, EKS/GKE clusters, and interface endpoints continue to bill.

### Remote Terraform state

The stacks in this repository currently have no `backend` block, so a local apply writes `terraform.tfstate` next to the module. For shared environments, add a remote backend before the first apply.

AWS (S3 + DynamoDB lock), example for `envs/dev`:

```hcl
# Add to ai-infra-plane/infra/terraform/envs/dev/versions.tf inside the terraform {} block
backend "s3" {
  bucket         = "YOUR_TFSTATE_BUCKET"
  key            = "ai-infra-plane/dev/terraform.tfstate"
  region         = "us-east-1"
  dynamodb_table = "YOUR_TFSTATE_LOCK_TABLE"
  encrypt        = true
}
```

Create the bucket and lock table first (billable). Repeat with a distinct `key` for `staging` and `prod`. Then:

```bash
terraform -chdir=ai-infra-plane/infra/terraform/envs/dev init
```

GCP (GCS), example for `infra/terraform/gcp`:

```hcl
# Add to ai-infra-plane/infra/terraform/gcp/versions.tf inside the terraform {} block
backend "gcs" {
  bucket = "YOUR_TFSTATE_BUCKET"
  prefix = "ai-infra-plane/gcp"
}
```

```bash
terraform -chdir=ai-infra-plane/infra/terraform/gcp init
```

CI continues to use `terraform init -backend=false` and never applies.

### What gets deployed

| Plane | Image build context | Listen port | Helm chart |
| --- | --- | --- | --- |
| Architecture 1 control plane | `genai-control-plane/` | `8080` | `genai-control-plane/k8s/helm/genai-control-plane/` |
| Architecture 2 model serving | `ai-infra-plane/` | `8001` | `ai-infra-plane/k8s/charts/ai-model-serving/` |

Architecture 1 calls Architecture 2 through `GCP_VLLM_BASE_URL`. After the serving chart is installed as release `ai-model-serving`, the in-cluster Service name is `ai-model-serving-ai-model-serving` on port `8001`. For the `dev` namespace that URL is:

```text
http://ai-model-serving-ai-model-serving.ai-infra-dev.svc.cluster.local:8001/v1
```

Namespaces are declared in `ai-infra-plane/k8s/namespaces.yaml`: `ai-infra-dev`, `ai-infra-staging`, `ai-infra-prod`, `genai-control-plane`, `monitoring`.

Both clusters in Terraform are private:

- EKS (`ai-infra-plane/infra/terraform/modules/eks/main.tf`): `endpoint_private_access = true`, `endpoint_public_access = false`
- GKE (`ai-infra-plane/infra/terraform/gcp/main.tf`): `enable_private_nodes = true`, `enable_private_endpoint = true`

`kubectl` and Helm must run from a network path that can reach the private API (bastion, VPN, or Cloud Interconnect). This guide does not open public cluster endpoints.

---

## Path A — AWS (EKS + ECR + Helm / ArgoCD)

Use this path for `dev`, `staging`, or `prod`. Examples below use `dev` and `us-east-1`. Staging and prod compositions live in `ai-infra-plane/infra/terraform/envs/staging` and `.../envs/prod`.

AWS environment stacks accept only these variables (see each env's `variables.tf`):

| Variable | Default (`dev` / `staging` / `prod`) |
| --- | --- |
| `region` | `us-east-1` |
| `environment` | `dev` / `staging` / `prod` |

Useful outputs (`outputs.tf`): `vpc_id`, `cluster_name`, `serving_irsa_role_arn`, `s3_endpoint_id`.

### A1. Build and push images to Amazon ECR

Create two ECR repositories once per account/region, then build from each plane's directory so the Dockerfiles resolve.

```bash
export AWS_REGION=us-east-1
export AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
export IMAGE_TAG=1.0.0

aws ecr create-repository --repository-name genai-control-plane/control-plane --region "$AWS_REGION"
aws ecr create-repository --repository-name ai-infra-plane/model-serving --region "$AWS_REGION"

aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$ECR_REGISTRY"

docker build -t genai-control-plane/control-plane:"$IMAGE_TAG" genai-control-plane
docker tag genai-control-plane/control-plane:"$IMAGE_TAG" \
  "$ECR_REGISTRY/genai-control-plane/control-plane:$IMAGE_TAG"
docker push "$ECR_REGISTRY/genai-control-plane/control-plane:$IMAGE_TAG"

docker build -t ai-infra-plane/model-serving:"$IMAGE_TAG" ai-infra-plane
docker tag ai-infra-plane/model-serving:"$IMAGE_TAG" \
  "$ECR_REGISTRY/ai-infra-plane/model-serving:$IMAGE_TAG"
docker push "$ECR_REGISTRY/ai-infra-plane/model-serving:$IMAGE_TAG"
```

The control-plane image runs as UID `10001` (`genai-control-plane/Dockerfile`). The serving image runs as UID `10001` (`ai-infra-plane/Dockerfile`).

### A2. Provision VPC, EKS, IRSA, and private endpoints

```bash
cd ai-infra-plane/infra/terraform/envs/dev

terraform init
terraform plan \
  -var="region=us-east-1" \
  -var="environment=dev"

# BILLABLE. Creates VPC, NAT, EKS, IRSA, and VPC endpoints.
terraform apply \
  -var="region=us-east-1" \
  -var="environment=dev"
```

For staging or prod, change the directory and `environment` value to match that stack's `variables.tf` defaults (`staging` or `prod`). Prod sets `enable_gpu_node_group = true` in `envs/prod/main.tf`; the GPU node group starts at desired size 0.

Record outputs:

```bash
terraform output cluster_name
terraform output serving_irsa_role_arn
terraform output vpc_id
terraform output s3_endpoint_id
```

`envs/dev` names the cluster `ai-infra-dev`. IRSA is bound to namespace `ai-infra-dev` and service account `ai-model-serving` (`envs/dev/main.tf`).

### A3. Configure kubectl

The EKS API endpoint is private (`endpoint_public_access = false`). Reach it from a bastion in the VPC, AWS Systems Manager Session Manager port forwarding to a jump host, or a VPN/Direct Connect path. Then:

```bash
aws eks update-kubeconfig \
  --name "$(terraform -chdir=ai-infra-plane/infra/terraform/envs/dev output -raw cluster_name)" \
  --region us-east-1

kubectl get nodes
```

### A4. Namespaces and secrets

```bash
kubectl apply -f ai-infra-plane/k8s/namespaces.yaml
```

Control-plane secrets map to real settings in `genai-control-plane/services/common/config.py` and `genai-control-plane/.env.example`. Virtual keys such as `vk-platform-admin` are seeded in process memory; they are not Kubernetes secrets. Optional provider keys stay unset for mock-only clusters.

```bash
kubectl -n genai-control-plane create secret generic genai-control-plane-secrets \
  --from-literal=GCP_DATABASE_URL='postgresql://USER:PASSWORD@postgres.genai-control-plane.svc.cluster.local:5432/genai' \
  --from-literal=GCP_REDIS_URL='redis://redis.genai-control-plane.svc.cluster.local:6379/0' \
  --from-literal=GCP_QDRANT_URL='http://qdrant.genai-control-plane.svc.cluster.local:6333' \
  --from-literal=GCP_PGVECTOR_DSN='' \
  --from-literal=GCP_OIDC_HMAC_SECRET='replace-with-a-long-random-secret' \
  --from-literal=GCP_VLLM_API_KEY='local-vllm' \
  --from-literal=OPENAI_API_KEY='' \
  --from-literal=ANTHROPIC_API_KEY=''
```

Leave `GCP_REDIS_URL`, `GCP_QDRANT_URL`, and `GCP_PGVECTOR_DSN` empty to keep the in-memory cache and vector store. Local/CI defaults `GCP_DATABASE_URL` to SQLite. Production must set `GCP_DATABASE_URL` to operator-managed PostgreSQL so issued keys, HITL approvals, the cost ledger, and the audit log are shared across replicas. Redis, Qdrant, and PostgreSQL are operator-managed; this repository does not ship charts for them. Compose uses Redis and Qdrant locally (`genai-control-plane/docker-compose.yml`). The control-plane NetworkPolicy allows egress to those backends in the release namespace on ports `6379`, `6333`/`6334`, and `5432`, and HTTPS (`443`) for OpenAI and Anthropic. Add extra namespaces with `networkPolicy.backingServiceNamespaces` when the stores live elsewhere.

`values-prod.yaml` sets `GCP_STRICT_BACKENDS=true`. `/readyz` then returns 503 when PostgreSQL, Redis, or a configured vector store is unreachable instead of silently falling back to memory.

If you set `requireAuth: true` on the serving chart, also create the serving API key (`AIP_API_KEY` in `ai-infra-plane/.env.example`). The default chart values keep `requireAuth: false`.

OTLP export uses `OTEL_EXPORTER_OTLP_ENDPOINT` (see `genai-control-plane/.env.example` and `ai-infra-plane/.env.example`). Both Helm charts set that ConfigMap key to `http://otel-collector.monitoring.svc.cluster.local:4318`, matching the collector HTTP receiver in `ai-infra-plane/observability/otel-collector.yaml`. Deploy the collector, Prometheus (`ai-infra-plane/observability/prometheus.yml` and `genai-control-plane/observability/prometheus.yml`), and Grafana into `monitoring` before expecting scraped metrics or exported traces. Prometheus scrape annotations on both Deployments use `/metrics`.

### A5. Deploy ai-infra-plane with Helm

Replace the IRSA annotation with `serving_irsa_role_arn` from Terraform. Chart defaults still contain the placeholder account `000000000000`.

```bash
helm upgrade --install ai-model-serving \
  ai-infra-plane/k8s/charts/ai-model-serving \
  --namespace ai-infra-dev \
  -f ai-infra-plane/k8s/charts/ai-model-serving/values-dev.yaml \
  --set image.repository="${ECR_REGISTRY}/ai-infra-plane/model-serving" \
  --set image.tag="${IMAGE_TAG}" \
  --set serviceAccount.annotations."eks\.amazonaws\.com/role-arn"="$(terraform -chdir=ai-infra-plane/infra/terraform/envs/dev output -raw serving_irsa_role_arn)"

kubectl -n ai-infra-dev rollout status deploy/ai-model-serving-ai-model-serving
kubectl -n ai-infra-dev get svc ai-model-serving-ai-model-serving
```

Staging and prod overlays: `values-staging.yaml` in namespace `ai-infra-staging`, `values-prod.yaml` in namespace `ai-infra-prod`.

Optional ArgoCD canary path (prod). These manifests live under `ai-infra-plane/k8s/`:

```bash
kubectl apply -f ai-infra-plane/k8s/argocd/project.yaml
kubectl apply -f ai-infra-plane/k8s/argocd/application.yaml
kubectl apply -f ai-infra-plane/k8s/argocd/applicationset.yaml
kubectl apply -f ai-infra-plane/k8s/rollouts/services.yaml
kubectl apply -f ai-infra-plane/k8s/rollouts/analysis-template.yaml
kubectl apply -f ai-infra-plane/k8s/rollouts/canary-rollout.yaml
```

`application.yaml` syncs `ai-infra-plane/k8s/charts/ai-model-serving` with `values-dev.yaml` into `ai-infra-dev`. The ApplicationSet covers `dev` / `staging` / `prod`. Staging and prod enable KEDA and disable chart HPA so only one autoscaler owns the Deployment. The canary Rollout shifts 10/25/50/100 and uses `ai-infra-plane/k8s/rollouts/analysis-template.yaml`. Replace `IMAGE_REGISTRY` in `canary-rollout.yaml` with your ECR or Artifact Registry host before applying it.

Optional GPU vLLM profile (not used by CI):

```bash
helm upgrade --install ai-model-serving \
  ai-infra-plane/k8s/charts/ai-model-serving \
  --namespace ai-infra-prod \
  -f ai-infra-plane/k8s/charts/ai-model-serving/values-gpu-vllm.yaml
```

That overlay runs `vllm/vllm-openai` on nodes labeled `workload.ai/pool=gpu`.

### A6. Deploy genai-control-plane with Helm

`values-dev.yaml` sets:

```yaml
config:
  vllmBaseUrl: http://ai-model-serving-ai-model-serving.ai-infra-dev.svc.cluster.local:8001/v1
```

That value becomes `GCP_VLLM_BASE_URL` in the chart ConfigMap. NetworkPolicy on the serving chart already allows ingress from namespace `genai-control-plane`.

```bash
helm upgrade --install genai-control-plane \
  genai-control-plane/k8s/helm/genai-control-plane \
  --namespace genai-control-plane \
  -f genai-control-plane/k8s/helm/genai-control-plane/values-dev.yaml \
  --set image.repository="${ECR_REGISTRY}/genai-control-plane/control-plane" \
  --set image.tag="${IMAGE_TAG}"

kubectl -n genai-control-plane rollout status deploy/genai-control-plane
kubectl -n genai-control-plane get svc genai-control-plane
```

Prod overlay: `values-prod.yaml` (`replicaCount: 2`, HPA `minReplicas: 2`, `maxReplicas: 6`, `PDB minAvailable: 1`, `GCP_STRICT_BACKENDS=true`, `GCP_SANDBOX_MODE=subprocess`). It points `GCP_VLLM_BASE_URL` at the `ai-infra-prod` Service. Shared state lives in PostgreSQL (`GCP_DATABASE_URL`) and Redis (`GCP_REDIS_URL`).

Optional TLS Ingress (disabled by default):

```bash
helm upgrade --install genai-control-plane \
  genai-control-plane/k8s/helm/genai-control-plane \
  --namespace genai-control-plane \
  -f genai-control-plane/k8s/helm/genai-control-plane/values-prod.yaml \
  --set ingress.enabled=true \
  --set ingress.host=genai.examplecorp.com \
  --set ingress.tlsSecret=genai-control-plane-tls
```

Set `GCP_OIDC_JWKS_URL`, `GCP_OIDC_ISSUER`, and `GCP_OIDC_AUDIENCE` in the ConfigMap values when you want JWT verification. HMAC assertion mode remains the local fallback when JWKS is unset.

### A7. Post-deploy verification

Port-forward both Services from a host that can reach the private API:

```bash
kubectl -n ai-infra-dev port-forward svc/ai-model-serving-ai-model-serving 8001:8001
kubectl -n genai-control-plane port-forward svc/genai-control-plane 8080:8080
```

Architecture 2 health (serving chart probes `/healthz` and `/readyz`):

```bash
curl -s http://127.0.0.1:8001/healthz
curl -s http://127.0.0.1:8001/readyz
curl -s http://127.0.0.1:8001/v1/models -H "Authorization: Bearer local-vllm"
curl -s http://127.0.0.1:8001/metrics
```

Architecture 1 health (`/health` remains the canonical check; `/healthz` and `/readyz` are aliases used by the chart probes):

```bash
curl -s http://127.0.0.1:8080/health
curl -s http://127.0.0.1:8080/healthz
curl -s http://127.0.0.1:8080/readyz
curl -s http://127.0.0.1:8080/v1/models \
  -H "Authorization: Bearer vk-platform-admin"
curl -s http://127.0.0.1:8080/metrics
```

Cross-plane `vllm-local` call (`engineering` and `platform-admin` may use this model):

```bash
curl -s http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer vk-platform-admin" \
  -H "Content-Type: application/json" \
  -d '{"model":"vllm-local","messages":[{"role":"user","content":"ping from architecture 1"}]}'
```

A successful Architecture 2 hop reports `"provider":"vllm"`. If serving is unreachable, Architecture 1 falls back to the mock provider.

MCP JSON-RPC:

```bash
curl -s http://127.0.0.1:8080/mcp/rpc \
  -H "Authorization: Bearer vk-finance-analyst" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

Pod health:

```bash
kubectl -n ai-infra-dev get pods
kubectl -n genai-control-plane get pods
kubectl -n ai-infra-dev describe hpa ai-model-serving-ai-model-serving
kubectl -n genai-control-plane describe hpa genai-control-plane
```

Prometheus and Grafana are not installed by these charts. Local compose scrape configs are `genai-control-plane/observability/prometheus.yml` and `ai-infra-plane/observability/prometheus.yml`. After you run Prometheus in `monitoring`, confirm `/metrics` on both Services and import:

- `genai-control-plane/observability/grafana/dashboards/control-plane.json`
- `ai-infra-plane/observability/grafana/dashboards/model-serving.json`
- `ai-infra-plane/observability/grafana/dashboards/slo-dora.json`

SLO rules and alerts: `ai-infra-plane/observability/slo.yaml`, `slo-rules.yaml`, `alerts.yaml`.

### A8. Teardown

Remove workloads first, then destroy the billable stack:

```bash
helm uninstall genai-control-plane --namespace genai-control-plane
helm uninstall ai-model-serving --namespace ai-infra-dev

kubectl delete -f ai-infra-plane/k8s/rollouts/canary-rollout.yaml --ignore-not-found
kubectl delete -f ai-infra-plane/k8s/rollouts/analysis-template.yaml --ignore-not-found
kubectl delete -f ai-infra-plane/k8s/rollouts/services.yaml --ignore-not-found

terraform -chdir=ai-infra-plane/infra/terraform/envs/dev destroy \
  -var="region=us-east-1" \
  -var="environment=dev"
```

Delete ECR images/repositories and any S3/DynamoDB state resources you created. Confirm the EKS cluster, NAT gateway, and VPC endpoints are gone in the AWS console.

---

## Path B — GCP (GKE + Artifact Registry + Workload Identity + Helm)

GCP resources are defined in `ai-infra-plane/infra/terraform/gcp/`. Variables (`variables.tf`):

| Variable | Default |
| --- | --- |
| `project_id` | `ai-infra-plane-dev` |
| `region` | `us-central1` |
| `name` | `ai-infra-gke` |
| `network_cidr` | `10.40.0.0/20` |
| `pods_cidr` | `10.44.0.0/16` |
| `services_cidr` | `10.48.0.0/20` |
| `namespace` | `ai-infra-dev` |
| `service_account` | `ai-model-serving` |

Outputs (`outputs.tf`): `network_name`, `subnetwork_name`, `cluster_name`, `workload_identity_pool`, `serving_service_account`.

The cluster name is `${var.name}-gke`, so the default is `ai-infra-gke-gke`. Workload Identity binds `serviceAccount:${project_id}.svc.id.goog[${namespace}/${service_account}]`.

### B1. Build and push images to Artifact Registry

```bash
export GCP_PROJECT=YOUR_PROJECT_ID
export GCP_REGION=us-central1
export AR_REPO=lsk-ai-platform
export IMAGE_TAG=1.0.0
export AR_REGISTRY="${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT}/${AR_REPO}"

gcloud config set project "$GCP_PROJECT"
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$GCP_REGION"

gcloud auth configure-docker "${GCP_REGION}-docker.pkg.dev"

docker build -t genai-control-plane/control-plane:"$IMAGE_TAG" genai-control-plane
docker tag genai-control-plane/control-plane:"$IMAGE_TAG" \
  "$AR_REGISTRY/genai-control-plane/control-plane:$IMAGE_TAG"
docker push "$AR_REGISTRY/genai-control-plane/control-plane:$IMAGE_TAG"

docker build -t ai-infra-plane/model-serving:"$IMAGE_TAG" ai-infra-plane
docker tag ai-infra-plane/model-serving:"$IMAGE_TAG" \
  "$AR_REGISTRY/ai-infra-plane/model-serving:$IMAGE_TAG"
docker push "$AR_REGISTRY/ai-infra-plane/model-serving:$IMAGE_TAG"
```

### B2. Provision VPC, GKE, and Workload Identity

```bash
cd ai-infra-plane/infra/terraform/gcp

terraform init
terraform plan \
  -var="project_id=${GCP_PROJECT}" \
  -var="region=${GCP_REGION}" \
  -var="name=ai-infra-gke" \
  -var="network_cidr=10.40.0.0/20" \
  -var="pods_cidr=10.44.0.0/16" \
  -var="services_cidr=10.48.0.0/20" \
  -var="namespace=ai-infra-dev" \
  -var="service_account=ai-model-serving"

# BILLABLE. Creates VPC, Cloud Router, Cloud NAT, GKE, node pool, and Workload Identity binding.
terraform apply \
  -var="project_id=${GCP_PROJECT}" \
  -var="region=${GCP_REGION}" \
  -var="name=ai-infra-gke" \
  -var="network_cidr=10.40.0.0/20" \
  -var="pods_cidr=10.44.0.0/16" \
  -var="services_cidr=10.48.0.0/20" \
  -var="namespace=ai-infra-dev" \
  -var="service_account=ai-model-serving"
```

```bash
terraform output cluster_name
terraform output serving_service_account
terraform output workload_identity_pool
terraform output network_name
terraform output router_name
terraform output nat_name
```

The GKE API is private (`enable_private_endpoint = true`). Reach it through Identity-Aware Proxy TCP forwarding, a bastion in the VPC, or Cloud Interconnect/VPN. Cloud NAT (`google_compute_router` + `google_compute_router_nat`) gives private nodes outbound HTTPS to OpenAI, Anthropic, and Bedrock.

### B3. Configure kubectl

```bash
gcloud container clusters get-credentials \
  "$(terraform -chdir=ai-infra-plane/infra/terraform/gcp output -raw cluster_name)" \
  --region "$GCP_REGION" \
  --project "$GCP_PROJECT"

kubectl get nodes
```

### B4. Namespaces, secrets, and Helm

```bash
kubectl apply -f ai-infra-plane/k8s/namespaces.yaml

kubectl -n genai-control-plane create secret generic genai-control-plane-secrets \
  --from-literal=GCP_DATABASE_URL='postgresql://USER:PASSWORD@postgres.genai-control-plane.svc.cluster.local:5432/genai' \
  --from-literal=GCP_REDIS_URL='' \
  --from-literal=GCP_QDRANT_URL='' \
  --from-literal=GCP_PGVECTOR_DSN='' \
  --from-literal=GCP_OIDC_HMAC_SECRET='replace-with-a-long-random-secret' \
  --from-literal=GCP_VLLM_API_KEY='local-vllm' \
  --from-literal=OPENAI_API_KEY='' \
  --from-literal=ANTHROPIC_API_KEY=''
```

Annotate the serving Kubernetes service account with the Google service account from Terraform. The serving chart default annotation is the EKS IRSA key; override it for GKE:

```bash
helm upgrade --install ai-model-serving \
  ai-infra-plane/k8s/charts/ai-model-serving \
  --namespace ai-infra-dev \
  -f ai-infra-plane/k8s/charts/ai-model-serving/values-dev.yaml \
  --set image.repository="${AR_REGISTRY}/ai-infra-plane/model-serving" \
  --set image.tag="${IMAGE_TAG}" \
  --set serviceAccount.annotations."eks\.amazonaws\.com/role-arn"=null \
  --set serviceAccount.annotations."iam\.gke\.io/gcp-service-account"="$(terraform -chdir=ai-infra-plane/infra/terraform/gcp output -raw serving_service_account)"

helm upgrade --install genai-control-plane \
  genai-control-plane/k8s/helm/genai-control-plane \
  --namespace genai-control-plane \
  -f genai-control-plane/k8s/helm/genai-control-plane/values-dev.yaml \
  --set image.repository="${AR_REGISTRY}/genai-control-plane/control-plane" \
  --set image.tag="${IMAGE_TAG}"
```

If Helm rejects a `null` annotation override, edit a copy of `values-dev.yaml` and replace the `eks.amazonaws.com/role-arn` annotation with:

```yaml
serviceAccount:
  annotations:
    iam.gke.io/gcp-service-account: SERVING_GSA_EMAIL
```

`GCP_VLLM_BASE_URL` stays the in-cluster serving URL from Path A, because the Helm Service name does not change across clouds.

### B5. Verify and tear down

Use the same port-forward and curl checks as [A7](#a7-post-deploy-verification). Then:

```bash
helm uninstall genai-control-plane --namespace genai-control-plane
helm uninstall ai-model-serving --namespace ai-infra-dev

terraform -chdir=ai-infra-plane/infra/terraform/gcp destroy \
  -var="project_id=${GCP_PROJECT}" \
  -var="region=${GCP_REGION}" \
  -var="name=ai-infra-gke" \
  -var="network_cidr=10.40.0.0/20" \
  -var="pods_cidr=10.44.0.0/16" \
  -var="services_cidr=10.48.0.0/20" \
  -var="namespace=ai-infra-dev" \
  -var="service_account=ai-model-serving"
```

Delete Artifact Registry images and any GCS state bucket you created. Confirm the GKE cluster and VPC are gone.

---

## Production hardening checklist

- [ ] Both images run as non-root UID `10001` (`genai-control-plane/Dockerfile`, `ai-infra-plane/Dockerfile`). Chart security contexts set `runAsNonRoot`, read-only root filesystem, and drop `ALL` capabilities.
- [ ] Production control plane uses `values-prod.yaml`: `replicaCount: 2`, HPA 2–6, `GCP_DATABASE_URL` on PostgreSQL, `GCP_REDIS_URL` for shared rate limits, `GCP_STRICT_BACKENDS=true`, and `GCP_SANDBOX_MODE=subprocess`.
- [ ] NetworkPolicies are enabled on both charts. Serving allows ingress from `genai-control-plane` and `monitoring`. Control plane allows egress to the serving namespace on port `8001`, to `monitoring` on `4317`/`4318`/`9090`, to Redis/Qdrant/PostgreSQL in the release namespace, and to HTTPS providers on `443`.
- [ ] AWS: replace the placeholder IRSA annotation with `serving_irsa_role_arn`. IRSA currently binds only `ai-model-serving` in `ai-infra-{dev,staging,prod}`.
- [ ] GCP: bind Workload Identity with `iam.gke.io/gcp-service-account` set to `serving_service_account`. Re-apply Terraform with `namespace` matching the target serving namespace.
- [ ] Store `GCP_DATABASE_URL`, `GCP_REDIS_URL`, `GCP_QDRANT_URL`, `GCP_PGVECTOR_DSN`, `GCP_OIDC_HMAC_SECRET`, `GCP_VLLM_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, and optional `AIP_API_KEY` in AWS Secrets Manager or GCP Secret Manager. Sync them with External Secrets Operator into `genai-control-plane-secrets`. Do not commit secret values.
- [ ] Enable the chart Ingress (`ingress.enabled=true`) with a TLS secret, or terminate TLS at another gateway in front of Service `genai-control-plane` port `8080`. Keep Architecture 2 ClusterIP-only.
- [ ] Configure `GCP_OIDC_JWKS_URL`, `GCP_OIDC_ISSUER`, and `GCP_OIDC_AUDIENCE` for production JWT verification.
- [ ] Restrict EKS access through SSM/bastion and GKE access through IAP/bastion. Confirm GCP Cloud NAT is present for private-node egress.
- [ ] Point `OTEL_EXPORTER_OTLP_ENDPOINT` at a collector you operate. Import the Grafana dashboards listed in A7.
- [ ] Alert on the serving SLOs in `ai-infra-plane/observability/slo.yaml`: availability `0.995` and p95 TTFT `0.75` seconds. Burn-rate alerts are `14.4` over `1h` and `6` over `6h` (`alerts.yaml`, `slo-rules.yaml`).
- [ ] Prod serving canary: `ai-infra-plane/k8s/rollouts/canary-rollout.yaml` plus `analysis-template.yaml`. Abort criteria are error rate `< 0.02` and p95 TTFT `< 0.75`.
- [ ] After any apply, run the A7 checks, then `helm uninstall` and `terraform destroy` in non-production accounts so billable resources do not linger.

## Local validation (no cloud apply)

These are the same checks CI runs. They do not create cloud resources:

```bash
# Architecture 1
cd genai-control-plane
ruff check services evals tests sdk catalog
python -m catalog.validate
pytest -q
python -m evals.runner
helm lint k8s/helm/genai-control-plane
helm lint k8s/helm/genai-control-plane -f k8s/helm/genai-control-plane/values-dev.yaml
helm lint k8s/helm/genai-control-plane -f k8s/helm/genai-control-plane/values-prod.yaml
helm template genai-control-plane k8s/helm/genai-control-plane \
  -f k8s/helm/genai-control-plane/values-prod.yaml \
  | kubeconform -strict -summary -kubernetes-version 1.30.0

# Architecture 2
cd ../ai-infra-plane
ruff check services sandbox sre tests
pytest -q
helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-dev.yaml
helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-staging.yaml
helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-prod.yaml
helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-gpu-vllm.yaml
helm template ai-model-serving k8s/charts/ai-model-serving \
  -f k8s/charts/ai-model-serving/values-prod.yaml \
  | kubeconform -strict -summary -ignore-missing-schemas -kubernetes-version 1.30.0
terraform fmt -check -recursive infra/terraform
for env in dev staging prod; do
  terraform -chdir=infra/terraform/envs/$env init -backend=false -input=false
  terraform -chdir=infra/terraform/envs/$env validate
done
terraform -chdir=infra/terraform/gcp init -backend=false -input=false
terraform -chdir=infra/terraform/gcp validate
```

`kubeconform -ignore-missing-schemas` is required for the serving chart when `values-staging.yaml` or `values-prod.yaml` render the KEDA `ScaledObject` CRD.
