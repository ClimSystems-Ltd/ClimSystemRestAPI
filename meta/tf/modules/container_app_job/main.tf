data "azurerm_client_config" "current" {}

# =====================================================================
# Event-driven Container Apps Job: one execution per queue message.
# Pattern of job-climate-data-read-service: azure-queue scale rule,
# 15 s polling, 0..max_executions parallel executions.
# =====================================================================

# Identity created before the job, with its permissions, to avoid the
# provisioning deadlock (the job cannot pull its image or read Key Vault
# until these exist).
resource "azurerm_user_assigned_identity" "job_identity" {
  name                = "${var.name}-identity"
  location            = var.location
  resource_group_name = var.resource_group_name
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = var.acr_scope
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.job_identity.principal_id
}

# No count: key_vault_id is only known at apply, and count must be known at plan.
resource "azurerm_key_vault_access_policy" "kv_policy" {
  key_vault_id       = var.key_vault_id
  tenant_id          = data.azurerm_client_config.current.tenant_id
  object_id          = azurerm_user_assigned_identity.job_identity.principal_id
  secret_permissions = ["Get", "List"]
}

moved {
  from = azurerm_key_vault_access_policy.kv_policy[0]
  to   = azurerm_key_vault_access_policy.kv_policy
}

resource "azurerm_container_app_job" "this" {
  name                         = var.name
  location                     = var.location
  resource_group_name          = var.resource_group_name
  container_app_environment_id = var.container_app_environment_id

  replica_timeout_in_seconds = var.replica_timeout_in_seconds
  # Retries are driven by the queue message (dequeue count), not by the job.
  replica_retry_limit = 0

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.job_identity.id]
  }

  event_trigger_config {
    parallelism              = 1
    replica_completion_count = 1

    scale {
      min_executions              = 0
      max_executions              = var.max_executions
      polling_interval_in_seconds = var.polling_interval_in_seconds

      rules {
        name             = "azure-queue"
        custom_rule_type = "azure-queue"
        metadata = {
          accountName = var.queue_account_name
          queueName   = var.queue_name
          queueLength = "1"
        }
        # azurerm 3.x has no managed identity for KEDA scale rules, so the
        # scaler (it only counts messages) reads a connection string secret.
        # The worker reads the same secret (REPORT_STORAGE_CONNECTION_STRING).
        authentication {
          secret_name       = "queue-connection"
          trigger_parameter = "connection"
        }
      }
    }
  }

  secret {
    name  = "queue-connection"
    value = var.queue_connection_string
  }

  dynamic "secret" {
    for_each = var.secrets_from_keyvault
    content {
      name                = lower(replace(secret.key, "_", "-"))
      identity            = azurerm_user_assigned_identity.job_identity.id
      key_vault_secret_id = secret.value
    }
  }

  registry {
    server   = var.acr_login_server
    identity = azurerm_user_assigned_identity.job_identity.id
  }

  template {
    container {
      name   = "worker"
      image  = var.image
      cpu    = var.cpu
      memory = var.memory

      env {
        name  = "MANAGED_IDENTITY_CLIENT_ID"
        value = azurerm_user_assigned_identity.job_identity.client_id
      }

      # The worker reaches the report blobs and queues with the account's
      # connection string, so it needs no storage role assignments (the
      # deploy principal may not assign Storage Queue Data Contributor).
      env {
        name        = "REPORT_STORAGE_CONNECTION_STRING"
        secret_name = "queue-connection"
      }

      dynamic "env" {
        for_each = var.environment_variables
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = var.secrets_from_keyvault
        content {
          name        = env.key
          secret_name = lower(replace(env.key, "_", "-"))
        }
      }
    }
  }

  lifecycle {
    # The deploy workflow sets the image; Terraform only bootstraps it.
    ignore_changes = [template[0].container[0].image]
  }

  depends_on = [
    azurerm_role_assignment.acr_pull,
    azurerm_key_vault_access_policy.kv_policy,
  ]
}
