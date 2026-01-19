# =============================================================================
# PostgreSQL Replica Backup Consistency Test - Terraform Outputs
# =============================================================================
# These outputs expose connection details for the testing scripts

# =============================================================================
# Primary Connection Details
# =============================================================================

output "primary_uri" {
  description = "Full connection URI for the primary PostgreSQL instance"
  value       = "postgres://${aiven_pg.postgresql.service_username}:${aiven_pg.postgresql.service_password}@${aiven_pg.postgresql.service_host}:${aiven_pg.postgresql.service_port}/${aiven_pg_database.test_db.database_name}?sslmode=require"
  sensitive   = true
}

output "primary_host" {
  description = "Primary PostgreSQL hostname"
  value       = aiven_pg.postgresql.service_host
}

output "primary_port" {
  description = "Primary PostgreSQL port"
  value       = aiven_pg.postgresql.service_port
}

output "primary_database" {
  description = "Primary database name for testing"
  value       = aiven_pg_database.test_db.database_name
}

# =============================================================================
# Replica Connection Details
# =============================================================================

output "replica_uri" {
  description = "Connection URI for the replica (standby) PostgreSQL instance"
  value       = "postgres://${aiven_pg.postgresql.service_username}:${aiven_pg.postgresql.service_password}@${[for c in aiven_pg.postgresql.components : c.host if c.usage == "replica" && c.component == "pg"][0]}:${[for c in aiven_pg.postgresql.components : c.port if c.usage == "replica" && c.component == "pg"][0]}/${aiven_pg_database.test_db.database_name}?sslmode=require"
  sensitive   = true
}

output "replica_connection_info" {
  description = "Replica connection information"
  value = {
    host = try([for c in aiven_pg.postgresql.components : c.host if c.usage == "replica" && c.component == "pg"][0], "N/A")
    port = try([for c in aiven_pg.postgresql.components : c.port if c.usage == "replica" && c.component == "pg"][0], "N/A")
    note = "Aiven provides a dedicated replica hostname (replica-<service-name>)"
  }
}

# =============================================================================
# Service Information
# =============================================================================

output "service_name" {
  description = "PostgreSQL service name"
  value       = aiven_pg.postgresql.service_name
}

output "service_state" {
  description = "Current state of the PostgreSQL service"
  value       = aiven_pg.postgresql.state
}

output "service_plan" {
  description = "Service plan (includes standby nodes)"
  value       = aiven_pg.postgresql.plan
}

output "pg_version" {
  description = "PostgreSQL version"
  value       = var.pg_version
}

output "cloud_region" {
  description = "Cloud provider and region"
  value       = aiven_pg.postgresql.cloud_name
}

# =============================================================================
# User Credentials
# =============================================================================

output "service_user" {
  description = "Default service user (avnadmin)"
  value       = aiven_pg.postgresql.service_username
}

output "service_password" {
  description = "Default service user password"
  value       = aiven_pg.postgresql.service_password
  sensitive   = true
}

output "test_user" {
  description = "Test user username"
  value       = aiven_pg_user.test_user.username
}

output "test_password" {
  description = "Test user password"
  value       = aiven_pg_user.test_user.password
  sensitive   = true
}

# =============================================================================
# Formatted Connection Strings
# =============================================================================

output "psql_primary_command" {
  description = "psql command to connect to primary"
  value       = "PGPASSWORD='${aiven_pg.postgresql.service_password}' psql -h ${aiven_pg.postgresql.service_host} -p ${aiven_pg.postgresql.service_port} -U ${aiven_pg.postgresql.service_username} -d ${aiven_pg_database.test_db.database_name}"
  sensitive   = true
}

output "psql_replica_command" {
  description = "psql command to connect to replica (standby)"
  value       = "PGPASSWORD='${aiven_pg.postgresql.service_password}' psql -h ${[for c in aiven_pg.postgresql.components : c.host if c.usage == "replica" && c.component == "pg"][0]} -p ${[for c in aiven_pg.postgresql.components : c.port if c.usage == "replica" && c.component == "pg"][0]} -U ${aiven_pg.postgresql.service_username} -d ${aiven_pg_database.test_db.database_name}"
  sensitive   = true
}

# =============================================================================
# Environment File
# =============================================================================

output "env_file_path" {
  description = "Path to generated .env file with connection details"
  value       = local_file.env_file.filename
}

# =============================================================================
# Status Summary
# =============================================================================

output "service_tags" {
  description = "Tags applied to the PostgreSQL service"
  value = {
    environment = var.environment
    purpose     = "replica-backup-consistency"
    owner       = var.owner
    project     = "pg-replica-backup-test"
    managed_by  = "terraform"
    team        = var.team
  }
}

output "summary" {
  description = "Summary of deployed resources"
  value       = <<-EOF
    
    ╔══════════════════════════════════════════════════════════════════════════════╗
    ║         PostgreSQL Replica Backup Test - Infrastructure Deployed            ║
    ╠══════════════════════════════════════════════════════════════════════════════╣
    ║                                                                              ║
    ║  Service Name: ${aiven_pg.postgresql.service_name}
    ║  State:        ${aiven_pg.postgresql.state}
    ║  Plan:         ${aiven_pg.postgresql.plan} (includes standby nodes)
    ║  Region:       ${aiven_pg.postgresql.cloud_name}
    ║  PG Version:   ${var.pg_version}
    ║                                                                              ║
    ║  Primary Host: ${aiven_pg.postgresql.service_host}
    ║  Port:         ${aiven_pg.postgresql.service_port}
    ║  Database:     ${aiven_pg_database.test_db.database_name}
    ║                                                                              ║
    ║  Tags:                                                                       ║
    ║    environment: ${var.environment}
    ║    owner:       ${var.owner}
    ║    team:        ${var.team}
    ║                                                                              ║
    ║  Connection details saved to: ${local_file.env_file.filename}
    ║                                                                              ║
    ╚══════════════════════════════════════════════════════════════════════════════╝
  EOF
}
