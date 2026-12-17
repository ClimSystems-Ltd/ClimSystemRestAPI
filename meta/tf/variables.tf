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
  description = "Base URL of the ClimateHub climate data API (v3) the worker calls, as CSRD_Reporting_System_Website does."
  type        = string
}

variable "climate_api_data_path" {
  description = "Data endpoint (Data / Score / Change datasets) on climate_api_url."
  type        = string
  default     = "/api/v3/app"
}

variable "climate_api_email" {
  description = "Email of the account the climate-api-key belongs to; /api/v3/app requires it (not needed with climate_data_mock)."
  type        = string
  default     = ""
}

variable "climate_data_mock" {
  description = "Report worker uses synthetic climate data (no API call), until the ClimateHub v3 API is reachable from Azure."
  type        = bool
  default     = false
}

variable "climate_data_ci_version" {
  description = "Report worker reads climate data from a CI data request response instead of the API or the mock: v1 or v2 (each reads its bundled response in report_worker/data). Empty: off."
  type        = string
  default     = ""

  validation {
    condition     = contains(["", "v1", "v2"], var.climate_data_ci_version)
    error_message = "climate_data_ci_version must be empty, v1 or v2."
  }
}

variable "climate_data_ci_file" {
  description = "Another CI response than the version's bundled one (a file in report_worker/data, or a path). Empty: the bundled one."
  type        = string
  default     = ""
}

variable "climate_api_index_path" {
  description = "Per-site information endpoint (elevation, climate zone ...) on climate_api_url. Empty: skipped."
  type        = string
  default     = "/api/v3/index"
}

variable "climate_api_zarr_paths" {
  description = "zarr_path list sent to the climate data API. Empty: not sent."
  type        = list(string)
  default     = []
}
