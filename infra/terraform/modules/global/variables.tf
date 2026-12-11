# -----------------------------------------------------------------------------
# Global layer (docs/DESIGN.md section 17 "Global layer"): Route 53 latency routing for
# the candidate app and console, a region-pinned join hostname per cell, and the
# candidate-id -> region metadata table. Lives in the home region; applied once per
# environment, not per cell.
# -----------------------------------------------------------------------------

variable "environment" {
  type = string
}

variable "zone_id" {
  description = "Route 53 hosted zone id for var.domain (managed outside this module)."
  type        = string
}

variable "domain" {
  description = "Base domain, e.g. interview.example.com (staging: staging.interview.example.com)."
  type        = string
}

variable "cells" {
  description = "Per-cell ingress endpoints: region -> ALB/NLB DNS name and hosted zone id (from module.cell outputs)."
  type = map(object({
    ingress_dns_name = string
    ingress_zone_id  = string
    livekit_dns_name = string
    livekit_zone_id  = string
  }))
}

variable "metadata_replica_regions" {
  description = "Regions that receive a read replica of the candidate-region index (DynamoDB global table)."
  type        = list(string)
  default     = []
}

variable "tags" {
  type    = map(string)
  default = {}
}
