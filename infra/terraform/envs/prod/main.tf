locals {
  # ap-south-1 -> aps1, eu-central-1 -> euc1, us-east-1 -> use1
  region_short = join("", [
    substr(split("-", var.region)[0], 0, 2),
    substr(split("-", var.region)[1], 0, 1),
    split("-", var.region)[2],
  ])
  cell_name = "ia-${var.environment}-${local.region_short}"
}

module "cell" {
  source = "../../modules/cell"

  environment        = var.environment
  region             = var.region
  cell_name          = local.cell_name
  bucket_name_prefix = var.bucket_name_prefix

  vpc_cidr            = var.vpc_cidr
  single_nat_gateway  = false
  vendor_egress_cidrs = var.vendor_egress_cidrs

  rds_instance_class      = "db.r7g.xlarge"
  rds_deletion_protection = true

  node_groups = var.node_groups == null ? {
    general = {
      instance_types = ["m7i.xlarge"]
      min_size       = 3
      max_size       = 10
      desired_size   = 3
      disk_size      = 80
      labels         = { "interview-agent/pool" = "general" }
      taints         = []
    }
    agent-cpu = {
      instance_types = ["c7i.2xlarge"]
      min_size       = 1
      max_size       = 30
      desired_size   = 2
      disk_size      = 80
      labels         = { "interview-agent/pool" = "agent-cpu" }
      taints         = [{ key = "interview-agent/pool", value = "agent-cpu", effect = "NO_SCHEDULE" }]
    }
    integrity = {
      instance_types = ["c7i.xlarge"]
      min_size       = 1
      max_size       = 10
      desired_size   = 1
      disk_size      = 80
      labels         = { "interview-agent/pool" = "integrity" }
      taints         = [{ key = "interview-agent/pool", value = "integrity", effect = "NO_SCHEDULE" }]
    }
  } : var.node_groups
}

module "global" {
  source = "../../modules/global"
  count  = var.manage_global ? 1 : 0

  providers = {
    aws = aws.global
  }

  environment = var.environment
  domain      = var.domain
  zone_id     = var.zone_id
  cells       = var.cells
  metadata_replica_regions = [
    for r in keys(var.cells) : r if r != var.global_region
  ]
}
