# qa 环境变量
resource_group_name = "climsys-dashboard-qa"
location            = "australiasoutheast"
acr_name            = "macquarieacr"
acr_resource_group  = "macquarie-acr-rg"
acr_location        = "australiasoutheast"
keyvault_name       = "restapikv-qa"
restapi_container_app_name  = "restapi-qa"

environment_name    = "restapi-app-env-qa"
tfstate_resource_group = "climsys-tf-qa"
tfstate_storage_account = "climsystfstorageqa"
tfstate_container_name = "tfstate"
tfstate_key = "restapi-qa.tfstate"
file_storage_account_name = "climsystemdataqa"
file_storage_container_name = "climsystemdatafileqa"

create_network_resources = true
vnet_name = "climsys-vnet-qa"
vnet_address_space = ["10.51.0.0/16"]
aca_subnet_name = "aca-subnet-qa"
aca_subnet_address_prefixes = ["10.51.1.0/24"]
private_endpoint_subnet_name = "private-endpoint-subnet-qa"
private_endpoint_subnet_address_prefixes = ["10.51.2.0/24"]

# Backend container app non-sensitive environment variables
backend_container_app_environment_variables = {
  FRONTEND_URL                          = "https://dashboard-frontend-qa.bluedesert-b3f56e2f.australiasoutheast.azurecontainerapps.io"
  FABRIC_WORKSPACE_ID                   = "0ca4fcca-6d47-4a6c-ba65-a5472259b7b3"
  FABRIC_LAKEHOUSE_ID                   = "b2b58111-cbb7-4425-9dc5-8173c5256c11"
  FABRIC_ITEM_ID                        = "8987cf3a-4397-4270-905e-4c9b0e452d15"
  FABRIC_UDF_ITEM_ID                    = "66c26c43-d190-40e4-bff0-e5169f71ea75"
  FABRIC_UDF_NAME                       = "render_map_element_png"
  FABRIC_UDF_NAME_MAP_REPORT            = "render_map_element_png"
  FABRIC_UDF_NAME_ASSET_REPORT          = "render_asset_map_element_png"
  FABRIC_ITEM_ID_FOR_SHAPEFILES         = "fda0496c-bcd5-440f-82d1-6acb34cc7679"

  BI_REPORT_ID_POINT                    = "f844e4a6-1a42-4859-a1ef-e68c2df4c2dd"
  BI_REPORT_ID_SHAPEFILE                = "5ab665bd-ab3c-4b3d-b5da-b1e320f2c90b"
  BI_PAGINATED_VISUAL_REPORT_ID         = "73677fb5-3b1d-4beb-ad08-b8075a160485"
  BI_REPORT_ID_MAP_REPORT               = "73677fb5-3b1d-4beb-ad08-b8075a160485"
  BI_REPORT_ID_ASSET_REPORT             = "0811c790-2126-4495-9fc4-33eb0101d395"
  BI_REQUIRED_DATASET_ID_ASSET_REPORT   = "8571d4c1-352a-417e-9d61-199a1f7e5469"
  BI_SHAPEFILE_STATIC_URL               = "https://app.fabric.microsoft.com/groups/0ca4fcca-6d47-4a6c-ba65-a5472259b7b3/reports/5ab665bd-ab3c-4b3d-b5da-b1e320f2c90b/9f957a6012723e0f9290?ctid=109cec53-a877-42eb-93e8-b9f5c282ba38&experience=fabric-developer"
}