output "app_name" {
  description = "Application name"
  value       = juju_application.flaresolverr.name
}

output "model_uuid" {
  description = "Juju model UUID"
  value       = var.model_uuid
}

output "provides" {
  description = "Map of provided endpoints for integration"
  value = {
    flaresolverr      = "flaresolverr"
    crowsnest         = "crowsnest"
    metrics_endpoint  = "metrics-endpoint"
    grafana_dashboard = "grafana-dashboard"
  }
}

output "requires" {
  description = "Map of required endpoints for integration"
  value = {
    logging          = "logging"
    charm_tracing    = "charm-tracing"
  }
}
