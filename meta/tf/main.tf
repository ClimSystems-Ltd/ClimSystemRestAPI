resource "azurerm_resource_group" "rg" {
  count    = var.create_shared_resources ? 1 : 0
  name     = var.resource_group_name
  location = var.location
}

data "azurerm_resource_group" "rg" {
  count = var.create_shared_resources ? 0 : 1
  name  = var.resource_group_name
}

resource "azurerm_resource_group" "acr_rg" {
  count    = var.create_shared_resources && var.create_acr_resource_group ? 1 : 0
  name     = var.acr_resource_group
  location = var.acr_location
}

data "azurerm_resource_group" "acr_rg" {
  count = var.create_shared_resources && var.create_acr_resource_group ? 0 : 1
  name  = var.acr_resource_group
}

locals {
  app_resource_group_name     = var.create_shared_resources ? azurerm_resource_group.rg[0].name : data.azurerm_resource_group.rg[0].name
  app_resource_group_location = var.create_shared_resources ? azurerm_resource_group.rg[0].location : data.azurerm_resource_group.rg[0].location
  acr_resource_group_name    = var.create_shared_resources && var.create_acr_resource_group ? azurerm_resource_group.acr_rg[0].name : data.azurerm_resource_group.acr_rg[0].name
  acr_resource_group_location = var.create_shared_resources && var.create_acr_resource_group ? azurerm_resource_group.acr_rg[0].location : data.azurerm_resource_group.acr_rg[0].location
  create_acr_resource_group   = var.create_shared_resources && var.create_acr_resource_group
  create_acr                  = var.create_shared_resources && var.create_acr
}

resource "azurerm_log_analytics_workspace" "laws" {
name = "${var.environment_name}-logs"
location = local.app_resource_group_location
resource_group_name = local.app_resource_group_name
sku = "PerGB2018"
retention_in_days = 30
}

# The files storage account (climsystemdatadev) and its container are no
# longer managed here. "removed" with destroy = false drops them from state
# without deleting them or their data in Azure; delete them by hand if needed.
removed {
  from = azurerm_storage_account.files
  lifecycle {
    destroy = false
  }
}

removed {
  from = azurerm_storage_container.files
  lifecycle {
    destroy = false
  }
}

removed {
  from = azurerm_role_assignment.restapi_blob_reader
  lifecycle {
    destroy = false
  }
}

resource "azurerm_container_app_environment" "env" {
  name                = var.environment_name
  location            = local.app_resource_group_location
  resource_group_name = local.app_resource_group_name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.laws.id
}

module "acr" {
  source              = "./modules/acr"
  name                = var.acr_name
  location            = local.acr_resource_group_location
  resource_group_name = local.acr_resource_group_name
  sku                 = "Basic"
  admin_enabled       = false
  create_acr          = local.create_acr
}

module "keyvault" {
  source              = "./modules/keyvault"
  name                = var.keyvault_name
  location            = local.app_resource_group_location
  resource_group_name = local.app_resource_group_name
  secrets             = {
    # Climate data API key for the report worker. Placeholder only: set the
    # real value in Key Vault (secret "climate-api-key"); Terraform ignores
    # later changes to secret values.
    "CLIMATE_API_KEY" = "example"
  }
}

module "restapi_container_app" {
  source              = "./modules/container_app"
  name                = var.restapi_container_app_name
  location            = local.app_resource_group_location
  resource_group_name = local.app_resource_group_name
  environment_name    = var.environment_name
  container_app_environment_id = azurerm_container_app_environment.env.id
  create_environment   = false
  acr_login_server    = module.acr.login_server
  acr_scope           = module.acr.id
  key_vault_id        = module.keyvault.id
  # Use a public bootstrap image during infra creation; deploy workflow updates to ACR image afterward.
  image               = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
  environment_variables = merge(var.backend_container_app_environment_variables, local.report_api_environment_variables)
  # Reports account access (job/status blobs, queue, SAS download links).
  secrets = {
    REPORT_STORAGE_CONNECTION_STRING = azurerm_storage_account.reports.primary_connection_string
  }
  target_port = 8000
  external_enabled = true
  depends_on = [module.keyvault]
}

