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

variable "sku" {
  type    = string
  default = "Standard"
}

variable "admin_enabled" {
  type    = bool
  default = false
}

variable "create_acr" {
  description = "Whether Terraform should create the Container Registry. Set to false to reference an existing ACR."
  type        = bool
  default     = true
}
