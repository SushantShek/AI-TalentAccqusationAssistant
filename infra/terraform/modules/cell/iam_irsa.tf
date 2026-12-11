# -----------------------------------------------------------------------------
# IRSA roles for the api, worker and agent service accounts. No static credentials in
# pods: each role trusts only its own Kubernetes service account in the chart namespace.
# -----------------------------------------------------------------------------

locals {
  irsa_roles = {
    api    = var.irsa_service_accounts.api
    worker = var.irsa_service_accounts.worker
    agent  = var.irsa_service_accounts.agent
  }

  secrets_prefix = "arn:${data.aws_partition.current.partition}:secretsmanager:${var.region}:${data.aws_caller_identity.current.account_id}:secret:interview-agent/${var.environment}/${var.region}/"

  # Bucket access per workload. The agent writes recordings/ID frames but never reads
  # the ID vault; the API issues pre-signed URLs and therefore needs GetObject.
  s3_access = {
    api = {
      read_write = ["recordings", "idv_vault", "uploads"]
      write_only = []
    }
    worker = {
      read_write = ["recordings", "idv_vault", "uploads"]
      write_only = []
    }
    agent = {
      read_write = ["recordings", "uploads"]
      write_only = ["idv_vault"]
    }
  }
}

data "aws_iam_policy_document" "irsa_assume" {
  for_each = local.irsa_roles

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.eks.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_issuer_host}:sub"
      values   = ["system:serviceaccount:${var.k8s_namespace}:${each.value}"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_issuer_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "irsa" {
  for_each           = local.irsa_roles
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.irsa_assume[each.key].json
  tags               = merge(local.tags, { "interview-agent/workload" = each.key })
}

data "aws_iam_policy_document" "irsa" {
  for_each = local.irsa_roles

  statement {
    sid       = "ListBuckets"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [for b in concat(local.s3_access[each.key].read_write, local.s3_access[each.key].write_only) : aws_s3_bucket.this[b].arn]
  }

  dynamic "statement" {
    for_each = length(local.s3_access[each.key].read_write) > 0 ? [1] : []
    content {
      sid       = "ReadWriteObjects"
      actions   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:GetObjectRetention", "s3:PutObjectRetention"]
      resources = [for b in local.s3_access[each.key].read_write : "${aws_s3_bucket.this[b].arn}/*"]
    }
  }

  dynamic "statement" {
    for_each = length(local.s3_access[each.key].write_only) > 0 ? [1] : []
    content {
      sid       = "WriteOnlyObjects"
      actions   = ["s3:PutObject", "s3:AbortMultipartUpload"]
      resources = [for b in local.s3_access[each.key].write_only : "${aws_s3_bucket.this[b].arn}/*"]
    }
  }

  statement {
    sid       = "ReadVendorSecrets"
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
    resources = ["${local.secrets_prefix}*"]
  }

  statement {
    sid       = "UseKmsKeys"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey*", "kms:DescribeKey"]
    resources = [for k in aws_kms_key.this : k.arn]
    # Effective permissions are the intersection with each key policy (kms.tf), which is
    # where the agent is reduced to encrypt-only on the ID vault key.
  }

  statement {
    sid       = "ReadRdsMasterSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_db_instance.this.master_user_secret[0].secret_arn]
  }
}

resource "aws_iam_role_policy" "irsa" {
  for_each = local.irsa_roles
  name     = "${local.name}-${each.key}"
  role     = aws_iam_role.irsa[each.key].id
  policy   = data.aws_iam_policy_document.irsa[each.key].json
}
