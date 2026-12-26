output "app_name" {
  description = "Application name"
  value       = juju_application.seerr.name
}

output "model_uuid" {
  description = "Juju model UUID"
  value       = var.model_uuid
}

output "provides" {
  description = "Map of provided endpoints for integration"
  value = {
    crowsnest            = "crowsnest"
    velero_backup_config = "velero-backup-config"
    metrics_endpoint     = "metrics-endpoint"
  }
}

output "requires" {
  description = "Map of required endpoints for integration"
  value = {
    media_manager = "media-manager"
    media_server  = "media-server"
    ingress       = "ingress"
    logging       = "logging"
    charm_tracing = "charm-tracing"
  }
}
