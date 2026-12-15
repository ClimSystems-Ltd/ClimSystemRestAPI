# dev 环境变量
resource_group_name = "climsys-dashboard-dev"
create_shared_resources = false
location            = "australiasoutheast"
acr_name            = "macquarieacr"
acr_resource_group  = "macquarie-acr-rg"
acr_location        = "australiasoutheast"
create_acr_resource_group = false
create_acr = false
keyvault_name       = "restapikv-dev"
restapi_container_app_name  = "restapi-dev"
report_worker_job_name      = "report-worker-dev"
report_storage_account_name = "stclimsysreportsmigdev"
# Base URL of the external climate data service the report worker calls.
climate_api_url = "https://csrd.climsystems.com"


environment_name    = "restapi-app-env-dev"
tfstate_resource_group = "climsys-dashboard-dev"
tfstate_storage_account = "stclimsysdev"
tfstate_container_name = "tfstate"
tfstate_key = "restapi-dev.tfstate"
create_tfstate_resources = false


