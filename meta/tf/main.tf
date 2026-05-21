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
  file_storage_virtual_network_name      = "climsystem-${var.environment_name}-vnet"
  file_storage_private_endpoint_subnet_name = "climsystem-${var.environment_name}-blob-pe-snet"
}

resource "azurerm_log_analytics_workspace" "laws" {
name = "${var.environment_name}-logs"
location = local.app_resource_group_location
resource_group_name = local.app_resource_group_name
sku = "PerGB2018"
retention_in_days = 30
}

resource "azurerm_storage_account" "files" {
  name                     = var.file_storage_account_name
  resource_group_name      = local.app_resource_group_name
  location                 = local.app_resource_group_location
  account_tier             = "Standard"
  account_replication_type = "LRS"

  allow_nested_items_to_be_public = false
  min_tls_version                 = "TLS1_2"
}

resource "azurerm_storage_container" "files" {
  name                  = var.file_storage_container_name
  storage_account_name  = azurerm_storage_account.files.name
  container_access_type = "private"
}

resource "azurerm_virtual_network" "files" {
  name                = local.file_storage_virtual_network_name
  resource_group_name = local.app_resource_group_name
  location            = local.app_resource_group_location
  address_space       = var.file_storage_virtual_network_address_space
}

resource "azurerm_subnet" "files_private_endpoint" {
  name                 = local.file_storage_private_endpoint_subnet_name
  resource_group_name   = local.app_resource_group_name
  virtual_network_name  = azurerm_virtual_network.files.name
  address_prefixes      = var.file_storage_private_endpoint_subnet_address_prefixes
  private_endpoint_network_policies_enabled = false
  service_endpoints     = ["Microsoft.Storage"]
}

resource "azurerm_private_dns_zone" "blob" {
  name                = "privatelink.blob.core.windows.net"
  resource_group_name = local.app_resource_group_name
}

resource "azurerm_private_dns_zone_virtual_network_link" "blob" {
  name                  = "${var.file_storage_account_name}-blob-dns-link"
  resource_group_name   = local.app_resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.blob.name
  virtual_network_id    = azurerm_virtual_network.files.id
  registration_enabled  = false
}

resource "azurerm_private_endpoint" "storage_pe" {
  name                = "${var.file_storage_account_name}-blob-pe"
  location            = local.app_resource_group_location
  resource_group_name = local.app_resource_group_name
  subnet_id           = azurerm_subnet.files_private_endpoint.id

  private_service_connection {
    name                           = "${var.file_storage_account_name}-blob-psc"
    is_manual_connection           = false
    private_connection_resource_id = azurerm_storage_account.files.id
    subresource_names              = ["blob"]
  }

  private_dns_zone_group {
    name                 = "blob-dns-zone-group"
    private_dns_zone_ids = [azurerm_private_dns_zone.blob.id]
  }

  depends_on = [azurerm_storage_account.files]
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
    "AZURE_TENANT_ID" = "example"
    "AZURE_CLIENT_ID" = "example"
    "AZURE_CLIENT_SECRET" = "example"
    "FABRIC_SQL_SERVER" = "example"
    "FABRIC_DATABASE" = "example"
    "JWT_SECRET" = "example"
    "INVITE_TEMP_PASSWORD_CHARS" = "example"
    "SENDGRID_API_KEY" = "example"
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
  secrets_from_keyvault = {
    AZURE_TENANT_ID            = module.keyvault.secrets["AZURE_TENANT_ID"]
    AZURE_CLIENT_ID            = module.keyvault.secrets["AZURE_CLIENT_ID"]
    AZURE_CLIENT_SECRET        = module.keyvault.secrets["AZURE_CLIENT_SECRET"]
    FABRIC_SQL_SERVER          = module.keyvault.secrets["FABRIC_SQL_SERVER"]
    FABRIC_DATABASE            = module.keyvault.secrets["FABRIC_DATABASE"]
    JWT_SECRET                 = module.keyvault.secrets["JWT_SECRET"]
    INVITE_TEMP_PASSWORD_CHARS = module.keyvault.secrets["INVITE_TEMP_PASSWORD_CHARS"]
    SENDGRID_API_KEY           = module.keyvault.secrets["SENDGRID_API_KEY"]
  }
  environment_variables = var.backend_container_app_environment_variables
  azure_storage_account_url = azurerm_storage_account.files.primary_blob_endpoint
  target_port = 8000
  external_enabled = true
  depends_on = [module.keyvault]
}

resource "azurerm_role_assignment" "restapi_blob_reader" {
  scope                = azurerm_storage_account.files.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = module.restapi_container_app.system_principal_id
}

resource "azurerm_storage_account_network_rules" "files" {
  storage_account_id = azurerm_storage_account.files.id

  default_action             = "Allow"
  bypass                     = ["AzureServices"]
  ip_rules                   = []
  virtual_network_subnet_ids = [azurerm_subnet.files_private_endpoint.id]

  depends_on = [azurerm_private_endpoint.storage_pe]
}

