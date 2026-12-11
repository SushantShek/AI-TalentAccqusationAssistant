# staging cell: eu-central-1
#   terraform workspace select -or-create eu-central-1 && terraform plan -var-file=eu-central-1.tfvars
region             = "eu-central-1"
vpc_cidr           = "10.42.0.0/16"
bucket_name_prefix = "acme-staging-" # change: bucket names are global

# Per-region vendor allow-list (NAT egress). Empty = any 443 egress; fill from the
# vendors' published ranges when the region's compliance review requires it.
vendor_egress_cidrs = []

# Only the home-region cell manages Route 53 and the metadata table.
manage_global = false
