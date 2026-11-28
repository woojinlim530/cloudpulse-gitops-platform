variable "name_prefix" {
  type        = string
  description = "Resource naming prefix (e.g. cloudpulse-prod)"
}

variable "cluster_name" {
  type        = string
  description = "EKS cluster name used for Kubernetes subnet discovery tags"
}

variable "vpc_cidr" {
  type        = string
  default     = "10.20.0.0/16"
  description = "CIDR block for the VPC"
}

variable "availability_zones" {
  type        = list(string)
  description = "List of AWS availability zones"
}

variable "single_nat_gateway" {
  type        = bool
  default     = true
  description = "Use a single NAT gateway for dev cost savings; set false in prod for multi-AZ HA"
}

variable "tags" {
  type        = map(string)
  default     = {}
  description = "Common tags applied to all resources"
}
