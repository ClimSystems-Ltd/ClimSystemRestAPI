resource "azurerm_container_registry" "this" {
  count               = var.create_acr ? 1 : 0
  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  sku                 = var.sku
  admin_enabled       = var.admin_enabled
}

data "azurerm_container_registry" "existing" {
  count               = var.create_acr ? 0 : 1
  name                = var.name
  resource_group_name = var.resource_group_name
}

locals {
  acr_id         = var.create_acr ? azurerm_container_registry.this[0].id : data.azurerm_container_registry.existing[0].id
  acr_login_host = var.create_acr ? azurerm_container_registry.this[0].login_server : data.azurerm_container_registry.existing[0].login_server
}
