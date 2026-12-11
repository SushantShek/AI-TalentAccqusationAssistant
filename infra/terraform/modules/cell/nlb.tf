# -----------------------------------------------------------------------------
# Network Load Balancer for LiveKit signalling (7880 via TLS 443), RTC-over-TCP (7881)
# and TURN/TLS (443 -> 5349). UDP media bypasses the NLB: LiveKit pods run with host
# networking on the agent-cpu pool nodes, which have public IPs and the UDP range open
# on the node security group. Target registration is done in-cluster by the AWS Load
# Balancer Controller (TargetGroupBinding to these target groups).
# -----------------------------------------------------------------------------

resource "aws_lb" "livekit" {
  name               = "${local.name}-livekit"
  load_balancer_type = "network"
  internal           = false
  subnets            = aws_subnet.public[*].id

  enable_cross_zone_load_balancing = true
  enable_deletion_protection       = var.environment == "prod"

  tags = merge(local.tags, { Name = "${local.name}-livekit" })
}

locals {
  livekit_listeners = {
    signalling = { port = 443, target_port = 7880, protocol = "TCP" }
    rtc_tcp    = { port = 7881, target_port = 7881, protocol = "TCP" }
    turn_udp   = { port = 3478, target_port = 3478, protocol = "UDP" }
  }
}

resource "aws_lb_target_group" "livekit" {
  for_each = local.livekit_listeners

  name        = "${substr(local.name, 0, 20)}-lk-${each.key}"
  port        = each.value.target_port
  protocol    = each.value.protocol
  target_type = "ip"
  vpc_id      = aws_vpc.this.id

  health_check {
    protocol = "TCP"
    port     = "7880"
  }

  tags = local.tags
}

resource "aws_lb_listener" "livekit" {
  for_each = local.livekit_listeners

  load_balancer_arn = aws_lb.livekit.arn
  port              = each.value.port
  protocol          = each.value.protocol

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.livekit[each.key].arn
  }

  tags = local.tags
}
