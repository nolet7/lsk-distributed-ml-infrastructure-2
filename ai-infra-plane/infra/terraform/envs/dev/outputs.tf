output "vpc_id" {
  value = module.vpc.vpc_id
}

output "cluster_name" {
  value = module.eks.cluster_name
}

output "serving_irsa_role_arn" {
  value = module.iam_irsa.role_arn
}

output "s3_endpoint_id" {
  value = module.private_endpoints.s3_endpoint_id
}
