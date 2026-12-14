# =====================================================================
# Report generation: Storage Queue + Blob container + worker job
#
#   web app -> restapi POST /reports -> queue "report-jobs" -> report worker
#   (Container Apps Job) -> Blob "reports/{user}/{job}/reports.zip"
#
# Queue and container live in a storage account of their own (dev:
# stclimsysreportsmigdev), kept apart from the Terraform state account so the
# worker's queue connection string reaches report data only. Access is
# granted per container / queue.
# =====================================================================

resource "azurerm_storage_account" "reports" {
  name                     = var.report_storage_account_name
  resource_group_name      = local.app_resource_group_name
  location                 = local.app_resource_group_location
  account_tier             = "Standard"
  account_replication_type = "LRS"

  allow_nested_items_to_be_public = false
  min_tls_version                 = "TLS1_2"
}

locals {
  report_api_environment_variables = {
    REPORT_STORAGE_ACCOUNT_URL = azurerm_storage_account.reports.primary_blob_endpoint
    REPORT_QUEUE_ACCOUNT_URL   = azurerm_storage_account.reports.primary_queue_endpoint
    REPORT_CONTAINER_NAME      = azurerm_storage_container.reports.name
    REPORT_QUEUE_NAME          = azurerm_storage_queue.report_jobs.name
  }

  # The worker reads climate data from an external climate data service.
  climate_api_url = var.climate_api_url
}

resource "azurerm_storage_container" "reports" {
  name                  = var.report_container_name
  storage_account_name  = azurerm_storage_account.reports.name
  container_access_type = "private"
}

resource "azurerm_storage_queue" "report_jobs" {
  name                 = var.report_queue_name
  storage_account_name = azurerm_storage_account.reports.name
}

resource "azurerm_storage_queue" "report_jobs_poison" {
  name                 = "${var.report_queue_name}-poison"
  storage_account_name = azurerm_storage_account.reports.name
}

# Reports are kept for report_retention_days, then deleted.
resource "azurerm_storage_management_policy" "reports" {
  storage_account_id = azurerm_storage_account.reports.id

  rule {
    name    = "delete-old-reports"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["${var.report_container_name}/"]
    }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than = 30
        delete_after_days_since_modification_greater_than       = var.report_retention_days
      }
    }
  }
}

# --- REST API: write job/status blobs, sign download links, send messages ---

resource "azurerm_role_assignment" "restapi_reports_blob" {
  scope                = azurerm_storage_container.reports.resource_manager_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.restapi_container_app.system_principal_id
}

# User delegation key for the SAS download links (an account-level action).
resource "azurerm_role_assignment" "restapi_blob_delegator" {
  scope                = azurerm_storage_account.reports.id
  role_definition_name = "Storage Blob Delegator"
  principal_id         = module.restapi_container_app.system_principal_id
}

resource "azurerm_role_assignment" "restapi_queue_sender" {
  scope                = azurerm_storage_queue.report_jobs.resource_manager_id
  role_definition_name = "Storage Queue Data Message Sender"
  principal_id         = module.restapi_container_app.system_principal_id
}

# --- Report worker ---

module "report_worker_job" {
  source                       = "./modules/container_app_job"
  name                         = var.report_worker_job_name
  location                     = local.app_resource_group_location
  resource_group_name          = local.app_resource_group_name
  container_app_environment_id = azurerm_container_app_environment.env.id
  acr_login_server             = module.acr.login_server
  acr_scope                    = module.acr.id
  key_vault_id                 = module.keyvault.id
  cpu                          = 1
  memory                       = "2Gi"
  max_executions               = var.report_worker_max_executions
  replica_timeout_in_seconds   = var.report_worker_timeout_seconds
  queue_account_name           = azurerm_storage_account.reports.name
  queue_name                   = azurerm_storage_queue.report_jobs.name
  queue_connection_string      = azurerm_storage_account.reports.primary_connection_string

  environment_variables = {
    REPORT_STORAGE_ACCOUNT_URL = azurerm_storage_account.reports.primary_blob_endpoint
    REPORT_QUEUE_ACCOUNT_URL   = azurerm_storage_account.reports.primary_queue_endpoint
    REPORT_CONTAINER_NAME      = azurerm_storage_container.reports.name
    REPORT_QUEUE_NAME          = azurerm_storage_queue.report_jobs.name
    REPORT_POISON_QUEUE_NAME   = azurerm_storage_queue.report_jobs_poison.name
    # Longer than the execution timeout, so a running job is not picked up twice.
    VISIBILITY_TIMEOUT_SECONDS = tostring(var.report_worker_timeout_seconds + 1800)
    CLIMATE_API_URL            = local.climate_api_url
    CLIMATE_API_DATA_PATH      = var.climate_api_data_path
    CLIMATE_API_ZARR_PATH      = jsonencode(var.climate_api_zarr_paths)
  }

  secrets_from_keyvault = {
    CLIMATE_API_KEY = module.keyvault.secrets["CLIMATE_API_KEY"]
  }

  depends_on = [module.keyvault]
}

resource "azurerm_role_assignment" "worker_reports_blob" {
  scope                = azurerm_storage_container.reports.resource_manager_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.report_worker_job.principal_id
}

# Receive, update (retry delay) and delete messages.
resource "azurerm_role_assignment" "worker_queue" {
  scope                = azurerm_storage_queue.report_jobs.resource_manager_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = module.report_worker_job.principal_id
}

resource "azurerm_role_assignment" "worker_poison_queue" {
  scope                = azurerm_storage_queue.report_jobs_poison.resource_manager_id
  role_definition_name = "Storage Queue Data Message Sender"
  principal_id         = module.report_worker_job.principal_id
}
