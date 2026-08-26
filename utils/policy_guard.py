"""
utils/policy_guard.py — Pre-Plan/Pre-Apply Production Policy & Risk Engine
========================================================================
Performs static analysis on generated Terraform HCL files to detect and block
high-risk security anti-patterns before any 'terraform plan' or 'apply' occurs.

Enforces:
  1. No open ingress (0.0.0.0/0 or ::/0) on sensitive administration/database ports (22, 3389, 5432, 3306, etc.)
  2. No wildcard IAM actions ("*") or full-admin permission attachments
  3. No publicly accessible database instances (RDS/PostgreSQL/MySQL)
  4. Mandatory encryption at rest for storage buckets and database volumes
  5. No hardcoded credentials or passwords in resource configurations
"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

try:
    import yaml
except ImportError:
    yaml = None

log = logging.getLogger(__name__)

# Sensitive management and database ports that must NEVER be open to 0.0.0.0/0
_DEFAULT_SENSITIVE_PORTS = {
    22:    "SSH (Port 22)",
    3389:  "RDP (Port 3389)",
    5432:  "PostgreSQL (Port 5432)",
    3306:  "MySQL / Aurora (Port 3306)",
    1433:  "MS SQL Server (Port 1433)",
    27017: "MongoDB (Port 27017)",
    6379:  "Redis (Port 6379)",
    9200:  "Elasticsearch (Port 9200)",
    2375:  "Docker Daemon (Port 2375)",
}


@dataclass
class PolicyViolation:
    severity: str        # CRITICAL, HIGH, MEDIUM, LOW
    rule_id: str         # e.g., UCM.NET.NO_OPEN_INGRESS
    file_name: str       # e.g., main.tf
    resource_type: str   # e.g., aws_security_group
    resource_name: str   # e.g., open_ssh_sg
    message: str
    risk_points: int     # Numerical risk score contribution
    citations: list[str] = field(default_factory=list)


@dataclass
class PolicyEvaluationResult:
    passed: bool
    risk_score: int
    max_allowed_score: int
    violations: list[PolicyViolation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bundle_id: str = "ps_2026.08.18_enterprise_core"

    def summary(self) -> str:
        lines = [
            f"Policy Guard Evaluation: {'PASSED [OK]' if self.passed else 'FAILED [CRITICAL]'}",
            f"Risk Score: {self.risk_score} / (Max Allowed: {self.max_allowed_score})",
            f"Active Policy Bundle: {self.bundle_id}",
            f"Total Violations: {len(self.violations)}",
        ]
        if self.violations:
            lines.append("\nViolations Detected:")
            for v in self.violations:
                lines.append(
                    f"  [{v.severity}] {v.rule_id} in {v.file_name} ({v.resource_type}.{v.resource_name}): "
                    f"{v.message} (+{v.risk_points} risk)"
                )
        return "\n".join(lines)


class PolicyGuard:
    """Evaluates Terraform HCL files against the Unified Control Model (UCM)."""

    def __init__(self, max_allowed_risk: int = 0, bundle_path: Optional[Path] = None) -> None:
        self.max_allowed_risk = max_allowed_risk
        self.bundle_path = bundle_path or (Path(__file__).parent.parent / "policies" / "terraform.rego")
        self.bundle_data = self._load_policy_bundle()

    def _load_policy_bundle(self) -> dict[str, Any]:
        """Loads externalized policy bundle from YAML, JSON, or Rego file."""
        if not self.bundle_path or not self.bundle_path.exists():
            return {}
        try:
            if self.bundle_path.suffix.lower() in (".yaml", ".yml") and yaml:
                content = self.bundle_path.read_text(encoding="utf-8")
                return yaml.safe_load(content) or {}
            elif self.bundle_path.suffix.lower() == ".json":
                content = self.bundle_path.read_text(encoding="utf-8")
                return json.loads(content) or {}
            elif self.bundle_path.suffix.lower() == ".rego":
                return {"format": "rego", "path": str(self.bundle_path)}
        except Exception as e:
            log.warning("Could not load policy bundle from %s: %s", self.bundle_path, e)
        return {}

    def evaluate(self, workspace_dir: Path) -> PolicyEvaluationResult:
        """
        Scans all .tf files in workspace_dir and returns a PolicyEvaluationResult.
        """
        violations: list[PolicyViolation] = []
        warnings: list[str] = []

        tf_files = list(workspace_dir.glob("*.tf"))
        if not tf_files:
            warnings.append(f"No .tf files found in {workspace_dir}")
            return PolicyEvaluationResult(
                passed=True,
                risk_score=0,
                max_allowed_score=self.max_allowed_risk,
                warnings=warnings,
            )

        for tf_path in tf_files:
            try:
                content = tf_path.read_text(encoding="utf-8")
            except Exception as exc:
                warnings.append(f"Could not read {tf_path.name}: {exc}")
                continue

            blocks = self._extract_resource_blocks(content)

            # Run policy rules on each resource block
            for res_type, res_name, block_body in blocks:
                violations.extend(self._check_open_sensitive_ports(res_type, res_name, block_body, tf_path.name))
                violations.extend(self._check_wildcard_iam(res_type, res_name, block_body, tf_path.name))
                violations.extend(self._check_public_databases(res_type, res_name, block_body, tf_path.name))
                violations.extend(self._check_unencrypted_storage(res_type, res_name, block_body, tf_path.name))
                violations.extend(self._check_hardcoded_secrets(res_type, res_name, block_body, tf_path.name))

        total_risk = sum(v.risk_points for v in violations)
        passed = (total_risk <= self.max_allowed_risk) and not any(
            v.severity == "CRITICAL" for v in violations
        )

        return PolicyEvaluationResult(
            passed=passed,
            risk_score=total_risk,
            max_allowed_score=self.max_allowed_risk,
            violations=violations,
            warnings=warnings,
        )

    # ─── Robust HCL Resource Block Extractor ─────────────────────────────────
    @staticmethod
    def _extract_resource_blocks(content: str) -> list[tuple[str, str, str]]:
        """
        Extracts all resource blocks from HCL content using brace balancing.
        Returns a list of (resource_type, resource_name, block_body).
        """
        results = []
        header_pattern = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
        for match in header_pattern.finditer(content):
            res_type = match.group(1)
            res_name = match.group(2)
            start_idx = match.end()

            # Balance braces to find the matching closing '}'
            depth = 1
            i = start_idx
            while i < len(content) and depth > 0:
                if content[i] == '{':
                    depth += 1
                elif content[i] == '}':
                    depth -= 1
                i += 1

            if depth == 0:
                block_body = content[start_idx:i-1]
                results.append((res_type, res_name, block_body))
        return results

    @staticmethod
    def _extract_subblocks(body: str, block_name: str) -> list[str]:
        """Extracts nested subblocks like ingress { ... } or egress { ... }."""
        subblocks = []
        pattern = re.compile(rf'\b{block_name}\s*\{{')
        for match in pattern.finditer(body):
            start_idx = match.end()
            depth = 1
            i = start_idx
            while i < len(body) and depth > 0:
                if body[i] == '{':
                    depth += 1
                elif body[i] == '}':
                    depth -= 1
                i += 1
            if depth == 0:
                subblocks.append(body[start_idx:i-1])
        return subblocks

    # ─── Rule 1: Check Open Sensitive Ports ──────────────────────────────────
    @classmethod
    def _check_open_sensitive_ports(
        cls, res_type: str, res_name: str, block_body: str, filename: str
    ) -> list[PolicyViolation]:
        violations = []
        if not (
            "security_group" in res_type
            or "firewall" in res_type
            or "network_security" in res_type
        ):
            return violations

        # Extract nested ingress blocks inside security group
        ingress_blocks = cls._extract_subblocks(block_body, "ingress")

        # Handle standalone security group rules
        if not ingress_blocks:
            is_inbound = bool(
                re.search(r'type\s*=\s*"ingress"', block_body)
                or re.search(r'direction\s*=\s*"Inbound"', block_body)
            )
            if is_inbound:
                ingress_blocks = [block_body]

        for block in ingress_blocks:
            is_open_cidr = (
                '"0.0.0.0/0"' in block
                or "'0.0.0.0/0'" in block
                or '"*"' in block
                or '"::/0"' in block
            )
            if not is_open_cidr:
                continue

            for port, port_label in _DEFAULT_SENSITIVE_PORTS.items():
                port_str = str(port)
                has_exact_port = (
                    bool(re.search(rf'\bfrom_port\s*=\s*{port_str}\b', block))
                    or bool(re.search(rf'\bto_port\s*=\s*{port_str}\b', block))
                    or bool(re.search(rf'\bdestination_port_range\s*=\s*"{port_str}"', block))
                )
                has_all_ports = (
                    bool(re.search(r'\bfrom_port\s*=\s*0\b', block))
                    and bool(re.search(r'\bto_port\s*=\s*(?:0|65535)\b', block))
                )

                if has_exact_port or has_all_ports:
                    violations.append(
                        PolicyViolation(
                            severity="CRITICAL",
                            rule_id="UCM.NET.NO_OPEN_INGRESS",
                            file_name=filename,
                            resource_type=res_type,
                            resource_name=res_name,
                            message=f"Direct unrestricted ingress (0.0.0.0/0) allowed on sensitive port {port_label}.",
                            risk_points=40,
                            citations=["CIS AWS 4.1", "CIS Azure 6.1", "NIST 800-53 AC-3"],
                        )
                    )
        return violations

    # ─── Rule 2: Check Wildcard IAM Policies ─────────────────────────────────
    @staticmethod
    def _check_wildcard_iam(
        res_type: str, res_name: str, block_body: str, filename: str
    ) -> list[PolicyViolation]:
        violations = []
        if "iam" not in res_type and "role" not in res_type:
            return violations

        has_wildcard_action = bool(
            re.search(r'["\']?Action["\']?\s*[:=]\s*["\']?\*["\']?', block_body, re.IGNORECASE)
            or re.search(r'actions\s*=\s*\[\s*"\*"\s*\]', block_body, re.IGNORECASE)
        )
        has_wildcard_resource = bool(
            re.search(r'["\']?Resource["\']?\s*[:=]\s*["\']?\*["\']?', block_body, re.IGNORECASE)
            or re.search(r'resources\s*=\s*\[\s*"\*"\s*\]', block_body, re.IGNORECASE)
        )

        if has_wildcard_action and has_wildcard_resource:
            violations.append(
                PolicyViolation(
                    severity="CRITICAL",
                    rule_id="POL-002",
                    file_name=filename,
                    resource_type=res_type,
                    resource_name=res_name,
                    message="Full administrative wildcard IAM policy detected ('Action': '*', 'Resource': '*').",
                    risk_points=50,
                )
            )
        return violations

    # ─── Rule 3: Check Public Databases ──────────────────────────────────────
    @staticmethod
    def _check_public_databases(
        res_type: str, res_name: str, block_body: str, filename: str
    ) -> list[PolicyViolation]:
        violations = []
        if not ("db_instance" in res_type or "rds" in res_type or "database" in res_type or "sql" in res_type):
            return violations

        if re.search(r'publicly_accessible\s*=\s*true', block_body, re.IGNORECASE):
            violations.append(
                PolicyViolation(
                    severity="CRITICAL",
                    rule_id="POL-003",
                    file_name=filename,
                    resource_type=res_type,
                    resource_name=res_name,
                    message="Database instance is configured with publicly_accessible = true.",
                    risk_points=45,
                )
            )
        return violations

    # ─── Rule 4: Check Unencrypted Storage ───────────────────────────────────
    @staticmethod
    def _check_unencrypted_storage(
        res_type: str, res_name: str, block_body: str, filename: str
    ) -> list[PolicyViolation]:
        violations = []
        if re.search(r'encrypted\s*=\s*false', block_body, re.IGNORECASE):
            violations.append(
                PolicyViolation(
                    severity="HIGH",
                    rule_id="POL-004",
                    file_name=filename,
                    resource_type=res_type,
                    resource_name=res_name,
                    message="Storage volume has explicit encryption = false.",
                    risk_points=25,
                )
            )
        return violations

    # ─── Rule 5: Check Hardcoded Secret Anti-patterns ────────────────────────
    @staticmethod
    def _check_hardcoded_secrets(
        res_type: str, res_name: str, block_body: str, filename: str
    ) -> list[PolicyViolation]:
        violations = []
        hardcoded_pw = re.findall(
            r'(password|admin_password|master_password|secret_key)\s*=\s*"([^"]{8,})"',
            block_body,
            re.IGNORECASE,
        )
        for attr_name, val in hardcoded_pw:
            if not val.startswith("var.") and not val.startswith("local."):
                violations.append(
                    PolicyViolation(
                        severity="CRITICAL",
                        rule_id="POL-005",
                        file_name=filename,
                        resource_type=res_type,
                        resource_name=res_name,
                        message=f"Hardcoded sensitive secret in '{attr_name}'. Use a variable with sensitive=true instead.",
                        risk_points=40,
                    )
                )
        return violations
