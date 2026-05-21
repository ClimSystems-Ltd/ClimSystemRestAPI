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

variable "file_storage_account_name" {
  type    = string
  default = "climsystemdata"
}

variable "file_storage_container_name" {
  type    = string
  default = "climsystemdata"
}

variable "file_storage_virtual_network_address_space" {
  description = "Address space for the Blob private endpoint virtual network."
  type        = list(string)
  default     = ["10.50.0.0/16"]
}

variable "file_storage_private_endpoint_subnet_address_prefixes" {
  description = "Address prefixes for the Blob private endpoint subnet."
  type        = list(string)
  default     = ["10.50.1.0/24"]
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

