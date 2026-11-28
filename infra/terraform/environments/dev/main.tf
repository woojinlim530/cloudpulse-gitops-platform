terraform {
  required_version = ">= 1.8.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }

  # Remote state with S3 encryption + DynamoDB locking (bootstrap bucket first)
  # backend "s3" {
  #   bucket         = "cloudpulse-tfstate-dev"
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

locals {
  cluster_name = "cloudpulse-dev"
  common_tags = {
    Project     = "cloudpulse-gitops-platform"
    Environment = "dev"
    ManagedBy   = "terraform"
  }
}

module "vpc" {
  source = "../../modules/vpc"

  name_prefix        = "cloudpulse-dev"
  cluster_name       = local.cluster_name
  vpc_cidr           = "10.10.0.0/16"
  availability_zones = ["us-west-2a", "us-west-2b"]
  single_nat_gateway = true
  tags               = local.common_tags
}

module "eks" {
  source = "../../modules/eks"

  cluster_name        = local.cluster_name
  kubernetes_version  = "1.31"
  private_subnet_ids  = module.vpc.private_subnet_ids
  node_instance_types = ["t3.medium"]
  capacity_type       = "SPOT"
  desired_size        = 2
  min_size            = 1
  max_size            = 4
  tags                = local.common_tags
}

output "eks_cluster_endpoint" {
  value = module.eks.cluster_endpoint
}
