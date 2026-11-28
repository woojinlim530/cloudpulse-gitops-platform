terraform {
  required_version = ">= 1.8.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }

  # Remote state with S3 encryption + DynamoDB locking
  # backend "s3" {
  #   bucket         = "cloudpulse-tfstate-prod"
  #   key            = "eks/terraform.tfstate"
  #   region         = "us-west-2"
  #   dynamodb_table = "cloudpulse-tfstate-locks"
  #   encrypt        = true
  # }
}

provider "aws" {
  region = var.aws_region
}

variable "aws_region" {
  type    = string
  default = "us-west-2"
}

variable "allowed_admin_cidrs" {
  type        = list(string)
  default     = ["10.20.0.0/16"]
  description = "Restrict EKS public API access to corporate VPN / bastion CIDRs in production"
}

locals {
  cluster_name = "cloudpulse-prod"
  common_tags = {
    Project     = "cloudpulse-gitops-platform"
    Environment = "prod"
    ManagedBy   = "terraform"
    CostCenter  = "platform-engineering"
  }
}

module "vpc" {
  source = "../../modules/vpc"

  name_prefix        = "cloudpulse-prod"
  cluster_name       = local.cluster_name
  vpc_cidr           = "10.20.0.0/16"
  availability_zones = ["us-west-2a", "us-west-2b", "us-west-2c"]
  single_nat_gateway = false
  tags               = local.common_tags
}

module "eks" {
  source = "../../modules/eks"

  cluster_name           = local.cluster_name
  kubernetes_version     = "1.31"
  private_subnet_ids     = module.vpc.private_subnet_ids
  node_instance_types    = ["m6i.large"]
  capacity_type          = "ON_DEMAND"
  desired_size           = 3
  min_size               = 3
  max_size               = 10
  endpoint_public_access = false
  public_access_cidrs    = var.allowed_admin_cidrs
  tags                   = local.common_tags
}

output "eks_cluster_endpoint" {
  value = module.eks.cluster_endpoint
}
