variable "environment" {
  type    = string
  default = "staging"
}

variable "region" {
  description = "Cell region; set per *.tfvars (ap-south-1, eu-central-1, us-east-1)."
  type        = string
}

variable "global_region" {
  description = "Home region for the global layer."
  type        = string
  default     = "us-east-1"
}

variable "manage_global" {
  description = "Apply the global layer from this workspace (only the home-region cell sets true)."
  type        = bool
  default     = false
}

variable "vpc_cidr" {
  type = string
}

variable "bucket_name_prefix" {
  description = "Globally unique prefix for bucket names (e.g. acme-staging-)."
  type        = string
}

variable "vendor_egress_cidrs" {
  type    = list(string)
  default = []
}

variable "domain" {
  type    = string
  default = "staging.interview.example.com"
}

variable "zone_id" {
  description = "Route 53 hosted zone for var.domain (only needed when manage_global = true)."
  type        = string
  default     = ""
}

variable "cells" {
  description = "Ingress endpoints of every cell, for the global layer (only when manage_global = true)."
  type = map(object({
    ingress_dns_name = string
    ingress_zone_id  = string
    livekit_dns_name = string
    livekit_zone_id  = string
  }))
  default = {}
}

variable "node_groups" {
  description = "Override the cell module node groups (see modules/cell/variables.tf); null keeps the module defaults."
  type        = any
  default     = null
}
