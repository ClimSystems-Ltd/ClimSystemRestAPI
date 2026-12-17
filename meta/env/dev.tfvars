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
# Report worker climate data. The ClimateHub v3 API (/api/v3/app, /api/v3/index)
# is only on the office network (http://192.168.20.194:9999), not reachable from
# Azure, so dev uses synthetic data for now. csrd.climsystems.com is a different
# (order-based) API and does not serve /api/v3/app.
# TODO: set climate_api_url (Azure-reachable v3 API) and climate_api_email,
# then turn climate_data_mock off.
climate_data_mock = true
# CI data request output (Hamilton, the 12 report variables, of which CI
# returns 9) instead of the synthetic data: "v1" or "v2", each reads its own
# bundled response. It takes precedence over climate_data_mock. Every site gets
# these values. Empty: back to the mock.
climate_data_ci_version = "v2"
climate_api_url   = ""
climate_api_email = ""


environment_name    = "restapi-app-env-dev"
tfstate_resource_group = "climsys-dashboard-dev"
tfstate_storage_account = "stclimsysdev"
tfstate_container_name = "tfstate"
tfstate_key = "restapi-dev.tfstate"
create_tfstate_resources = false


