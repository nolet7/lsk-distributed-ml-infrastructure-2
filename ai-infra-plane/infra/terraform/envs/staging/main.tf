locals {
  name = "ai-infra-${var.environment}"
  tags = {
    Environment = var.environment
    Plane       = "ai-infra-plane"
    ManagedBy   = "terraform"
  }
}

module "vpc" {
  source = "../../modules/vpc"

  name                 = local.name
  cidr_block           = "10.30.0.0/16"
  azs                  = ["${var.region}a", "${var.region}b", "${var.region}c"]
  public_subnet_cidrs  = ["10.30.0.0/20", "10.30.16.0/20", "10.30.32.0/20"]
  private_subnet_cidrs = ["10.30.128.0/20", "10.30.144.0/20", "10.30.160.0/20"]
  enable_nat_gateway   = true
  tags                 = local.tags
}

module "eks" {
  source = "../../modules/eks"

  name                  = local.name
  vpc_id                = module.vpc.vpc_id
  private_subnet_ids    = module.vpc.private_subnet_ids
  cpu_instance_types    = ["m6i.xlarge"]
  cpu_desired_size      = 2
  cpu_min_size          = 2
  cpu_max_size          = 6
  enable_gpu_node_group = false
  tags                  = local.tags
}

module "iam_irsa" {
  source = "../../modules/iam_irsa"

  name              = local.name
  oidc_provider_arn = module.eks.oidc_provider_arn
  oidc_issuer       = module.eks.cluster_oidc_issuer
  namespace         = "ai-infra-staging"
  service_account   = "ai-model-serving"
  tags              = local.tags
}

module "private_endpoints" {
  source = "../../modules/private_endpoints"

  name                    = local.name
  vpc_id                  = module.vpc.vpc_id
  vpc_cidr                = module.vpc.vpc_cidr
  private_subnet_ids      = module.vpc.private_subnet_ids
  private_route_table_ids = module.vpc.private_route_table_ids
  region                  = var.region
  tags                    = local.tags
}
