output "cell" {
  description = "Cell outputs (cluster, data stores, buckets, IRSA roles, NLB)."
  value = {
    eks_cluster_name       = module.cell.eks_cluster_name
    eks_cluster_endpoint   = module.cell.eks_cluster_endpoint
    irsa_role_arns         = module.cell.irsa_role_arns
    rds_endpoint           = module.cell.rds_endpoint
    redis_primary_endpoint = module.cell.redis_primary_endpoint
    bucket_names           = module.cell.bucket_names
    kms_key_arns           = module.cell.kms_key_arns
    livekit_nlb_dns_name   = module.cell.livekit_nlb_dns_name
    livekit_nlb_zone_id    = module.cell.livekit_nlb_zone_id
  }
}

output "global" {
  value = var.manage_global ? module.global[0].hostnames : null
}
