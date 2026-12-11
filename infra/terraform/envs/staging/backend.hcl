# Partial backend configuration for the staging environment (home region us-east-1).
# The bucket and lock table are created once by hand (or a tiny bootstrap stack) and
# shared by every cell workspace of this environment.
bucket         = "interview-agent-terraform-state-staging"
key            = "interview-agent/staging/terraform.tfstate"
region         = "us-east-1"
dynamodb_table = "interview-agent-terraform-locks-staging"
encrypt        = true
