"""
tests/test_infra_spec.py — Unit tests for InfraSpec Pydantic intermediate representation.
"""

import pytest
from pydantic import ValidationError

from utils.infra_spec import (
    InfraSpec,
    NetworkSpec,
    SubnetSpec,
    SecurityRule,
    SecurityGroupSpec,
    ComputeSpec,
    DatabaseSpec,
    StorageBucketSpec,
    LoadBalancerSpec,
    ListenerSpec,
    DNSRecordSpec,
    IAMRoleSpec,
    validate_cidr,
)


class TestCIDRValidation:
    def test_valid_cidrs(self):
        assert validate_cidr("10.0.0.0/16") == "10.0.0.0/16"
        assert validate_cidr("192.168.1.0/24") == "192.168.1.0/24"
        assert validate_cidr("0.0.0.0/0") == "0.0.0.0/0"
        assert validate_cidr("172.16.0.0/12") == "172.16.0.0/12"

    def test_invalid_cidr_format(self):
        with pytest.raises(ValueError, match="Invalid CIDR"):
            validate_cidr("10.0.0.0")

        with pytest.raises(ValueError, match="Invalid CIDR"):
            validate_cidr("10.0.0.0/33")

        with pytest.raises(ValueError, match="Invalid CIDR"):
            validate_cidr("999.0.0.0/16")


class TestSubnetSpec:
    def test_valid_subnet(self):
        subnet = SubnetSpec(name="app-subnet", cidr_block="10.0.1.0/24", is_public=False)
        assert subnet.name == "app-subnet"
        assert subnet.cidr_block == "10.0.1.0/24"
        assert subnet.is_public is False

    def test_invalid_subnet_cidr(self):
        with pytest.raises(ValidationError):
            SubnetSpec(name="bad-subnet", cidr_block="not-a-cidr")


class TestSecurityRule:
    def test_valid_port_range(self):
        rule = SecurityRule(description="Allow HTTPS", from_port=443, to_port=443, cidr_blocks=["0.0.0.0/0"])
        assert rule.from_port == 443
        assert rule.protocol == "tcp"

    def test_invalid_port_range(self):
        with pytest.raises(ValidationError):
            SecurityRule(description="Bad port", from_port=70000, to_port=70000)


class TestInfraSpec:
    def test_complete_infraspec(self):
        spec = InfraSpec(
            provider="azure",
            region="eastus",
            environment="production",
            networks=[
                NetworkSpec(
                    name="hub-vnet",
                    cidr_block="10.0.0.0/16",
                    subnets=[
                        SubnetSpec(name="fw-subnet", cidr_block="10.0.1.0/24"),
                        SubnetSpec(name="mgmt-subnet", cidr_block="10.0.2.0/24"),
                    ],
                )
            ],
            security_groups=[
                SecurityGroupSpec(
                    name="hub-nsg",
                    ingress_rules=[
                        SecurityRule(description="SSH", from_port=22, to_port=22, cidr_blocks=["10.0.0.0/8"])
                    ],
                )
            ],
            compute_instances=[
                ComputeSpec(name="bastion-vm", instance_type="Standard_B2s", count=1)
            ],
            databases=[
                DatabaseSpec(name="app-db", engine="postgres", instance_class="Standard_D2s_v3")
            ],
            storage_buckets=[
                StorageBucketSpec(name="app-storage-acct", encrypted=True, versioning=True)
            ],
            load_balancers=[
                LoadBalancerSpec(
                    name="app-gateway",
                    type="application",
                    listeners=[ListenerSpec(port=443, protocol="HTTPS")],
                )
            ],
            additional_resources=[
                {"id": "avnm_1", "type": "azurerm_network_manager", "name": "hub-avnm"}
            ],
            extraction_confidence=0.92,
        )

        assert spec.resource_count() == 7
        assert spec.provider == "azure"
        assert spec.extraction_confidence == 0.92

        summary = spec.summary()
        assert "Provider: azure" in summary
        assert "Networks: 1" in summary
        assert "Subnets: 2" in summary
        assert "Additional Resources: 1" in summary

    def test_invalid_provider(self):
        with pytest.raises(ValidationError):
            InfraSpec(provider="alibaba_cloud")

    def test_invalid_confidence_range(self):
        with pytest.raises(ValidationError):
            InfraSpec(extraction_confidence=1.5)
