terraform {
  required_version = ">= 1.9.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0"
    }
  }
}

provider "oci" {
  tenancy_ocid = var.tenancy_ocid
  region       = var.region
}

variable "tenancy_ocid" {
  description = "Tenancy OCID. Only needed for a real plan or apply."
  type        = string

  validation {
    condition     = startswith(var.tenancy_ocid, "ocid1.tenancy.")
    error_message = "the tenancy OCID must start with ocid1.tenancy."
  }
}

variable "region" {
  description = "Region identifier, for example ap-mumbai-1."
  type        = string
}

variable "compartment_id" {
  description = "Compartment for the database, the topic and the alarm."
  type        = string

  validation {
    condition     = startswith(var.compartment_id, "ocid1.")
    error_message = "the compartment id must look like an OCID."
  }
}

variable "db_name" {
  description = "Database name. Up to 14 characters, starting with a letter."
  type        = string
  default     = "orders"

  validation {
    condition     = can(regex("^[a-zA-Z][a-zA-Z0-9]{0,13}$", var.db_name))
    error_message = "the database name is up to 14 letters and digits and starts with a letter."
  }
}

variable "display_name" {
  description = "Display name of the autonomous database."
  type        = string
  default     = "orders-db"
}

variable "compute_count" {
  description = "ECPUs the database runs with."
  type        = number
  default     = 2

  validation {
    condition     = var.compute_count >= 1 && var.compute_count <= 128
    error_message = "compute is between 1 and 128 ECPUs."
  }
}

variable "data_storage_size_in_gb" {
  description = "Storage in GB."
  type        = number
  default     = 20

  validation {
    condition     = var.data_storage_size_in_gb >= 20 && var.data_storage_size_in_gb <= 393216
    error_message = "storage is between 20 GB and 384 TB."
  }
}

variable "admin_password" {
  description = "ADMIN password. Supplied from a vault, never committed."
  type        = string
  sensitive   = true
  default     = "not-a-real-password"

  validation {
    condition     = length(var.admin_password) >= 12
    error_message = "the ADMIN password is at least 12 characters."
  }
}

variable "max_sessions" {
  description = "Sessions the database allows, as the sizing run read it."
  type        = number
  default     = 1200

  validation {
    condition     = var.max_sessions >= 100
    error_message = "a database with fewer than 100 sessions is not what this plan is for."
  }
}

variable "reserved_sessions" {
  description = "Sessions set aside for admin work and a failover."
  type        = number
  default     = 120

  validation {
    condition     = var.reserved_sessions >= 0
    error_message = "the reservation cannot be negative."
  }
}

variable "alarm_at_utilization" {
  description = "Share of the usable sessions at which the alarm fires."
  type        = number
  default     = 0.8

  validation {
    condition     = var.alarm_at_utilization > 0 && var.alarm_at_utilization < 1
    error_message = "the alarm threshold is a fraction between zero and one."
  }
}

locals {
  usable_sessions = var.max_sessions - var.reserved_sessions
  alarm_threshold = floor(local.usable_sessions * var.alarm_at_utilization)
}

# The database the pools point at. The sizing run decides the session budget;
# this plan carries it so the alarm and the report talk about the same number.
resource "oci_database_autonomous_database" "this" {
  compartment_id          = var.compartment_id
  db_name                 = var.db_name
  display_name            = var.display_name
  compute_model           = "COMPUTE_COUNT_ONLY"
  compute_count           = var.compute_count
  data_storage_size_in_gb = var.data_storage_size_in_gb
  db_workload             = "OLTP"
  admin_password          = var.admin_password
  is_auto_scaling_enabled = true

  freeform_tags = {
    managed_by = "connection-pool-sizing"
  }

  lifecycle {
    precondition {
      condition     = var.reserved_sessions < var.max_sessions
      error_message = "the reservation has to leave at least one session to hand out."
    }
  }
}

resource "oci_ons_notification_topic" "sessions" {
  compartment_id = var.compartment_id
  name           = "${var.display_name}-sessions"

  freeform_tags = {
    managed_by = "connection-pool-sizing"
  }
}

# Fires at the same utilization the sizing run calls its target, so a pool that
# creeps up on the session limit is noticed before an application cannot connect.
resource "oci_monitoring_alarm" "sessions" {
  compartment_id               = var.compartment_id
  display_name                 = "${var.display_name} sessions above ${local.alarm_threshold}"
  is_enabled                   = true
  metric_compartment_id        = var.compartment_id
  namespace                    = "oracle_autonomousdatabase"
  query                        = "CurrentSessions[5m].mean() > ${local.alarm_threshold}"
  severity                     = "CRITICAL"
  destinations                 = [oci_ons_notification_topic.sessions.topic_id]
  body                         = "Session count on ${var.display_name} is above ${local.alarm_threshold} of ${local.usable_sessions} usable sessions."
  repeat_notification_duration = "PT30M"

  freeform_tags = {
    managed_by = "connection-pool-sizing"
  }
}

output "database_id" {
  description = "OCID of the autonomous database."
  value       = oci_database_autonomous_database.this.id
}

output "usable_sessions" {
  description = "Sessions applications may use once the reservation is set aside."
  value       = local.usable_sessions
}

output "alarm_threshold" {
  description = "Session count at which the alarm fires."
  value       = local.alarm_threshold
}

output "topic_id" {
  description = "Topic the alarm notifies."
  value       = oci_ons_notification_topic.sessions.topic_id
}
