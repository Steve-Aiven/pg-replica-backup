# =============================================================================
# PostgreSQL Replica Backup Consistency Test - Terraform Variables
# =============================================================================

# =============================================================================
# Aiven Authentication
# =============================================================================

variable "aiven_token" {
  description = "Aiven API token for authentication. Set via TF_VAR_aiven_token environment variable or terraform.tfvars"
  type        = string
  sensitive   = true
  
  # Terraform automatically reads TF_VAR_aiven_token from environment
  # If not set, user must provide in terraform.tfvars
}

variable "aiven_project" {
  description = "Aiven project name where resources will be created"
  type        = string
}

# =============================================================================
# PostgreSQL Service Configuration
# =============================================================================

variable "service_name" {
  description = "Name of the PostgreSQL service"
  type        = string
  default     = "pg-consistency-test"
  
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*$", var.service_name))
    error_message = "Service name must start with a letter and contain only lowercase letters, numbers, and hyphens."
  }
}

variable "service_plan" {
  description = "Aiven service plan. Must be business-4 or higher for standby nodes (replicas)"
  type        = string
  default     = "business-4"
  
  validation {
    condition     = contains(["business-4", "business-8", "business-16", "business-32", "premium-4", "premium-8", "premium-16", "premium-32", "premium-64", "premium-128", "premium-224", "premium-256"], var.service_plan)
    error_message = "Service plan must be business-4 or higher to include standby nodes for replica testing."
  }
}

variable "cloud_region" {
  description = "Aiven cloud region (provider-region format)"
  type        = string
  default     = "google-us-east1"
  
  validation {
    condition     = can(regex("^(google|aws|azure|do)-[a-z0-9-]+$", var.cloud_region))
    error_message = "Cloud region must be in format 'provider-region' (e.g., google-us-east1, aws-us-east-1)."
  }
}

variable "pg_version" {
  description = "PostgreSQL major version"
  type        = string
  default     = "16"
  
  validation {
    condition     = contains(["14", "15", "16"], var.pg_version)
    error_message = "PostgreSQL version must be 14, 15, or 16."
  }
}

# =============================================================================
# Test Configuration Defaults
# =============================================================================

variable "test_database" {
  description = "Name of the database to create for testing"
  type        = string
  default     = "consistency_test"
}

variable "enable_termination_protection" {
  description = "Enable termination protection for the service"
  type        = bool
  default     = false
}

# =============================================================================
# Service Tags
# =============================================================================
# Tags help identify and organize resources
# Key format: [A-Za-z0-9_-], must start with a letter, max 64 chars
# Value format: UTF-8 string, max 64 chars

variable "environment" {
  description = "Environment tag (e.g., testing, staging, production)"
  type        = string
  default     = "testing"

  validation {
    condition     = contains(["testing", "development", "staging", "production"], var.environment)
    error_message = "Environment must be one of: testing, development, staging, production."
  }
}

variable "owner" {
  description = "Owner tag for resource identification (can be email address or identifier)"
  type        = string
  default     = "replica-backup-test"

  validation {
    condition     = length(var.owner) > 0 && length(var.owner) <= 64
    error_message = "Owner must be between 1 and 64 characters (Aiven tag value limit)."
  }
}

variable "team" {
  description = "Team responsible for this service"
  type        = string
  default     = "platform"

  validation {
    condition     = length(var.team) > 0 && length(var.team) <= 64
    error_message = "Team must be between 1 and 64 characters (Aiven tag value limit)."
  }
}

variable "additional_tags" {
  description = "Additional tags to apply to the service as key-value pairs"
  type        = map(string)
  default     = {}

  validation {
    condition = alltrue([
      for k, v in var.additional_tags : can(regex("^[A-Za-z][A-Za-z0-9_-]*$", k)) && length(k) <= 64
    ])
    error_message = "Tag keys must start with a letter, contain only [A-Za-z0-9_-], and be max 64 characters."
  }
}
