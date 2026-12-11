# -----------------------------------------------------------------------------
# Security groups. Pods reach data stores only from the node SG; nothing but the NLB
# and LiveKit media ports is reachable from the internet.
# -----------------------------------------------------------------------------

resource "aws_security_group" "vpc_endpoints" {
  name        = "${local.name}-vpce"
  description = "Interface VPC endpoints (KMS, Secrets Manager, STS)"
  vpc_id      = aws_vpc.this.id
  tags        = merge(local.tags, { Name = "${local.name}-vpce" })
}

resource "aws_vpc_security_group_ingress_rule" "vpce_https_from_vpc" {
  security_group_id = aws_security_group.vpc_endpoints.id
  description       = "HTTPS from inside the VPC"
  cidr_ipv4         = var.vpc_cidr
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_security_group" "eks_cluster" {
  name        = "${local.name}-eks-cluster"
  description = "EKS control plane"
  vpc_id      = aws_vpc.this.id
  tags        = merge(local.tags, { Name = "${local.name}-eks-cluster" })
}

resource "aws_security_group" "nodes" {
  name        = "${local.name}-nodes"
  description = "EKS worker nodes (all pools)"
  vpc_id      = aws_vpc.this.id
  tags = merge(local.tags, {
    Name                                  = "${local.name}-nodes"
    "kubernetes.io/cluster/${local.name}" = "owned"
  })
}

resource "aws_vpc_security_group_ingress_rule" "nodes_self" {
  security_group_id            = aws_security_group.nodes.id
  description                  = "Node to node"
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "-1"
}

resource "aws_vpc_security_group_ingress_rule" "nodes_from_cluster" {
  security_group_id            = aws_security_group.nodes.id
  description                  = "Control plane to kubelet / webhooks"
  referenced_security_group_id = aws_security_group.eks_cluster.id
  from_port                    = 1025
  to_port                      = 65535
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "cluster_from_nodes" {
  security_group_id            = aws_security_group.eks_cluster.id
  description                  = "Nodes to API server"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
}

# LiveKit media: UDP range + TCP fallback + TURN/TLS, from anywhere (candidates' browsers).
resource "aws_vpc_security_group_ingress_rule" "nodes_livekit_udp" {
  security_group_id = aws_security_group.nodes.id
  description       = "LiveKit WebRTC media (UDP)"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 50000
  to_port           = 60000
  ip_protocol       = "udp"
}

resource "aws_vpc_security_group_ingress_rule" "nodes_livekit_tcp" {
  security_group_id = aws_security_group.nodes.id
  description       = "LiveKit RTC over TCP (NLB health checks and fallback)"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 7881
  to_port           = 7881
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "nodes_turn_tls" {
  security_group_id = aws_security_group.nodes.id
  description       = "TURN over TLS 443 via NLB (restrictive corporate networks)"
  cidr_ipv4         = var.vpc_cidr
  from_port         = 5349
  to_port           = 5349
  ip_protocol       = "tcp"
}

# Egress: all 443 when no vendor allow-list is given, otherwise only the listed CIDRs
# plus the VPC (endpoints, data stores). DNS/NTP are covered by the VPC rule.
resource "aws_vpc_security_group_egress_rule" "nodes_vpc" {
  security_group_id = aws_security_group.nodes.id
  description       = "Anything inside the VPC"
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "nodes_https_all" {
  count             = length(var.vendor_egress_cidrs) == 0 ? 1 : 0
  security_group_id = aws_security_group.nodes.id
  description       = "HTTPS egress (no vendor allow-list configured)"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "nodes_https_vendors" {
  for_each          = toset(var.vendor_egress_cidrs)
  security_group_id = aws_security_group.nodes.id
  description       = "HTTPS egress to allow-listed vendor"
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "nodes_webrtc_udp" {
  security_group_id = aws_security_group.nodes.id
  description       = "WebRTC media back to candidates"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "udp"
  from_port         = 1024
  to_port           = 65535
}

resource "aws_vpc_security_group_egress_rule" "cluster_all" {
  security_group_id = aws_security_group.eks_cluster.id
  description       = "Control plane egress"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_security_group" "rds" {
  name        = "${local.name}-rds"
  description = "PostgreSQL from EKS nodes only"
  vpc_id      = aws_vpc.this.id
  tags        = merge(local.tags, { Name = "${local.name}-rds" })
}

resource "aws_vpc_security_group_ingress_rule" "rds_from_nodes" {
  security_group_id            = aws_security_group.rds.id
  description                  = "PostgreSQL from nodes"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}

resource "aws_security_group" "redis" {
  name        = "${local.name}-redis"
  description = "Redis from EKS nodes only"
  vpc_id      = aws_vpc.this.id
  tags        = merge(local.tags, { Name = "${local.name}-redis" })
}

resource "aws_vpc_security_group_ingress_rule" "redis_from_nodes" {
  security_group_id            = aws_security_group.redis.id
  description                  = "Redis (TLS) from nodes"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 6379
  to_port                      = 6379
  ip_protocol                  = "tcp"
}
