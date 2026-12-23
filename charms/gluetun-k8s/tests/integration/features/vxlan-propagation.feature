Feature: VXLAN ID Propagation
  Test that VXLAN ID config changes propagate to client containers.

  Background:
    Given the gluetun-k8s charm is deployed with valid VPN config
    And the probe charm is deployed
    And the probe is related to gluetun via vpn-gateway
    And the gluetun config is set to defaults

  Scenario: Default VXLAN ID is used in client containers
    Then the probe client containers should use VXLAN ID 42

  Scenario: VXLAN ID change propagates to client containers
    When the gluetun config "vxlan-id" is set to "100"
    Then the probe client containers should use VXLAN ID 100

  Scenario: Cluster CIDRs change propagates to client containers
    When the gluetun config "cluster-cidrs" is updated
    Then the probe client containers should use the new cluster CIDRs
