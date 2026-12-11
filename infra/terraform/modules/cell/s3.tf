# -----------------------------------------------------------------------------
# S3: recordings-<region>, idv-vault-<region>, uploads-<region>.
# SSE-KMS with the class CMK, versioning, public access blocked, TLS-only bucket policy,
# lifecycle rules implementing the retention defaults (docs/DESIGN.md section 12).
#
# Object Lock: the recordings bucket is created with object_lock_enabled (immutable after
# creation). S3 default retention is bucket-wide, so the `audit/` prefix is locked by the
# nightly audit exporter setting COMPLIANCE mode + retain-until-date on each object it
# writes; `var.audit_default_object_lock_days` can additionally set a bucket-wide default.
# -----------------------------------------------------------------------------

locals {
  buckets = {
    recordings = {
      name        = local.bucket_names.recordings
      kms_key_arn = aws_kms_key.this["recordings"].arn
      object_lock = true
    }
    idv_vault = {
      name        = local.bucket_names.idv_vault
      kms_key_arn = aws_kms_key.this["idv_vault"].arn
      object_lock = false
    }
    uploads = {
      name        = local.bucket_names.uploads
      kms_key_arn = aws_kms_key.this["uploads"].arn
      object_lock = false
    }
  }
}

resource "aws_s3_bucket" "this" {
  for_each = local.buckets

  bucket              = each.value.name
  object_lock_enabled = each.value.object_lock
  force_destroy       = false
  tags                = merge(local.tags, { "interview-agent/bucket-class" = each.key })
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = local.buckets
  bucket   = aws_s3_bucket.this[each.key].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = local.buckets
  bucket   = aws_s3_bucket.this[each.key].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = each.value.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = local.buckets
  bucket                  = aws_s3_bucket.this[each.key].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = local.buckets
  bucket   = aws_s3_bucket.this[each.key].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

data "aws_iam_policy_document" "bucket" {
  for_each = local.buckets

  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.this[each.key].arn,
      "${aws_s3_bucket.this[each.key].arn}/*",
    ]
    principals {
      type        = "AWS"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  statement {
    sid       = "DenyUnencryptedUploads"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.this[each.key].arn}/*"]
    principals {
      type        = "AWS"
      identifiers = ["*"]
    }
    condition {
      test     = "StringNotEquals"
      variable = "s3:x-amz-server-side-encryption"
      values   = ["aws:kms"]
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  for_each   = local.buckets
  bucket     = aws_s3_bucket.this[each.key].id
  policy     = data.aws_iam_policy_document.bucket[each.key].json
  depends_on = [aws_s3_bucket_public_access_block.this]
}

# Optional bucket-wide default retention for the recordings bucket (see header note).
resource "aws_s3_bucket_object_lock_configuration" "recordings" {
  count  = var.audit_default_object_lock_days == null ? 0 : 1
  bucket = aws_s3_bucket.this["recordings"].id

  rule {
    default_retention {
      mode = "COMPLIANCE"
      days = var.audit_default_object_lock_days
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

# ---- lifecycle / retention ------------------------------------------------------

resource "aws_s3_bucket_lifecycle_configuration" "recordings" {
  bucket = aws_s3_bucket.this["recordings"].id

  # audit/ exports: keep 7 years (Object Lock prevents earlier deletion anyway).
  rule {
    id     = "audit-exports"
    status = "Enabled"
    filter {
      prefix = "audit/"
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }
    expiration {
      days = var.audit_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = var.audit_retention_days
    }
  }

  # Everything else in the bucket: recordings and transcript JSON.
  rule {
    id     = "recordings"
    status = "Enabled"
    filter {
      prefix = "recordings/"
    }
    expiration {
      days = var.recordings_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 2
    }
  }

  rule {
    id     = "transcripts"
    status = "Enabled"
    filter {
      prefix = "transcripts/"
    }
    expiration {
      days = var.uploads_retention_days # transcripts and reports: 24 months
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "idv_vault" {
  bucket = aws_s3_bucket.this["idv_vault"].id

  rule {
    id     = "idv-frames"
    status = "Enabled"
    filter {
      prefix = ""
    }
    expiration {
      days = var.idv_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = 1
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "uploads" {
  bucket = aws_s3_bucket.this["uploads"].id

  rule {
    id     = "uploads"
    status = "Enabled"
    filter {
      prefix = ""
    }
    expiration {
      days = var.uploads_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 2
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}
