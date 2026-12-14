output "id" {
  value = azurerm_container_app_job.this.id
}

output "name" {
  value = azurerm_container_app_job.this.name
}

output "principal_id" {
  description = "Principal id of the job's user-assigned managed identity"
  value       = azurerm_user_assigned_identity.job_identity.principal_id
}

output "client_id" {
  value = azurerm_user_assigned_identity.job_identity.client_id
}
