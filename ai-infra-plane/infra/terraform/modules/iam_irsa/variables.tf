variable "name" {
  description = "IAM role name prefix."
  type        = string
}

variable "oidc_provider_arn" {
  description = "EKS OIDC provider ARN."
  type        = string
}

variable "oidc_issuer" {
  description = "EKS OIDC issuer URL."
  type        = string
}

variable "namespace" {
  description = "Kubernetes namespace for the serving service account."
  type        = string
  default     = "ai-infra"
}

variable "service_account" {
  description = "Kubernetes service account bound to the IRSA role."
  type        = string
  default     = "ai-model-serving"
}

variable "tags" {
  description = "Tags applied to IAM resources."
  type        = map(string)
  default     = {}
}
