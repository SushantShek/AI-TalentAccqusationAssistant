provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "interview-agent"
      Environment = var.environment
      Cell        = local.cell_name
    }
  }
}

# Global layer (Route 53, metadata table) always lives in the home region.
provider "aws" {
  alias  = "global"
  region = var.global_region

  default_tags {
    tags = {
      Project     = "interview-agent"
      Environment = var.environment
      Layer       = "global"
    }
  }
}
