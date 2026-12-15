terraform {
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      # 3.117 adds azurerm_container_app_job (report worker).
      version = "~> 3.117"
    }
  }
}

provider "azurerm" {
  skip_provider_registration = true

  features {
    key_vault {
      # Secrets Terraform deletes stay soft-deleted (recoverable for the
      # vault's retention period) instead of being purged.
      purge_soft_delete_on_destroy    = false
      recover_soft_deleted_key_vaults = true
    }
  }
}

