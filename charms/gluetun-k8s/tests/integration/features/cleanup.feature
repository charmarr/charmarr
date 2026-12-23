Feature: VPN Client Cleanup
  Test that VPN client resources are removed when relation is broken.

  Background:
    Given the gluetun-k8s charm is deployed with valid VPN config
    And the probe charm is deployed
    And the probe is related to gluetun via vpn-gateway

  Scenario: Client containers are removed on relation broken
    When the vpn-gateway relation is removed
    Then the probe should not have gateway-init container
    And the probe should not have gateway-sidecar container

  Scenario: Client ConfigMap is removed on relation broken
    When the vpn-gateway relation is removed
    Then no gateway-client ConfigMap for the probe should exist

  Scenario: Charm remains active after relation removed
    When the vpn-gateway relation is removed
    Then the gluetun charm should be active
    And the probe charm should be active
