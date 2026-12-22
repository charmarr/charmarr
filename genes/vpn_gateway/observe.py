# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from ipaddress import ip_address

from arrna import Unknown
from arrna.ports import Kube
from genes.vpn_gateway.facts import ApiServer, ClusterDns

# Canonical Kubernetes calls it coredns, microk8s and kubeadm kube-dns.
DNS_SERVICES = ("coredns", "kube-dns")


def api_server(kube: Kube) -> ApiServer | Unknown:
    slices = kube.find(
        "discovery.k8s.io/v1",
        "EndpointSlice",
        "default",
        {"kubernetes.io/service-name": "kubernetes"},
    )
    addresses = sorted(
        {
            str(ip_address(address))
            for found in slices
            for endpoint in found.get("endpoints") or []
            for address in endpoint.get("addresses") or []
        }
    )
    ports = {port["port"] for found in slices for port in found.get("ports") or []}
    if not addresses or len(ports) != 1:
        return Unknown(reason="Waiting for the Kubernetes API server's address")
    return ApiServer(addresses=tuple(addresses), port=ports.pop())


def cluster_dns(kube: Kube) -> ClusterDns | Unknown:
    for name in DNS_SERVICES:
        service = kube.get("v1", "Service", name, "kube-system")
        if service and (ip := service.get("spec", {}).get("clusterIP")):
            return ClusterDns(ip=ip)
    return Unknown(reason=f"No cluster DNS service in kube-system ({', '.join(DNS_SERVICES)})")
