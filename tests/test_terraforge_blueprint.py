"""
tests/test_terraforge_blueprint.py — Unit tests for TerraForge Blueprint extensions.
==================================================================================
Tests:
1. IRG Document & Closed Edge Taxonomy serialization & fingerprinting
2. DocumentationReportGenerator 16-section report generation
3. ApprovalToken issuance and plan binding verification
4. Externalized Policy Bundle loading in PolicyGuard
5. DrawIO Vector Diagram parsing in UniversalInputLoader
"""

import json
from pathlib import Path
import pytest

from utils.irg_schema import IRGDocument, IRGNode, IRGEdge, EdgeRelation, MultiplicitySpec
from utils.report_generator import DocumentationReportGenerator
from utils.governance import GovernanceAuthority
from utils.policy_guard import PolicyGuard
from utils.input_loader import UniversalInputLoader
from utils.architecture_reconciler import FidelityReport, DimensionScore


def test_irg_schema_and_fingerprints(tmp_path: Path):
    doc = IRGDocument(
        run_id="test_run_123",
        target_cloud="aws",
        nodes=[
            IRGNode(
                node_id="n.net.hub",
                taxonomy_id="network.virtual_network",
                name="hub_vpc",
                attributes={"cidr": "10.0.0.0/16"},
            ),
            IRGNode(
                node_id="n.net.spoke",
                taxonomy_id="network.virtual_network",
                name="spoke_vpc",
                multiplicity=MultiplicitySpec(kind="set", instances=[{"name": "spoke_1"}]),
            ),
        ],
        edges=[
            IRGEdge(
                edge_id="e1",
                from_node="n.net.spoke",
                to_node="n.net.hub",
                relation=EdgeRelation.PEERS_WITH,
            )
        ],
    )

    json_path, lock_path = doc.save_to_workspace(tmp_path)
    assert json_path.exists()
    assert lock_path.exists()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["run_id"] == "test_run_123"
    assert len(data["nodes"]) == 2
    assert data["edges"][0]["relation"] == "PEERS_WITH"

    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    assert "n.net.hub" in lock_data["node_fingerprints"]
    assert len(lock_data["node_fingerprints"]["n.net.hub"]) == 16


def test_report_generator(tmp_path: Path):
    doc_gen = DocumentationReportGenerator(workspace_dir=tmp_path)
    
    mock_fidelity = FidelityReport(
        overall_score=95,
        status="APPROVED [OK]",
        dimension_scores=[DimensionScore("Topology", 95, "PASS", ["Verified"])],
    )
    mock_policy = type("MockPolicyResult", (), {"risk_score": 0, "violations": [], "bundle_id": "ps_test"})()

    docs = doc_gen.generate(
        run_id="run_test",
        cloud="aws",
        arch_spec={"resources": [{"name": "app_vpc", "type": "aws_vpc", "tier": "network"}], "topology_type": "3_tier"},
        fidelity_report=mock_fidelity,
        policy_result=mock_policy,
        version_set={"aws": "6.60.0"},
        source_desc="Test Diagram",
    )

    assert docs["generation_report"].exists()
    assert docs["version_manifest"].exists()
    assert docs["control_coverage"].exists()
    assert docs["assumptions"].exists()

    report_text = docs["generation_report"].read_text(encoding="utf-8")
    assert "TerraForge Infrastructure Generation Report" in report_text
    assert "§ 1 · Executive Summary" in report_text
    assert "§ 16 · Reproduction Contract" in report_text


def test_governance_approval_token():
    gov = GovernanceAuthority(secret_key="unit_test_key")
    plan_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    token = gov.issue_approval_token(
        run_id="run_gov_test",
        plan_sha256=plan_sha,
        approver_email="lead@company.com",
    )

    is_valid, msg = token.is_valid_for_plan(plan_sha)
    assert is_valid is True

    # Tampered plan SHA should fail
    is_valid_tampered, tampered_msg = token.is_valid_for_plan("bad_sha_123")
    assert is_valid_tampered is False
    assert "Plan SHA-256 mismatch" in tampered_msg

    # Mark token used
    token.mark_used()
    is_valid_after_use, _ = token.is_valid_for_plan(plan_sha)
    assert is_valid_after_use is False


def test_policy_guard_loads_ucm_bundle():
    guard = PolicyGuard()
    assert guard.bundle_path.exists()
    assert guard.bundle_path.name == "terraform.rego"


def test_input_loader_drawio_xml(tmp_path: Path):
    drawio_file = tmp_path / "arch.drawio"
    drawio_file.write_text("""
    <mxGraphModel>
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
        <mxCell id="node1" value="Hub VPC" style="rounded=1;" vertex="1" parent="1"/>
        <mxCell id="node2" value="Spoke 1" style="rounded=1;" vertex="1" parent="1"/>
        <mxCell id="edge1" value="Peering" style="edgeStyle=orthogonalEdgeStyle;" edge="1" source="node1" target="node2" parent="1"/>
      </root>
    </mxGraphModel>
    """, encoding="utf-8")

    loaded = UniversalInputLoader.load(input_path=drawio_file, cloud_provider="aws")
    assert loaded.primary_file_type == "vector_diagram"
    assert "Hub VPC" in loaded.extracted_text
    assert "Spoke 1" in loaded.extracted_text
    assert "from 'node1' to 'node2'" in loaded.extracted_text
