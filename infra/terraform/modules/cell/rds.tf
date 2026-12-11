# -----------------------------------------------------------------------------
# Amazon RDS for PostgreSQL 16, Multi-AZ, encrypted with the cell data CMK.
#
# pgvector: on RDS for PostgreSQL 16 the extension ships with the engine and needs no
# parameter-group change; the first migration runs `CREATE EXTENSION IF NOT EXISTS vector`
# (same as infra/postgres/init.sql locally). Row-level security policies are applied by
# Alembic migrations, not here.
# -----------------------------------------------------------------------------

resource "aws_db_subnet_group" "this" {
  name       = "${local.name}-db"
  subnet_ids = aws_subnet.private[*].id
  tags       = merge(local.tags, { Name = "${local.name}-db" })
}

resource "aws_db_parameter_group" "postgres16" {
  name        = "${local.name}-postgres16"
  family      = "postgres16"
  description = "Interview Agent PostgreSQL 16 (TLS required, slow query log)"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }

  # pgvector: no entry needed (not a shared_preload_libraries extension).

  tags = local.tags
}

resource "aws_db_instance" "this" {
  identifier = "${local.name}-postgres"

  engine                      = "postgres"
  engine_version              = "16"
  auto_minor_version_upgrade  = true
  allow_major_version_upgrade = false
  instance_class              = var.rds_instance_class

  allocated_storage     = var.rds_allocated_storage_gb
  max_allocated_storage = var.rds_max_allocated_storage_gb
  storage_type          = "gp3"
  storage_encrypted     = true
  kms_key_id            = aws_kms_key.this["data"].arn

  db_name  = "interview"
  username = "interview"
  # Master password lives in Secrets Manager, rotated by RDS; the application user and
  # its credentials are created by the migration job and stored under
  # interview-agent/<env>/<region>/database.
  manage_master_user_password   = true
  master_user_secret_kms_key_id = aws_kms_key.this["data"].arn

  multi_az               = true
  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  parameter_group_name   = aws_db_parameter_group.postgres16.name
  publicly_accessible    = false
  port                   = 5432

  backup_retention_period   = var.rds_backup_retention_days
  backup_window             = "20:00-21:00"
  maintenance_window        = "sun:21:30-sun:22:30"
  copy_tags_to_snapshot     = true
  deletion_protection       = var.rds_deletion_protection
  skip_final_snapshot       = false
  final_snapshot_identifier = "${local.name}-postgres-final"

  performance_insights_enabled          = true
  performance_insights_kms_key_id       = aws_kms_key.this["data"].arn
  performance_insights_retention_period = 7
  enabled_cloudwatch_logs_exports       = ["postgresql", "upgrade"]
  apply_immediately                     = false

  tags = local.tags
}
