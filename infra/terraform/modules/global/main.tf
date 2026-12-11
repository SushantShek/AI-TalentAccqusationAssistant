locals {
  tags = merge({
    "interview-agent/environment" = var.environment
    "interview-agent/layer"       = "global"
    "ManagedBy"                   = "terraform"
  }, var.tags)
}

# ---- Route 53: latency-based routing for candidate app and console ----------------

resource "aws_route53_health_check" "cell" {
  for_each = var.cells

  fqdn              = each.value.ingress_dns_name
  port              = 443
  type              = "HTTPS"
  resource_path     = "/healthz"
  failure_threshold = 3
  request_interval  = 30
  tags              = merge(local.tags, { Name = "${var.environment}-${each.key}" })
}

# candidate.<domain> and console.<domain>: latency routing across cells.
resource "aws_route53_record" "latency" {
  for_each = merge([
    for app in ["candidate", "console", "api"] : {
      for region, cell in var.cells : "${app}/${region}" => { app = app, region = region, cell = cell }
    }
  ]...)

  zone_id         = var.zone_id
  name            = "${each.value.app}.${var.domain}"
  type            = "A"
  set_identifier  = each.value.region
  health_check_id = aws_route53_health_check.cell[each.value.region].id

  latency_routing_policy {
    region = each.value.region
  }

  alias {
    name                   = each.value.cell.ingress_dns_name
    zone_id                = each.value.cell.ingress_zone_id
    evaluate_target_health = true
  }
}

# Region-pinned hostnames used by join links: <region>.join.<domain> and
# <region>.livekit.<domain>. A candidate in India never lands in Frankfurt.
resource "aws_route53_record" "join_pinned" {
  for_each = var.cells

  zone_id = var.zone_id
  name    = "${each.key}.join.${var.domain}"
  type    = "A"

  alias {
    name                   = each.value.ingress_dns_name
    zone_id                = each.value.ingress_zone_id
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "livekit_pinned" {
  for_each = var.cells

  zone_id = var.zone_id
  name    = "${each.key}.livekit.${var.domain}"
  type    = "A"

  alias {
    name                   = each.value.livekit_dns_name
    zone_id                = each.value.livekit_zone_id
    evaluate_target_health = false
  }
}

# ---- Candidate-id -> region index (placeholder) --------------------------------------
# Holds only (candidate_id, region, requisition_id, created_at): a pointer, never data.
# A recruiter searching across regions gets the pointer and is redirected to the cell.

resource "aws_kms_key" "metadata" {
  description         = "Interview Agent ${var.environment} global metadata table"
  enable_key_rotation = true
  tags                = local.tags
}

resource "aws_dynamodb_table" "candidate_region_index" {
  name         = "interview-agent-${var.environment}-candidate-region-index"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "candidate_id"

  attribute {
    name = "candidate_id"
    type = "S"
  }

  attribute {
    name = "requisition_id"
    type = "S"
  }

  global_secondary_index {
    name            = "by-requisition"
    projection_type = "ALL"
    key_schema {
      attribute_name = "requisition_id"
      key_type       = "HASH"
    }
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.metadata.arn
  }

  point_in_time_recovery {
    enabled = true
  }

  stream_enabled   = length(var.metadata_replica_regions) > 0
  stream_view_type = length(var.metadata_replica_regions) > 0 ? "NEW_AND_OLD_IMAGES" : null

  dynamic "replica" {
    for_each = toset(var.metadata_replica_regions)
    content {
      region_name            = replica.value
      point_in_time_recovery = true
    }
  }

  deletion_protection_enabled = var.environment == "prod"
  tags                        = local.tags
}
