# Dev Terraform for Automated Deployment

Provisions ACR, Key Vault, and Container Apps with managed identity-based image pull (no ACR admin credentials).

## Prerequisites

- Install and login with Azure CLI: `az login`
- Install Terraform (>= 1.0)
- (Optional) Azure Storage Account for remote state backend

## Remote State Backend Setup

If you want to use remote state in Azure:

```powershell
# Create resource group and storage account for state
$rg = "rg-terraform-state"
$sa = "tfstate$(Get-Random -Minimum 10000 -Maximum 99999)"
az group create --name $rg --location eastus
az storage account create --resource-group $rg --name $sa --sku Standard_LRS
az storage container create --name tfstate --account-name $sa

# Set GitHub repo variables or local shell env first:
# TFSTATE_RESOURCE_GROUP, TFSTATE_STORAGE_ACCOUNT, TFSTATE_CONTAINER_NAME, TFSTATE_KEY

# Initialize with backend
cd meta/tf
terraform init \
  -backend-config="resource_group_name=$rg" \
  -backend-config="storage_account_name=$sa" \
  -backend-config="container_name=tfstate" \
  -backend-config="key=restapi-dev.tfstate"
```

Dev state lives in storage account `stclimsysdev` (resource group `climsys-dashboard-dev`), container `tfstate`, key `restapi-dev.tfstate`.

Or use local state (not recommended for shared CI/CD):

```powershell
cd meta/tf
terraform init
```

## Quick Start (Local State)

```powershell
cd meta/tf
terraform init
terraform plan
terraform apply -auto-approve
```

## Security & Architecture

- **ACR**: No admin credentials; Container App uses system-assigned managed identity with `AcrPull` RBAC.
- **Key Vault**: App secrets stored; Container App has `get` and `list` permissions via managed identity.
- **Container App**: Terraform creates the shared Container Apps environment plus both backend/frontend apps; images are updated by workflow, and each app has system-assigned identity with `AcrPull` RBAC.

All resources tagged with `-dev` suffix.

## GitHub Actions CI/CD

Deploy via `.github/workflows/deploy-dev.yml`. Triggered on push to `master` branch or PR to `master`.
Requires repository secrets:
- `AZURE_CREDENTIALS`: JSON object with Service Principal credentials (see setup below)

Requires repository variables for the remote state backend:
- `TFSTATE_RESOURCE_GROUP`
- `TFSTATE_STORAGE_ACCOUNT`
- `TFSTATE_CONTAINER_NAME`
- `TFSTATE_KEY`

The deploy workflows read these Terraform outputs from the same state:
- `acr_name`
- `resource_group_name`
- `restapi_container_app_name`
- `location`
- `acr_resource_group`
- `acr_location`
- `keyvault_name`
- `tfstate_resource_group`
- `tfstate_storage_account`
- `tfstate_container_name`
- `tfstate_key`
- `create_shared_resources`
- `create_acr_resource_group`
- `create_acr`
- `create_tfstate_resources`

The deploy workflow supports `dev` only (state key `restapi-dev.tfstate`). qa and prod were removed for now; add a tfvars file and the workflow option back to set one up.

Set `create_shared_resources = false` in env tfvars files when `climsys-dashboard-*`, `macquarieacr`, and `macquarie-acr-rg` already exist. Set `create_tfstate_resources = false` when the backend resource group, storage account, and `tfstate` container already exist.

### Setting up GitHub Secrets for Service Principal (SP-github-deploy)

```powershell
# Get your SP-github-deploy credentials (client-id, client-secret, tenant-id, subscription-id)
# Then create a JSON credentials file and set as GitHub secret

$creds = @{
  clientId       = "YOUR_CLIENT_ID"
  clientSecret   = "YOUR_CLIENT_SECRET"
  subscriptionId = "YOUR_SUBSCRIPTION_ID"
  tenantId       = "YOUR_TENANT_ID"
} | ConvertTo-Json

# Add as GitHub repository secret named "AZURE_CREDENTIALS"
```

## Next Steps

- Update `image` in `main.tf` to your actual container image location.
- Add production environment with TF vars (`.tfvars`) for separate stacks.
- Enable Key Vault RBAC and remove Azure AD service principal.
- Use Terraform workspaces or separate directories for QA/Prod.
