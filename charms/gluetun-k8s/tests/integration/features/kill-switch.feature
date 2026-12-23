Feature: VPN Kill Switch
  Test the firewall in the client's pod keeps its traffic off the internet without the VPN.

  Background:
    Given the gluetun-k8s charm is deployed with valid VPN config
    And the probe charm is deployed
    And the probe is related to gluetun via vpn-gateway

  Scenario: Kill switch is in the client's pod
    Then the probe should have a kill switch

  Scenario: Kill switch blocks external traffic when VPN is down
    When the gluetun container is stopped
    Then the probe should not be able to reach external IPs

  Scenario: Kill switch is removed on relation removal
    When the vpn-gateway relation is removed
    Then the probe should be able to reach external IPs
