output "app_name" {
  description = "Application name"
  value       = juju_application.crowsnest.name
}

output "model_uuid" {
  description = "Juju model UUID"
  value       = var.model_uuid
}

output "provides" {
  description = "Map of provided endpoints for integration"
  value = {
    metrics_endpoint  = "metrics-endpoint"
    grafana_dashboard = "grafana-dashboard"
    grafana_source    = "grafana-source"
    sloth             = "sloth"
  }
}

output "requires" {
  description = "Map of required endpoints for integration"
  value = {
    crowsnest     = "crowsnest"
    ingress       = "ingress"
    logging       = "logging"
    charm_tracing = "charm-tracing"
  }
}
