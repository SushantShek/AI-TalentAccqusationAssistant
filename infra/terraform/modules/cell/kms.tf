# -----------------------------------------------------------------------------
# KMS: one customer-managed key per bucket class (recordings, idv-vault, uploads) plus a
# `data` key for RDS, ElastiCache, EBS and EKS secrets. The ID vault key has the
# tightest policy: only the api and worker roles may decrypt; the agent may only encrypt
# (it writes ID frames, never reads them back).
# -----------------------------------------------------------------------------

locals {
  account_root = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root"

  kms_key_classes = {
    recordings = "Recordings, transcripts and audit exports for ${var.region}"
    idv_vault  = "ID document and selfie frames for ${var.region}"
    uploads    = "Topic sheets and resumes for ${var.region}"
    data       = "RDS, ElastiCache, EBS and EKS secrets for ${var.region}"
  }

  # Which IRSA roles may use which key. ARNs are derived from the role names (IAM ARNs are
  # deterministic) instead of referencing aws_iam_role.irsa, because the roles depend on the
  # EKS OIDC provider, the cluster depends on the data key, and the key policy would
  # otherwise form a cycle.
  irsa_role_arns = {
    for k in ["api", "worker", "agent"] :
    k => "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:role/${local.name}-${k}"
  }

  kms_decrypt_roles = {
    recordings = [local.irsa_role_arns["api"], local.irsa_role_arns["worker"], local.irsa_role_arns["agent"]]
    idv_vault  = [local.irsa_role_arns["api"], local.irsa_role_arns["worker"]]
    uploads    = [local.irsa_role_arns["api"], local.irsa_role_arns["worker"], local.irsa_role_arns["agent"]]
    data       = [local.irsa_role_arns["api"], local.irsa_role_arns["worker"], local.irsa_role_arns["agent"]]
  }
  kms_encrypt_only_roles = {
    recordings = []
    idv_vault  = [local.irsa_role_arns["agent"]]
    uploads    = []
    data       = []
  }
}

data "aws_iam_policy_document" "kms" {
  for_each = local.kms_key_classes

  # Account root keeps administrative control (prevents an unmanageable key).
  statement {
    sid       = "AccountAdministration"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = [local.account_root]
    }
  }

  statement {
    sid       = "AllowUseByWorkloads"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = local.kms_decrypt_roles[each.key]
    }
  }

  dynamic "statement" {
    for_each = length(local.kms_encrypt_only_roles[each.key]) > 0 ? [1] : []
    content {
      sid       = "AllowEncryptOnly"
      actions   = ["kms:Encrypt", "kms:GenerateDataKey*", "kms:DescribeKey"]
      resources = ["*"]
      principals {
        type        = "AWS"
        identifiers = local.kms_encrypt_only_roles[each.key]
      }
    }
  }

  # AWS services that encrypt on our behalf in this account/region.
  statement {
    sid       = "AllowAwsServices"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey", "kms:CreateGrant"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com", "rds.amazonaws.com", "elasticache.amazonaws.com", "eks.amazonaws.com", "ec2.amazonaws.com", "logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "kms:CallerAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_kms_key" "this" {
  for_each = local.kms_key_classes

  description             = each.value
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.kms[each.key].json
  tags                    = merge(local.tags, { "interview-agent/key-class" = each.key })
}

resource "aws_kms_alias" "this" {
  for_each      = local.kms_key_classes
  name          = "alias/${local.name}-${replace(each.key, "_", "-")}"
  target_key_id = aws_kms_key.this[each.key].key_id
}

