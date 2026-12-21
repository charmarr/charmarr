output "app_name" {
  description = "Application name"
  value       = juju_application.radarr.name
}

output "model_uuid" {
  description = "Juju model UUID"
  value       = var.model_uuid
}

output "provides" {
  description = "Map of provided endpoints for integration"
  value = {
    media_manager     = "media-manager"
    crowsnest         = "crowsnest"
    metrics_endpoint  = "metrics-endpoint"
    grafana_dashboard = "grafana-dashboard"
  }
}

output "requires" {
  description = "Map of required endpoints for integration"
  value = {
    media_indexer        = "media-indexer"
    download_client      = "download-client"
    media_storage        = "media-storage"
    vpn_gateway          = "vpn-gateway"
    velero_backup_config = "velero-backup-config"
    ingress              = "ingress"
    logging              = "logging"
    charm_tracing        = "charm-tracing"
  }
}
