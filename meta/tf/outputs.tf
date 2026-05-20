output "resource_group_name" {
  value = local.app_resource_group_name
}

output "acr_name" {
  value = var.acr_name
}

output "acr_login_server" {
  value = module.acr.login_server
}

output "file_storage_account_name" {
  value = azurerm_storage_account.files.name
}

output "file_storage_container_name" {
  value = azurerm_storage_container.files.name
}

output "restapi_container_app_name" {
  value = var.restapi_container_app_name
}


output "restapi_container_app_id" {
  value = module.restapi_container_app.id
}
