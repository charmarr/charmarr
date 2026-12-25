# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

# The stack as users deploy it, from this repo's module, into a model the test made.
variable "model_uuid" {
  type = string
}

variable "channel" {
  type    = string
  default = "latest/edge"
}

variable "wireguard_private_key" {
  type      = string
  sensitive = true
}

variable "cluster_cidrs" {
  type = string
}

# Without a VPN account the test runs a WireGuard server in the model, for gluetun's custom provider.
variable "vpn" {
  type = object({
    provider             = optional(string, "protonvpn")
    endpoint_ip          = optional(string, "")
    wireguard_public_key = optional(string, "")
    wireguard_addresses  = optional(string, "")
  })
  default = {}
}

module "charmarr" {
  source = "../../../../terraform/charmarr"

  model = {
    uuid = var.model_uuid
  }
  channel = var.channel

  storage_backend = "storage-class"
  storage_class   = "csi-rawfile-default"
  access_mode     = "ReadWriteOnce"
  storage_size    = "1Gi"

  wireguard_private_key = var.wireguard_private_key
  vpn_provider          = var.vpn.provider
  vpn_endpoint_ip       = var.vpn.endpoint_ip
  wireguard_public_key  = var.vpn.wireguard_public_key
  wireguard_addresses   = var.vpn.wireguard_addresses
  cluster_cidrs         = var.cluster_cidrs

  # Jellyfin bootstraps itself and Seerr off it, so the whole stack reaches
  # active. Plex would sit in waiting forever pending a manual claim token.
  media_server = "jellyfin"
  enable_seerr = true
}
