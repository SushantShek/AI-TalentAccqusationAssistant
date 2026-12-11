# staging cell: us-east-1
#   terraform workspace select -or-create us-east-1 && terraform plan -var-file=us-east-1.tfvars
region             = "us-east-1"
vpc_cidr           = "10.43.0.0/16"
bucket_name_prefix = "acme-staging-" # change: bucket names are global

# Per-region vendor allow-list (NAT egress). Empty = any 443 egress; fill from the
# vendors' published ranges when the region's compliance review requires it.
vendor_egress_cidrs = []

# Only the home-region cell manages Route 53 and the metadata table.
manage_global = true
zone_id       = "ZXXXXXXXXXXXXX" # hosted zone for staging.interview.example.com
# Filled from the other cells' outputs (module.cell.livekit_nlb_* and the ingress ALB
# created by the AWS Load Balancer Controller) once they exist.
cells = {}
