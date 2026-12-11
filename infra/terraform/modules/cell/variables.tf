# -----------------------------------------------------------------------------
# Regional cell: everything in docs/DESIGN.md section 17 "Regional cell".
# One instance of this module per serving region; state per cell (workspace).
# -----------------------------------------------------------------------------

variable "environment" {
  description = "Deployment environment: staging or prod."
  type        = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "environment must be staging or prod."
  }
}

variable "region" {
  description = "AWS region this cell serves (ap-south-1, eu-central-1, us-east-1, ...)."
  type        = string
}

variable "cell_name" {
  description = "Short name used in resource names and tags, e.g. ia-prod-aps1."
  type        = string
}

variable "bucket_name_prefix" {
  description = "Global-uniqueness prefix for bucket names: <prefix>recordings-<region> etc. Include a trailing dash."
  type        = string
  default     = ""
}

# ---- networking -------------------------------------------------------------

variable "vpc_cidr" {
  description = "CIDR of the cell VPC."
  type        = string
  default     = "10.40.0.0/16"
}

variable "az_count" {
  description = "Number of availability zones to spread subnets over."
  type        = number
  default     = 3
}

variable "single_nat_gateway" {
  description = "One NAT gateway for the cell (staging) instead of one per AZ (prod)."
  type        = bool
  default     = false
}

variable "interface_endpoint_services" {
  description = "Interface VPC endpoints to create (S3 is always a gateway endpoint)."
  type        = list(string)
  default     = ["kms", "secretsmanager", "sts"]
}

variable "vendor_egress_cidrs" {
  description = "Allow-listed vendor CIDRs for NAT egress (STT/TTS/LLM/IDV). Empty = allow all 443 egress; tighten per region."
  type        = list(string)
  default     = []
}

# ---- EKS ------------------------------------------------------------------------

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.31"
}

variable "node_groups" {
  description = "Managed node groups: general (API, workers, console), agent-cpu (LiveKit agent workers), integrity (face/audio heuristics)."
  type = map(object({
    instance_types = list(string)
    min_size       = number
    max_size       = number
    desired_size   = number
    disk_size      = number
    labels         = map(string)
    taints = list(object({
      key    = string
      value  = string
      effect = string
    }))
  }))
  default = {
    general = {
      instance_types = ["m7i.xlarge"]
      min_size       = 2
      max_size       = 10
      desired_size   = 3
      disk_size      = 80
      labels         = { "interview-agent/pool" = "general" }
      taints         = []
    }
    agent-cpu = {
      instance_types = ["c7i.2xlarge"]
      min_size       = 1
      max_size       = 20
      desired_size   = 2
      disk_size      = 80
      labels         = { "interview-agent/pool" = "agent-cpu" }
      taints = [{
        key    = "interview-agent/pool"
        value  = "agent-cpu"
        effect = "NO_SCHEDULE"
      }]
    }
    integrity = {
      instance_types = ["c7i.xlarge"]
      min_size       = 1
      max_size       = 10
      desired_size   = 1
      disk_size      = 80
      labels         = { "interview-agent/pool" = "integrity" }
      taints = [{
        key    = "interview-agent/pool"
        value  = "integrity"
        effect = "NO_SCHEDULE"
      }]
    }
  }
}

variable "k8s_namespace" {
  description = "Namespace the Helm chart is installed into (IRSA trust policies)."
  type        = string
  default     = "interview-agent"
}

variable "irsa_service_accounts" {
  description = "Kubernetes service account names that receive IAM roles (must match the Helm chart)."
  type = object({
    api    = string
    worker = string
    agent  = string
  })
  default = {
    api    = "interview-agent-api"
    worker = "interview-agent-worker"
    agent  = "interview-agent-agent"
  }
}

# ---- data stores ------------------------------------------------------------

variable "rds_instance_class" {
  type    = string
  default = "db.r7g.large"
}

variable "rds_allocated_storage_gb" {
  type    = number
  default = 200
}

variable "rds_max_allocated_storage_gb" {
  type    = number
  default = 1000
}

variable "rds_backup_retention_days" {
  type    = number
  default = 14
}

variable "rds_deletion_protection" {
  type    = bool
  default = true
}

variable "redis_node_type" {
  type    = string
  default = "cache.r7g.large"
}

variable "redis_num_nodes" {
  description = "Primary + replicas (cluster mode disabled, Multi-AZ needs >= 2)."
  type        = number
  default     = 2
}

# ---- retention (docs/DESIGN.md section 12) ------------------------------------

variable "recordings_retention_days" {
  description = "Delete recordings this many days after creation (90 days after requisition close by default; the retention sweep handles the close-relative part)."
  type        = number
  default     = 90
}

variable "idv_retention_days" {
  description = "Delete ID images and selfie frames after this many days."
  type        = number
  default     = 90
}

variable "uploads_retention_days" {
  description = "Delete topic sheets and resumes after this many days (24 months)."
  type        = number
  default     = 730
}

variable "audit_retention_days" {
  description = "Keep audit exports (audit/ prefix, Object Lock COMPLIANCE) for this many days (7 years)."
  type        = number
  default     = 2557
}

variable "audit_default_object_lock_days" {
  description = <<-EOT
    Bucket-level Object Lock default retention (COMPLIANCE) for the recordings bucket, in days.
    S3 default retention is bucket-wide and cannot be scoped to the audit/ prefix, so this is
    null by default: the audit exporter sets COMPLIANCE mode + retain-until-date per object it
    writes under audit/ (which requires only object_lock_enabled on the bucket). Set a number
    to also lock every recording for that many days.
  EOT
  type        = number
  default     = null
}

variable "tags" {
  description = "Extra tags applied to every resource."
  type        = map(string)
  default     = {}
}
