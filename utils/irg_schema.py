"""
utils/irg_schema.py — Infrastructure Requirement Graph (IRG) Schema & Closed Edge Taxonomy
========================================================================================
Implements the TerraForge IRG contract (Section 8 of Blueprint):
- Closed Edge Taxonomy (15 formal relations)
- Typed IRG Nodes with stable node_id and content fingerprints
- Incremental re-emission fingerprinting
- Serialization to irg/irg.json and irg/irg.lock
"""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class EdgeRelation(str, Enum):
    """Closed Edge Taxonomy defining legal dependency and flow semantics."""
    CONTAINS = "CONTAINS"
    PEERS_WITH = "PEERS_WITH"
    ROUTES_TO = "ROUTES_TO"
    ALLOWS_INGRESS_FROM = "ALLOWS_INGRESS_FROM"
    INVOKES = "INVOKES"
    PUBLISHES_TO = "PUBLISHES_TO"
    SUBSCRIBES_TO = "SUBSCRIBES_TO"
    READS_FROM = "READS_FROM"
    WRITES_TO = "WRITES_TO"
    ASSUMES_ROLE = "ASSUMES_ROLE"
    DEPENDS_ON = "DEPENDS_ON"
    LOGS_TO = "LOGS_TO"
    ENCRYPTS_WITH = "ENCRYPTS_WITH"
    RESOLVES_VIA = "RESOLVES_VIA"
    BALANCES = "BALANCES"
    REPLICATES_TO = "REPLICATES_TO"


@dataclass
class MultiplicitySpec:
    kind: str = "single"  # single | set | toggle | fixed_n
    key_field: Optional[str] = "name"
    instances: list[dict[str, Any]] = field(default_factory=list)
    source: Optional[str] = None


@dataclass
class IRGNode:
    node_id: str
    taxonomy_id: str
    name: str
    role: str = "resource"
    group_id: str = "default"
    multiplicity: MultiplicitySpec = field(default_factory=MultiplicitySpec)
    attributes: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    confidence: float = 1.0
    evidence: list[dict[str, Any]] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        """Computes content fingerprint for incremental re-emission."""
        payload = {
            "taxonomy": self.taxonomy_id,
            "name": self.name,
            "attrs": self.attributes,
            "multiplicity": asdict(self.multiplicity),
        }
        raw = json.dumps(payload, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class IRGEdge:
    edge_id: str
    from_node: str
    to_node: str
    relation: EdgeRelation
    directed: bool = True
    cardinality: str = "one_to_one"
    properties: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    signals: dict[str, Any] = field(default_factory=dict)
    resolution: str = "auto"  # auto | human_confirmed | archetype_inferred


@dataclass
class IRGDocument:
    irg_version: str = "1.4"
    run_id: str = "run_default"
    revision: int = 1
    target_cloud: str = "aws"
    target_regions: list[str] = field(default_factory=lambda: ["us-east-1"])
    target_environments: list[str] = field(default_factory=lambda: ["dev", "prod"])
    patterns: list[dict[str, Any]] = field(default_factory=list)
    nodes: list[IRGNode] = field(default_factory=list)
    edges: list[IRGEdge] = field(default_factory=list)
    constraints: list[dict[str, Any]] = field(default_factory=list)
    assumptions: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "irg_version": self.irg_version,
            "run_id": self.run_id,
            "revision": self.revision,
            "target": {
                "clouds": [self.target_cloud],
                "regions": self.target_regions,
                "environments": self.target_environments,
            },
            "patterns": self.patterns,
            "nodes": [
                {
                    "node_id": n.node_id,
                    "fingerprint": n.fingerprint,
                    "taxonomy_id": n.taxonomy_id,
                    "name": n.name,
                    "role": n.role,
                    "group_id": n.group_id,
                    "multiplicity": asdict(n.multiplicity),
                    "attributes": n.attributes,
                    "tags": n.tags,
                    "confidence": n.confidence,
                    "evidence": n.evidence,
                }
                for n in self.nodes
            ],
            "edges": [
                {
                    "edge_id": e.edge_id,
                    "from": e.from_node,
                    "to": e.to_node,
                    "relation": e.relation.value if isinstance(e.relation, EdgeRelation) else str(e.relation),
                    "directed": e.directed,
                    "cardinality": e.cardinality,
                    "properties": e.properties,
                    "confidence": e.confidence,
                    "signals": e.signals,
                    "resolution": e.resolution,
                }
                for e in self.edges
            ],
            "constraints": self.constraints,
            "assumptions": self.assumptions,
            "unresolved": self.unresolved,
        }

    def save_to_workspace(self, workspace_dir: Path) -> tuple[Path, Path]:
        """Saves irg.json and irg.lock to workspace directory."""
        irg_dir = workspace_dir / "irg"
        irg_dir.mkdir(parents=True, exist_ok=True)
        
        json_path = irg_dir / "irg.json"
        lock_path = irg_dir / "irg.lock"

        data = self.to_dict()
        json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        lock_data = {
            "run_id": self.run_id,
            "revision": self.revision,
            "node_fingerprints": {n.node_id: n.fingerprint for n in self.nodes},
        }
        lock_path.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

        return json_path, lock_path

    @classmethod
    def from_architecture_json(
        cls,
        architecture_json: dict[str, Any],
        cloud_provider: str = "aws",
        run_id: str = "run_default",
    ) -> "IRGDocument":
        """Constructs an IRGDocument directly from Vision/Spec extraction payload."""
        doc = cls(
            run_id=run_id,
            target_cloud=architecture_json.get("cloud_provider", cloud_provider),
            target_regions=[architecture_json.get("region", "us-east-1")] if isinstance(architecture_json.get("region"), str) else architecture_json.get("regions", ["us-east-1"]),
        )

        # 1. Parse nodes
        raw_resources = architecture_json.get("resources", [])
        if not raw_resources and "services" in architecture_json:
            raw_resources = architecture_json["services"]

        for idx, res in enumerate(raw_resources):
            node_id = str(res.get("id") or res.get("name") or f"node_{idx}")
            taxonomy_id = str(res.get("type") or "generic_resource")
            name = str(res.get("name") or node_id)
            role = str(res.get("role") or res.get("tier") or "resource")
            group_id = str(res.get("tier") or res.get("region") or "default")
            attrs = res.get("properties", {})
            if not isinstance(attrs, dict):
                attrs = {"spec": str(attrs)}
            
            node = IRGNode(
                node_id=node_id,
                taxonomy_id=taxonomy_id,
                name=name,
                role=role,
                group_id=group_id,
                attributes=attrs,
                tags={"ManagedBy": "TerraForge-Agent", "Provider": doc.target_cloud},
                confidence=float(res.get("confidence", 0.95)),
            )
            doc.nodes.append(node)

        # 2. Parse edges from connections or traffic_flows or depends_on
        edge_idx = 0
        
        # Format A: connections = [[src, dst, relation], ...]
        raw_conns = architecture_json.get("connections", [])
        for conn in raw_conns:
            if isinstance(conn, (list, tuple)) and len(conn) >= 3:
                src, dst, rel_str = str(conn[0]), str(conn[1]), str(conn[2]).upper().replace(" ", "_")
                # Map relation string to EdgeRelation enum or fallback to DEPENDS_ON
                try:
                    rel = EdgeRelation(rel_str)
                except ValueError:
                    rel_mapping = {
                        "CONSUMES": EdgeRelation.SUBSCRIBES_TO,
                        "WRITES_TO": EdgeRelation.WRITES_TO,
                        "READS_FROM": EdgeRelation.READS_FROM,
                        "ROUTES_TO": EdgeRelation.ROUTES_TO,
                        "PUBLISHES": EdgeRelation.PUBLISHES_TO,
                        "USES_SECRETS": EdgeRelation.DEPENDS_ON,
                        "MONITORS": EdgeRelation.LOGS_TO,
                        "STORES_LOGS": EdgeRelation.LOGS_TO,
                    }
                    rel = rel_mapping.get(rel_str, EdgeRelation.DEPENDS_ON)

                edge = IRGEdge(
                    edge_id=f"edge_{edge_idx}",
                    from_node=src,
                    to_node=dst,
                    relation=rel,
                    directed=True,
                )
                doc.edges.append(edge)
                edge_idx += 1

        # Format B: traffic_flows = [{"source": ..., "target": ..., "via": ...}]
        raw_flows = architecture_json.get("traffic_flows", [])
        for flow in raw_flows:
            src = str(flow.get("source", ""))
            dst = str(flow.get("target", ""))
            if src and dst:
                edge = IRGEdge(
                    edge_id=f"edge_{edge_idx}",
                    from_node=src,
                    to_node=dst,
                    relation=EdgeRelation.ROUTES_TO,
                    properties={"via": flow.get("via", ""), "description": flow.get("description", "")},
                )
                doc.edges.append(edge)
                edge_idx += 1

        # Format C: resource depends_on
        for res in raw_resources:
            src_id = str(res.get("id") or res.get("name") or "")
            for dep in res.get("depends_on", []):
                dep_str = str(dep)
                if src_id and dep_str:
                    edge = IRGEdge(
                        edge_id=f"edge_{edge_idx}",
                        from_node=src_id,
                        to_node=dep_str,
                        relation=EdgeRelation.DEPENDS_ON,
                    )
                    doc.edges.append(edge)
                    edge_idx += 1

        return doc
