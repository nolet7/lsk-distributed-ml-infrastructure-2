variable "project_id" {
  description = "GCP project ID. Used only for plan/validate; this module is never applied in CI."
  type        = string
  default     = "ai-infra-plane-dev"
}

variable "region" {
  description = "GCP region for the VPC and GKE cluster."
  type        = string
  default     = "us-central1"
}

variable "name" {
  description = "Name prefix for VPC, GKE, and Workload Identity resources."
  type        = string
  default     = "ai-infra-gke"
}

variable "network_cidr" {
  description = "Primary subnet CIDR."
  type        = string
  default     = "10.40.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary CIDR for GKE pods."
  type        = string
  default     = "10.44.0.0/16"
}

variable "services_cidr" {
  description = "Secondary CIDR for GKE services."
  type        = string
  default     = "10.48.0.0/20"
}

variable "namespace" {
  description = "Kubernetes namespace bound to the serving Google service account."
  type        = string
  default     = "ai-infra-dev"
}

variable "service_account" {
  description = "Kubernetes service account used by model serving."
  type        = string
  default     = "ai-model-serving"
}
