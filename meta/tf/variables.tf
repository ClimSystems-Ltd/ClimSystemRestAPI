variable "location" {
  type    = string
  default = "eastus"
}

variable "resource_group_name" {
  type = string
}

variable "create_shared_resources" {
  description = "Whether Terraform should create shared infrastructure such as the app resource group and ACR resources. Set to false to use existing shared resources."
  type        = bool
  default     = true
}

variable "acr_name" {
  type = string
}

variable "acr_resource_group" {
  type = string
}

variable "acr_location" {
  type = string
}

variable "create_acr_resource_group" {
  description = "Whether Terraform should create the ACR resource group. Set to false for shared pre-existing resource groups."
  type        = bool
  default     = true
}

variable "create_acr" {
  description = "Whether Terraform should create the Azure Container Registry. Set to false to reference an existing ACR."
  type        = bool
  default     = true
}

variable "keyvault_name" {
  type = string
}

variable "restapi_container_app_name" {
  type = string
}


variable "environment_name" {
  type = string
}

variable "backend_container_app_environment_variables" {
  description = "Map of plain environment variables (non-secret) for backend container app"
  type        = map(string)
  default     = {}
}


# --- Report generation ---

variable "report_storage_account_name" {
  description = "Storage account Terraform creates for the report queue and container (3-24 lowercase letters/digits, globally unique)."
  type        = string
}

variable "report_container_name" {
  type    = string
  default = "reports"
}

variable "report_queue_name" {
  type    = string
  default = "report-jobs"
}

variable "report_retention_days" {
  type    = number
  default = 90
}

variable "report_worker_job_name" {
  type    = string
  default = "report-worker-dev"
}

variable "report_worker_max_executions" {
  type    = number
  default = 4
}

variable "report_worker_timeout_seconds" {
  type    = number
  default = 10800
}

variable "climate_api_url" {
  description = "Base URL of the external climate data API the worker calls."
  type        = string
}

variable "climate_api_data_path" {
  description = "Data endpoint path on climate_api_url."
  type        = string
  default     = "/api/v1/files/data/read"
}

variable "climate_api_zarr_paths" {
  description = "zarr_path list sent to the climate data API. Empty: not sent."
  type        = list(string)
  default     = []
}
