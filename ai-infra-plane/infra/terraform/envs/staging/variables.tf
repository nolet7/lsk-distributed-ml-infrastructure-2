variable "region" {
  description = "AWS region for the paved-road stack."
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "staging"
}
