output "vpc_id" {
  value = aws_vpc.this.id
}

output "private_subnet_ids" {
  value = aws_subnet.private[*].id
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}

output "eks_cluster_name" {
  value = aws_eks_cluster.this.name
}

output "eks_cluster_endpoint" {
  value = aws_eks_cluster.this.endpoint
}

output "eks_oidc_provider_arn" {
  value = aws_iam_openid_connect_provider.eks.arn
}

output "irsa_role_arns" {
  description = "IAM role ARNs to put on the chart's serviceAccounts (api, worker, agent)."
  value       = { for k, r in aws_iam_role.irsa : k => r.arn }
}

output "rds_endpoint" {
  value = aws_db_instance.this.address
}

output "rds_master_secret_arn" {
  value = aws_db_instance.this.master_user_secret[0].secret_arn
}

output "redis_primary_endpoint" {
  value = aws_elasticache_replication_group.this.primary_endpoint_address
}

output "bucket_names" {
  value = { for k, b in aws_s3_bucket.this : k => b.bucket }
}

output "kms_key_arns" {
  value = { for k, key in aws_kms_key.this : k => key.arn }
}

output "livekit_nlb_dns_name" {
  value = aws_lb.livekit.dns_name
}

output "livekit_nlb_zone_id" {
  value = aws_lb.livekit.zone_id
}

output "node_security_group_id" {
  value = aws_security_group.nodes.id
}
