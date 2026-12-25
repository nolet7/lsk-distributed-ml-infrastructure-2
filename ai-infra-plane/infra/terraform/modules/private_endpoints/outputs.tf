output "s3_endpoint_id" {
  description = "S3 gateway endpoint identifier."
  value       = aws_vpc_endpoint.s3.id
}

output "interface_endpoint_ids" {
  description = "Interface endpoint identifiers keyed by service."
  value       = { for name, endpoint in aws_vpc_endpoint.interface : name => endpoint.id }
}

output "endpoint_security_group_id" {
  description = "Security group attached to interface endpoints."
  value       = aws_security_group.endpoints.id
}
