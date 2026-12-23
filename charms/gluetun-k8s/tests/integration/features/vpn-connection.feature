Feature: VPN Connection
  Test that gluetun establishes VPN and becomes active.

  Background:
    Given the gluetun-k8s charm is deployed with valid VPN config

  Scenario: VPN connects and charm becomes active
    Then the gluetun charm should be active
    And the gluetun charm status should show a VPN IP

  Scenario: The probe routes traffic through VPN
    Given the probe charm is deployed
    And the probe is related to gluetun via vpn-gateway
    Then the probe external IP should match the gluetun VPN IP

  Scenario: The probe has VXLAN interface configured
    Given the probe charm is deployed
    And the probe is related to gluetun via vpn-gateway
    Then the probe should have a vxlan interface
