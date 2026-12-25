variable "name" {
  description = "Name prefix for VPC endpoints."
  type        = string
}

variable "vpc_id" {
  description = "VPC identifier."
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR used by the endpoint security group."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnets for interface endpoints."
  type        = list(string)
}

variable "private_route_table_ids" {
  description = "Private route tables for the S3 gateway endpoint."
  type        = list(string)
}

variable "region" {
  description = "AWS region used to build service endpoint names."
  type        = string
}

variable "tags" {
  description = "Tags applied to endpoint resources."
  type        = map(string)
  default     = {}
}
