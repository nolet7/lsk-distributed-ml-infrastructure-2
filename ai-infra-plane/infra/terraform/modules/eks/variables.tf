variable "name" {
  description = "EKS cluster name."
  type        = string
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.30"
}

variable "vpc_id" {
  description = "VPC identifier."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnets for the control plane and node groups."
  type        = list(string)
}

variable "cpu_instance_types" {
  description = "CPU node group instance types."
  type        = list(string)
  default     = ["m6i.large"]
}

variable "cpu_desired_size" {
  description = "Desired CPU node count."
  type        = number
  default     = 2
}

variable "cpu_min_size" {
  description = "Minimum CPU node count."
  type        = number
  default     = 1
}

variable "cpu_max_size" {
  description = "Maximum CPU node count."
  type        = number
  default     = 4
}

variable "enable_gpu_node_group" {
  description = "Create an optional GPU node group definition. CI never applies this module."
  type        = bool
  default     = false
}

variable "gpu_instance_types" {
  description = "GPU node group instance types."
  type        = list(string)
  default     = ["g5.xlarge"]
}

variable "tags" {
  description = "Tags applied to EKS resources."
  type        = map(string)
  default     = {}
}
