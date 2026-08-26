"""
utils/gap_analyzer.py — Pre-Generation Architecture Gap & Duplicate Analyzer
=============================================================================
Inspects extracted architecture graphs before code generation to identify:
1. Explicit resources detected in the input (diagram, spec, spreadsheet).
2. Duplicates and multi-region singletons consolidated (e.g. Cosmos DB, Defender).
3. Inferred missing parameters (CIDRs, subnets, route tables, IAM roles, encryption).
4. Formats a structured Human Review Card for pre-generation approval.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class PreGenReviewCard:
    cloud_provider: str
    topology_type: str
    explicit_resources: list[str] = field(default_factory=list)
    consolidated_duplicates: list[str] = field(default_factory=list)
    inferred_defaults: list[str] = field(default_factory=list)
    security_posture: list[str] = field(default_factory=list)
    has_critical_ambiguity: bool = False

    def render(self) -> str:
        lines = [
            "+--------------------------------------------------------------------------+",
            "|       PHASE 1.8 · PRE-GENERATION ARCHITECTURE & ASSUMPTIONS REVIEW       |",
            "+--------------------------------------------------------------------------+",
            f"  * Target Cloud Provider  : {self.cloud_provider.upper()}",
            f"  * Detected Topology Type : {self.topology_type.replace('_', ' ').title()}",
            "----------------------------------------------------------------------------",
            "  [1] EXPLICITLY DETECTED IN ARCHITECTURE INPUT:",
        ]
        if self.explicit_resources:
            for item in self.explicit_resources:
                lines.append(f"    * {item}")
        else:
            lines.append("    * (General cloud architecture specification)")

        lines.append("")
        lines.append("  [2] DUPLICATES & SINGLETONS CONSOLIDATED:")
        if self.consolidated_duplicates:
            for item in self.consolidated_duplicates:
                lines.append(f"    * {item}")
        else:
            lines.append("    * No duplicate resource collisions detected [OK]")

        lines.append("")
        lines.append("  [3] IDENTIFIED GAPS & AUTO-INJECTED PRODUCTION DEFAULTS:")
        if self.inferred_defaults:
            for item in self.inferred_defaults:
                lines.append(f"    * {item}")
        else:
            lines.append("    * Complete architecture specification provided [OK]")

        lines.append("")
        lines.append("  [4] BASELINE SECURITY & GOVERNANCE ENFORCEMENT:")
        if self.security_posture:
            for item in self.security_posture:
                lines.append(f"    * {item}")

        lines.append("============================================================================")
        return "\n".join(lines)


class ArchitectureGapAnalyzer:
    """Analyzes architecture payloads to produce human review cards."""

    def analyze(self, architecture_json: dict[str, Any], cloud_provider: str = "azure") -> PreGenReviewCard:
        cloud = architecture_json.get("cloud_provider") or cloud_provider
        topology = architecture_json.get("topology_type") or "standard"
        resources = architecture_json.get("resources", [])
        services = architecture_json.get("services", [])
        vnets = architecture_json.get("virtual_networks", [])
        connections = architecture_json.get("connections", [])

        explicit: list[str] = []
        consolidated: list[str] = []
        inferred: list[str] = []
        security: list[str] = []

        # 1. Classify explicit resources
        if vnets:
            vnet_names = [v.get("id") or v.get("name") or "vnet" for v in vnets]
            explicit.append(f"{len(vnets)} Virtual Networks: {', '.join(vnet_names[:6])}")
        
        service_names = [s.get("name") or s.get("id") or s.get("type", "service") for s in services]
        if service_names:
            explicit.append(f"Workload Services: {', '.join(service_names[:8])}")

        for r in resources:
            rt = r.get("type", "")
            rn = r.get("name", "")
            if rt and f"{rt} ({rn})" not in explicit and not any(rn in s for s in explicit):
                if len(explicit) < 8:
                    explicit.append(f"{rt} ({rn})")

        # 2. Identify Duplicates & Consolidations
        # Azure Cosmos DB multi-region consolidation
        cosmos_svcs = [s for s in services if "cosmos" in str(s.get("type", "")).lower() or "cosmos" in str(s.get("name", "")).lower()]
        if len(cosmos_svcs) > 1:
            consolidated.append(
                f"Detected {len(cosmos_svcs)} regional Cosmos DB icons -> Consolidated into 1 Global Multi-Region Account with failover priorities (priority 0, 1)"
            )

        # Database instances (e.g. AWS RDS in multiple subnets/AZs)
        db_svcs = [s for s in services if "db" in str(s.get("type", "")).lower() or "rds" in str(s.get("type", "")).lower()]
        if len(db_svcs) > 1 and "multi_az" in topology:
            consolidated.append(
                f"Detected {len(db_svcs)} database nodes -> Consolidated to Multi-AZ Primary + Standby DB Subnet Group"
            )

        # 3. Identify Gaps & Auto-Injected Defaults
        # Missing CIDRs
        missing_cidrs = False
        for v in vnets:
            if not v.get("cidr") and not v.get("address_space"):
                missing_cidrs = True
        if missing_cidrs or not vnets:
            if cloud.lower() == "aws":
                inferred.append("Missing VPC CIDR -> Injected non-overlapping blocks: 10.0.0.0/16, 10.1.0.0/16, 10.2.0.0/16")
            else:
                inferred.append("Missing VNet Address Spaces -> Injected non-overlapping CIDRs: 10.0.0.0/16, 10.1.0.0/16")

        # Missing Ingress Routes (e.g. Front Door / ALB)
        has_fd = any("frontdoor" in str(s).lower() for s in services) or any("frontdoor" in str(r.get("type", "")).lower() for r in resources)
        if has_fd:
            inferred.append("Front Door Ingress Chain -> Auto-injected Endpoints, Origin Groups, Regional Origins, and Routing Rules")

        # Missing Peering
        if len(vnets) > 1:
            inferred.append(f"Inter-VNet Peering -> Generated bi-directional peering mesh connecting {len(vnets)} Virtual Networks")

        # Transit Gateway
        has_tgw = any("transit" in str(s).lower() or "tgw" in str(s).lower() for s in services) or "hub_and_spoke" in topology
        if has_tgw and cloud.lower() == "aws":
            inferred.append("Transit Routing -> Auto-injected TGW VPC Attachments + Spoke Route Table entries routing to Hub Firewall")

        # 4. Security & Governance Baseline
        security.append("Zero-Trust RBAC: SystemAssigned Managed Identities & Least-Privilege IAM Roles")
        security.append("Data Protection: Enforced KMS / SSE-AES256 storage encryption at rest")
        security.append("Network Guard: No 0.0.0.0/0 ingress on sensitive administrative or database ports")
        security.append("Enterprise Tagging: Injected { Environment = 'Production', ManagedBy = 'Terraform-Agent' }")

        return PreGenReviewCard(
            cloud_provider=cloud,
            topology_type=topology,
            explicit_resources=explicit,
            consolidated_duplicates=consolidated,
            inferred_defaults=inferred,
            security_posture=security,
        )
