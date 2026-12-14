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
  }
}

