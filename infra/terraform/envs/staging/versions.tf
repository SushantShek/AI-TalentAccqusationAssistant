terraform {
  required_version = ">= 1.9.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
  }

  # Remote state in S3 with DynamoDB locking; one workspace per cell:
  #   terraform init -backend-config=backend.hcl
  #   terraform workspace select -or-create ap-south-1
  #   terraform plan -var-file=ap-south-1.tfvars
  # State key becomes env:/<workspace>/interview-agent/staging/terraform.tfstate.
  backend "s3" {}
}
