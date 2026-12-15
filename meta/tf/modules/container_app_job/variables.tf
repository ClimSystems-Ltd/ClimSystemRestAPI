variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "container_app_environment_id" {
  type = string
}

variable "acr_login_server" {
  type = string
}

variable "acr_scope" {
  type = string
}

variable "key_vault_id" {
  description = "Key Vault the job reads secrets from."
  type        = string
}

variable "image" {
  description = "Bootstrap image; the deploy workflow replaces it with the worker image."
  type        = string
  default     = "mcr.microsoft.com/k8se/quickstart-jobs:latest"
}

variable "cpu" {
  type    = number
  default = 1
}

variable "memory" {
  type    = string
  default = "2Gi"
}

variable "replica_timeout_in_seconds" {
  description = "Longest a single execution may run (200 sites at about 51 s each is under 3 h)."
  type        = number
  default     = 10800
}

variable "max_executions" {
  type    = number
  default = 4
}

variable "polling_interval_in_seconds" {
  type    = number
  default = 15
}

variable "queue_account_name" {
  type = string
}

variable "queue_name" {
  type = string
}

variable "queue_connection_string" {
  description = "Storage connection string for the KEDA scale rule and the worker (REPORT_STORAGE_CONNECTION_STRING)."
  type        = string
  sensitive   = true
}

variable "environment_variables" {
  type    = map(string)
  default = {}
}

variable "secrets_from_keyvault" {
  description = "Env var name => Key Vault secret id (versionless)."
  type        = map(string)
  default     = {}
}
