data "azurerm_client_config" "current" {}

# =====================================================================
# 1. Infrastructure: Container App environment (create new or use existing based on variables)
# =====================================================================

resource "azurerm_log_analytics_workspace" "laws" {
count = var.create_environment ? 1 : 0
name = "${var.environment_name}-logs"
location = var.location
resource_group_name = var.resource_group_name
sku = "PerGB2018"
retention_in_days = 30
}

resource "azurerm_container_app_environment" "env" {
  count               = var.create_environment ? 1 : 0
  name                = var.environment_name
  location            = var.location
  resource_group_name = var.resource_group_name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.laws[0].id
}

locals {
  container_app_environment_id = var.create_environment ? azurerm_container_app_environment.env[0].id : var.container_app_environment_id
}

# =====================================================================
# 2. Identity & permissions: pre-create a managed identity and grant permissions to avoid provisioning deadlocks
# =====================================================================
resource "azurerm_user_assigned_identity" "app_identity" {
  name                = "${var.name}-identity"
  location            = var.location
  resource_group_name = var.resource_group_name
}

# Grant ACR pull permission to the identity
resource "azurerm_role_assignment" "acr_pull" {
  scope                = var.acr_scope
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app_identity.principal_id
}

# Grant Key Vault secret read permissions to the identity
resource "azurerm_key_vault_access_policy" "kv_policy" {
  key_vault_id       = var.key_vault_id
  tenant_id          = data.azurerm_client_config.current.tenant_id
  object_id          = azurerm_user_assigned_identity.app_identity.principal_id
  secret_permissions = ["Get", "List"]
}

# =====================================================================
# 3. Application deployment: create the Container App
# =====================================================================
resource "azurerm_container_app" "this" {
  name                         = var.name
  resource_group_name          = var.resource_group_name
  container_app_environment_id = local.container_app_environment_id

  # Configure to use the pre-created user-assigned managed identity
  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app_identity.id]
  }

  revision_mode = "Single"

  template {
    container {
      name   = "app"
      image  = var.image
      cpu    = 0.25
      memory = "0.5Gi"

      # Dynamically load sensitive env vars (referencing the secret blocks below)
      dynamic "env" {
        for_each = var.secrets_from_keyvault
        content {
          name        = env.key
          secret_name = lower(replace(env.key, "_", "-"))
        }
      }

      # Env vars from plain Container App secrets (var.secrets)
      dynamic "env" {
        for_each = nonsensitive(toset(keys(var.secrets)))
        content {
          name        = env.value
          secret_name = lower(replace(env.value, "_", "-"))
        }
      }

      # Dynamically load plain env vars
      dynamic "env" {
        for_each = var.environment_variables
        content {
          name  = env.key
          value = env.value
        }
      }
    }

    min_replicas = 1
    max_replicas = 1
  }

  ingress {
    external_enabled = var.external_enabled
    target_port      = var.target_port
    transport        = "auto"
    traffic_weight {
      percentage      = 100
      latest_revision = true # Direct 100% traffic to the latest revision
    }
  }

  # Explicitly specify the managed identity used for pulling images
  registry {
    server   = var.acr_login_server
    identity = azurerm_user_assigned_identity.app_identity.id
  }

  # Plain secrets (values held by the Container App, not Key Vault). Keys are
  # names, so they are not sensitive; only the values are.
  dynamic "secret" {
    for_each = nonsensitive(toset(keys(var.secrets)))
    content {
      name  = lower(replace(secret.value, "_", "-"))
      value = var.secrets[secret.value]
    }
  }

  # Explicitly specify the managed identity used for reading Key Vault secrets
  dynamic "secret" {
    for_each = var.secrets_from_keyvault
    content {
      name                = lower(replace(secret.key, "_", "-"))
      identity            = azurerm_user_assigned_identity.app_identity.id
      key_vault_secret_id = secret.value
    }
  }

  # The deploy workflow sets the image (az containerapp update). Without this,
  # every terraform apply reset the app to the bootstrap hello-world image, and
  # a deploy without a new build then read "latest" back as the tag to deploy.
  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }

  # Important: ensure role assignments and policies are applied before pulling images and initializing containers
  depends_on = [
    azurerm_role_assignment.acr_pull,
    azurerm_key_vault_access_policy.kv_policy
  ]
}

# =====================================================================
# 4. Outputs
# =====================================================================
output "id" {
  description = "Container App resource ID"
  value       = azurerm_container_app.this.id
}

output "principal_id" {
  description = "Principal ID of the user-assigned managed identity bound to the app"
  value       = azurerm_user_assigned_identity.app_identity.principal_id
}

output "system_principal_id" {
  description = "Principal ID of the system-assigned managed identity bound to the app"
  value       = azurerm_container_app.this.identity[0].principal_id
}
