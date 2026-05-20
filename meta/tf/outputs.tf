output "resource_group_name" {
  value = azurerm_resource_group.rg.name
}

output "acr_name" {
  value = var.acr_name
}

output "acr_login_server" {
  value = module.acr.login_server
}

output "restapi_container_app_name" {
  value = var.restapi_container_app_name
}

output "frontend_container_app_name" {
  value = var.frontend_container_app_name
}

output "restapi_container_app_id" {
  value = module.restapi_container_app.id
}
