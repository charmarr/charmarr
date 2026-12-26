output "app_name" {
  description = "Application name"
  value       = juju_application.plex.name
}

output "model_uuid" {
  description = "Juju model UUID"
  value       = var.model_uuid
}

output "provides" {
  description = "Map of provided endpoints for integration"
  value = {
    media_server      = "media-server"
    crowsnest         = "crowsnest"
    metrics_endpoint  = "metrics-endpoint"
    grafana_dashboard = "grafana-dashboard"
  }
}

output "requires" {
  description = "Map of required endpoints for integration"
  value = {
    media_storage = "media-storage"
    media_manager = "media-manager"
    ingress       = "ingress"
    logging       = "logging"
    charm_tracing = "charm-tracing"
  }
}
