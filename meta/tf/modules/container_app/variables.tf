variable "name" {
  type = string
}

variable "location" {
  type    = string
  default = "eastus"
}

variable "resource_group_name" {
  type = string
}

variable "environment_name" {
  type = string
}

variable "container_app_environment_id" {
  description = "Existing Container Apps environment id. If empty, this module creates one."
  type        = string
  default     = ""
}

variable "create_environment" {
  description = "Whether to create a new Container App Environment"
  type        = bool
  default     = true
}

variable "acr_login_server" {
  type = string
}

variable "image" {
  type = string
}

variable "secrets" {
  description = "Env var name => secret value, stored as a Container App secret (not in Key Vault)."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "secrets_from_keyvault" {
  description = "Map of key vault secret names to inject as container env vars (key: env name, value: key vault secret id)"
  type        = map(string)
  default     = {}
}

variable "acr_scope" {
  description = "Scope (id) for ACR used for role assignment"
  type        = string
  default     = ""
}

variable "key_vault_id" {
  description = "Key Vault id to grant access for container app identity. Pass empty string to skip."
  type        = string
  default     = ""
}

variable "target_port" {
  description = "Target port for the container app ingress"
  type        = number
  default     = 3000
}

variable "external_enabled" {
  description = "Whether the container app ingress is external (true) or internal only (false)"
  type        = bool
  default     = true
}

variable "environment_variables" {
  description = "Map of plain environment variables (non-secret) to inject as container env vars"
  type        = map(string)
  default     = {}
}
