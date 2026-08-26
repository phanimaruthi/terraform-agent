"""
tests/test_spec_extractor.py — Unit tests for Phase 1.3 SpecExtractor.
"""

import pytest

from utils.spec_extractor import SpecExtractor, extract_and_validate


def test_spec_extractor_basic_aws():
    raw_payload = {
        "cloud_provider": "aws",
        "topology_type": "3_tier",
        "description": "3-tier AWS web architecture",
        "resources": [
            {
                "id": "vpc_1",
                "type": "aws_vpc",
                "name": "production-vpc",
                "tier": "hub",
                "properties": {"cidr_block": "10.0.0.0/16"},
            },
            {
                "id": "subnet_pub",
                "type": "aws_subnet",
                "name": "public-subnet-1",
                "tier": "public_ingress",
                "properties": {"cidr_block": "10.0.1.0/24", "availability_zone": "us-east-1a"},
            },
            {
                "id": "sg_web",
                "type": "aws_security_group",
                "name": "web-sg",
                "tier": "public_ingress",
                "properties": {
                    "ingress_rules": [
                        {"from_port": 443, "to_port": 443, "protocol": "tcp", "cidr_blocks": ["0.0.0.0/0"]}
                    ]
                },
            },
            {
                "id": "ec2_app",
                "type": "aws_instance",
                "name": "app-server",
                "tier": "app_private",
                "properties": {"instance_type": "t3.medium"},
            },
            {
                "id": "db_main",
                "type": "aws_db_instance",
                "name": "postgres-db",
                "tier": "db_private",
                "properties": {"engine": "postgres", "instance_class": "db.t3.medium"},
            },
            {
                "id": "bucket_assets",
                "type": "aws_s3_bucket",
                "name": "app-assets-bucket",
                "tier": "shared_services",
                "properties": {"encryption": True, "versioning": True},
            },
            {
                "id": "alb_web",
                "type": "aws_lb",
                "name": "web-alb",
                "tier": "public_ingress",
                "properties": {"type": "application"},
            },
        ],
    }

    spec = extract_and_validate(raw_payload, cloud_provider="aws", is_image_input=False)

    assert spec.provider == "aws"
    assert len(spec.networks) == 1
    assert spec.networks[0].name == "production-vpc"
    assert spec.networks[0].cidr_block == "10.0.0.0/16"

    assert len(spec.security_groups) == 1
    assert spec.security_groups[0].name == "web-sg"

    assert len(spec.compute_instances) == 1
    assert spec.compute_instances[0].instance_type == "t3.medium"

    assert len(spec.databases) == 1
    assert spec.databases[0].engine == "postgres"

    assert len(spec.storage_buckets) == 1
    assert spec.storage_buckets[0].name == "app-assets-bucket"

    assert len(spec.load_balancers) == 1
    assert spec.load_balancers[0].name == "web-alb"

    assert spec.extraction_confidence == 1.0


def test_spec_extractor_image_confidence_warning():
    raw_payload = {
        "cloud_provider": "azure",
        "topology_type": "hub_and_spoke",
        "description": "Azure AVNM Hub-Spoke",
        "resources": [
            {
                "id": "vnet_hub",
                "type": "azurerm_virtual_network",
                "name": "hub-vnet",
                "properties": {"address_space": ["10.0.0.0/16"]},
            }
        ],
    }

    spec = extract_and_validate(raw_payload, cloud_provider="azure", is_image_input=True)

    assert spec.extraction_confidence <= 0.7
    assert any("CONFIDENCE WARNING" in note for note in spec.extraction_notes)
