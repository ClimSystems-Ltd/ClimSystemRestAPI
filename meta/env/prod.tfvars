# prod 环境变量
resource_group_name = "climsys-dashboard-dev"
location            = "australiasoutheast"
acr_name            = "macquarieacr"
acr_resource_group  = "macquarie-acr-rg"
acr_location        = "australiasoutheast"
keyvault_name       = "macquariekv-dev"
restapi_container_app_name  = "restapi-dev"

environment_name    = "restapi-app-env-dev"
tfstate_resource_group = "climsys-tf-dev"
tfstate_storage_account = "climsystfstoragedev"
tfstate_container_name = "tfstate"
tfstate_key = "restapi-dev.tfstate"