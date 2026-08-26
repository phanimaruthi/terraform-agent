"""
tests/test_gap_analyzer.py — Tests for Pre-Generation Architecture Gap Analyzer & Security Knowledge Base
"""

import pytest
from utils.gap_analyzer import ArchitectureGapAnalyzer
from utils.context_builder import ContextBuilder


def test_gap_analyzer_azure_cosmos_duplicate():
    analyzer = ArchitectureGapAnalyzer()
    arch_json = {
        "cloud_provider": "azure",
        "topology_type": "hub_and_spoke",
        "virtual_networks": [
            {"id": "vnet-eastus", "name": "vnet-eastus"},
            {"id": "vnet-westus2", "name": "vnet-westus2"},
        ],
        "services": [
            {"id": "cosmos-eastus", "name": "cosmos-eastus", "type": "cosmosdb"},
            {"id": "cosmos-westus2", "name": "cosmos-westus2", "type": "cosmosdb"},
        ],
    }

    card = analyzer.analyze(arch_json, "azure")
    assert card.cloud_provider == "azure"
    assert len(card.consolidated_duplicates) >= 1
    assert "Cosmos DB" in card.consolidated_duplicates[0]
    assert len(card.inferred_defaults) >= 1
    rendered = card.render()
    assert "PHASE 1.8 · PRE-GENERATION ARCHITECTURE & ASSUMPTIONS REVIEW" in rendered


def test_gap_analyzer_aws_hub_spoke():
    analyzer = ArchitectureGapAnalyzer()
    arch_json = {
        "cloud_provider": "aws",
        "topology_type": "hub_and_spoke",
        "virtual_networks": [
            {"id": "vpc-hub", "name": "vpc-hub"},
            {"id": "vpc-spoke1", "name": "vpc-spoke1"},
        ],
        "services": [
            {"id": "rds-db-1", "name": "rds-db-1", "type": "aws_db_instance"},
            {"id": "tgw", "name": "tgw", "type": "aws_ec2_transit_gateway"},
        ],
    }

    card = analyzer.analyze(arch_json, "aws")
    assert card.cloud_provider == "aws"
    assert any("Transit Routing" in item for item in card.inferred_defaults)
    assert any("Zero-Trust RBAC" in item for item in card.security_posture)


from utils.security_rag import SecurityRAGRetriever


def test_security_snippets_loader():
    rag = SecurityRAGRetriever()
    sec_ctx = rag.get_security_context("aws", ["aws_s3_bucket", "aws_security_group"])
    assert isinstance(sec_ctx, str)
    assert len(sec_ctx) > 0
    assert "S3" in sec_ctx or "Security" in sec_ctx
