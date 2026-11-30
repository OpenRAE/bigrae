terraform {
  # The deploy command supplies bucket, key, and region at init time from the
  # deployment input bundle.
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }

  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Environment = var.environment
      Project     = "shifter"
      ManagedBy   = "terraform"
    }
  }
}
