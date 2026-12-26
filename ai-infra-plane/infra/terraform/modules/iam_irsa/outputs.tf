output "role_arn" {
  description = "IRSA role ARN annotated on the serving service account."
  value       = aws_iam_role.serving.arn
}

output "role_name" {
  description = "IRSA role name."
  value       = aws_iam_role.serving.name
}
