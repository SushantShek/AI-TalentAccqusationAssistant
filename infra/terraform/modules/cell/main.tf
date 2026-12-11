data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  name = var.cell_name
  azs  = slice(data.aws_availability_zones.available.names, 0, var.az_count)

  tags = merge(
    {
      "interview-agent/environment" = var.environment
      "interview-agent/cell"        = var.cell_name
      "interview-agent/region"      = var.region
      "ManagedBy"                   = "terraform"
    },
    var.tags,
  )

  # Bucket classes -> names. Everything candidate-related is pinned to this region.
  bucket_names = {
    recordings = "${var.bucket_name_prefix}recordings-${var.region}"
    idv_vault  = "${var.bucket_name_prefix}idv-vault-${var.region}"
    uploads    = "${var.bucket_name_prefix}uploads-${var.region}"
  }

  oidc_issuer_host = replace(aws_eks_cluster.this.identity[0].oidc[0].issuer, "https://", "")
}
