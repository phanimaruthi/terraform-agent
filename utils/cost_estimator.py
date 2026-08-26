"""
utils/cost_estimator.py — Infracost Financial Gate & Pre-Apply Cost Estimator
=============================================================================
Provides automated pre-apply infrastructure cost estimation and budget policy
evaluation using Infracost CLI (if available) or an intelligent cloud heuristic engine.
"""

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class ResourceCostItem:
    resource_name: str
    resource_type: str
    unit: str
    monthly_cost_usd: float
    details: str = ""


@dataclass
class CostEstimateReport:
    total_monthly_usd: float
    currency: str = "USD"
    items: list[ResourceCostItem] = field(default_factory=list)
    budget_limit_usd: float = 10000.0
    budget_passed: bool = True
    engine_used: str = "heuristic"
    warnings: list[str] = field(default_factory=list)

    @property
    def total_monthly_cost_usd(self) -> float:
        """Alias for total_monthly_usd."""
        return self.total_monthly_usd

    @property
    def resource_breakdown(self) -> dict[str, float]:
        """Returns map of resource_name to monthly_cost_usd."""
        return {item.resource_name: item.monthly_cost_usd for item in self.items}

    def render_table(self) -> str:
        lines = [
            "+--------------------------------------------------------------------------+",
            "|                     PRE-APPLY COST ESTIMATION REPORT                     |",
            "+--------------------------------------------------------------------------+",
            f"  * Estimation Engine  : {self.engine_used.upper()}",
            f"  * Monthly Budget Cap : ${self.budget_limit_usd:,.2f}",
            f"  * Est. Monthly Total : ${self.total_monthly_usd:,.2f} {self.currency}",
            f"  * Budget Evaluation  : {'PASSED [OK]' if self.budget_passed else 'EXCEEDED [ALERT]'}",
            "----------------------------------------------------------------------------",
            f"{'RESOURCE / COMPONENT':<45} | {'MONTHLY COST (USD)':>20}",
            "----------------------------------------------------------------------------",
        ]
        for item in self.items:
            lines.append(f"{item.resource_name[:44]:<45} | ${item.monthly_cost_usd:>18,.2f}")
        lines.append("----------------------------------------------------------------------------")
        lines.append(f"{'TOTAL ESTIMATED MONTHLY SPEND':<45} | ${self.total_monthly_usd:>18,.2f}")
        lines.append("============================================================================")
        return "\n".join(lines)


class InfracostEstimator:
    """Calculates pre-apply infrastructure cost estimates and evaluates budget gates."""

    def __init__(self, budget_limit_usd: float = 10000.0) -> None:
        self.budget_limit_usd = budget_limit_usd
        self._infracost_path = shutil.which("infracost")

    def estimate(self, workspace_dir: Path) -> CostEstimateReport:
        """Runs infracost CLI if present, otherwise performs intelligent heuristics."""
        if self._infracost_path:
            try:
                return self._run_infracost_cli(workspace_dir)
            except Exception as exc:
                log.warning("Infracost CLI run failed (%s). Falling back to heuristic pricing.", exc)

        return self._run_heuristic_pricing(workspace_dir)

    def _run_infracost_cli(self, workspace_dir: Path) -> CostEstimateReport:
        cmd = [self._infracost_path, "breakdown", "--path", str(workspace_dir), "--format", "json"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"Infracost failed (code {proc.returncode}): {proc.stderr}")

        data = json.loads(proc.stdout)
        total_monthly = float(data.get("totalMonthlyCost", 0.0) or 0.0)
        items: list[ResourceCostItem] = []

        projects = data.get("projects", [])
        for proj in projects:
            breakdown = proj.get("breakdown", {})
            for res in breakdown.get("resources", []):
                name = res.get("name", "unknown")
                rtype = res.get("resourceType", "")
                m_cost = float(res.get("monthlyCost", 0.0) or 0.0)
                items.append(ResourceCostItem(
                    resource_name=name,
                    resource_type=rtype,
                    unit="month",
                    monthly_cost_usd=m_cost,
                ))

        passed = total_monthly <= self.budget_limit_usd
        return CostEstimateReport(
            total_monthly_usd=total_monthly,
            items=items,
            budget_limit_usd=self.budget_limit_usd,
            budget_passed=passed,
            engine_used="infracost-cli",
        )

    def _run_heuristic_pricing(self, workspace_dir: Path) -> CostEstimateReport:
        """Industry baseline pricing heuristics for Azure, AWS, and GCP resources."""
        hcl = ""
        for tf_file in workspace_dir.glob("*.tf"):
            try:
                hcl += "\n" + tf_file.read_text(encoding="utf-8")
            except Exception:
                pass

        # Standard average monthly baseline estimates (USD)
        price_book = {
            "azurerm_firewall": 912.50,
            "azurerm_bastion_host": 138.70,
            "azurerm_virtual_network_gateway": 140.00,
            "azurerm_linux_virtual_machine": 73.00,
            "azurerm_windows_virtual_machine": 110.00,
            "azurerm_cosmosdb_account": 240.00,
            "azurerm_redis_cache": 58.00,
            "azurerm_servicebus_namespace": 10.00,
            "azurerm_cdn_frontdoor_profile": 35.00,
            "azurerm_container_app_environment": 45.00,
            "azurerm_container_app": 25.00,
            "azurerm_log_analytics_workspace": 30.00,
            "azurerm_key_vault": 5.00,
            # AWS
            "aws_nat_gateway": 32.85,
            "aws_lb": 22.50,
            "aws_db_instance": 85.00,
            "aws_rds_cluster": 180.00,
            "aws_instance": 45.00,
            "aws_networkfirewall_firewall": 475.00,
            "aws_ec2_transit_gateway": 73.00,
            "aws_wafv2_web_acl": 10.00,
            "aws_route53_resolver_endpoint": 90.00,
            "aws_elasticache_cluster": 60.00,
            "aws_dynamodb_table": 15.00,
            "aws_ecs_cluster": 0.00,
        }

        items: list[ResourceCostItem] = []
        total = 0.0

        matches = re.findall(r'resource\s+"([^"]+)"\s+"([^"]+)"', hcl)
        for rtype, rname in matches:
            cost = price_book.get(rtype, 10.00)
            items.append(ResourceCostItem(
                resource_name=f"{rtype}.{rname}",
                resource_type=rtype,
                unit="month",
                monthly_cost_usd=cost,
            ))
            total += cost

        passed = total <= self.budget_limit_usd
        return CostEstimateReport(
            total_monthly_usd=round(total, 2),
            items=items,
            budget_limit_usd=self.budget_limit_usd,
            budget_passed=passed,
            engine_used="cloud-pricing-heuristic",
        )
