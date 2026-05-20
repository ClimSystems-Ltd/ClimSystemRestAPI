output "id" {
  value = azurerm_key_vault.this.id
}

output "vault_uri" {
  value = azurerm_key_vault.this.vault_uri
}

output "secrets" {
  value = { for k, s in azurerm_key_vault_secret.secrets : k => s.versionless_id }
}

output "secrets_with_version" {
  value = { for k, s in azurerm_key_vault_secret.secrets : k => s.id }
}
