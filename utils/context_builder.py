"""
utils/context_builder.py — RAG Context Assembler
=================================================
Orchestrates the full retrieval pipeline:

  1. Extract resource types + cloud provider from Vision Agent JSON
  2. Check DocStore for cached schemas (TTL = 7 days)
  3. For missing/stale types:
       a. Hit registry.terraform.io API → get latest provider version
       b. Run SchemaExtractor → populate DocStore
  4. Build a formatted context string for the IaC / Repair Agent prompts

The returned context string is injected verbatim into Gemini's prompt so the
LLM generates Terraform using ONLY verified attribute names and versions.
"""

import logging
from pathlib import Path
from typing import Any

from utils.doc_store import DocStore
from utils.registry_fetcher import RegistryFetcher
from utils.schema_extractor import SchemaExtractor
from utils.security_rag import SecurityRAGRetriever

log = logging.getLogger(__name__)

# ─── Provider type → terraform provider name mapping ─────────────────────────
_CLOUD_TO_PROVIDER: dict[str, str] = {
    "azure": "azurerm",
    "aws":   "aws",
    "gcp":   "google",
}

# ─── Deprecation hints injected into context for known legacy resources ───────
_DEPRECATION_HINTS: dict[str, str] = {
    "azurerm_postgresql_server":
        "DEPRECATED — use azurerm_postgresql_flexible_server instead",
    "azurerm_sql_server":
        "DEPRECATED — use azurerm_mssql_server instead",
    "azurerm_sql_database":
        "DEPRECATED — use azurerm_mssql_database instead",
    "aws_elasticache_cluster":
        "Prefer aws_elasticache_replication_group for production (multi-AZ)",
    "google_container_cluster":
        "Set remove_default_node_pool=true and manage node pools separately",
}


class ContextBuilder:
    """
    Retrieves and assembles Terraform Registry context for a given
    architecture JSON payload.
    """

    def __init__(
        self,
        doc_store: DocStore | None = None,
        fetcher: RegistryFetcher | None = None,
        cache_dir: Path | None = None,
        force_refresh: bool = False,
    ) -> None:
        self._store = doc_store or DocStore()
        self._fetcher = fetcher or RegistryFetcher()
        self._cache_dir = cache_dir
        self._force_refresh = force_refresh

    # ─── Public API ──────────────────────────────────────────────────────────

    def build(
        self,
        architecture_json: dict[str, Any],
        cloud_provider: str = "azure",
    ) -> str:
        """
        Main entry point.  Given the Vision Agent output, returns a
        formatted context string ready to inject into an LLM prompt.

        Args:
            architecture_json: The structured dict from VisionAgent.
            cloud_provider:    "azure" | "aws" | "gcp"

        Returns:
            Multi-line string with resource schemas, version constraints,
            and deprecation warnings — grounded on live registry data.
        """
        provider_type = _CLOUD_TO_PROVIDER.get(cloud_provider.lower(), "azurerm")
        resource_types = self._extract_resource_types(architecture_json, include_complementary=True)

        if not resource_types:
            log.warning("ContextBuilder: no resource types found in architecture JSON")
            return ""

        log.info(
            "ContextBuilder: building context for %d resource types (provider: %s)",
            len(resource_types),
            provider_type,
        )

        # Step 1 — get (or refresh) the latest provider version
        provider_version = self._resolve_provider_version(provider_type)
        self.provider_version = provider_version

        # Step 2 — find which types are missing / stale in the cache
        if self._force_refresh:
            missing_types = resource_types
            log.info("ContextBuilder: force_refresh=True — re-fetching all schemas")
        else:
            missing_types = self._store.get_missing_types(resource_types)

        # Step 3 — extract and store schemas for missing types
        if missing_types:
            log.info(
                "ContextBuilder: %d types missing from cache — extracting from provider schema ...",
                len(missing_types),
            )
            extractor = SchemaExtractor(self._store)
            stored = extractor.extract_and_store(
                provider_type=provider_type,
                provider_version=provider_version,
                resource_types=missing_types,
            )
            log.info("ContextBuilder: stored %d new schemas", stored)
        else:
            log.info("ContextBuilder: all schemas served from cache ✓")

        # Step 4 — retrieve and format
        schemas = self._store.bulk_get_schemas(resource_types)
        context = self._format_context(
            schemas=schemas,
            provider_type=provider_type,
            provider_version=provider_version,
            requested_types=resource_types,
        )
        log.info("ContextBuilder: context built (%d chars)", len(context))
        return context

    # ─── Internal helpers ────────────────────────────────────────────────────

    @staticmethod
    def _extract_resource_types(
        architecture_json: dict[str, Any],
        include_complementary: bool = False,
    ) -> list[str]:
        """Pulls the unique list of resource types and optional complementary wiring types from the Vision Agent JSON."""
        resources = architecture_json.get("resources", [])
        seen: set[str] = set()
        result: list[str] = []
        
        complementary_map: dict[str, list[str]] = {
            "azurerm_cdn_frontdoor_profile": [
                "azurerm_cdn_frontdoor_endpoint",
                "azurerm_cdn_frontdoor_origin_group",
                "azurerm_cdn_frontdoor_origin",
                "azurerm_cdn_frontdoor_route",
            ],
            "azurerm_container_app": [
                "azurerm_container_app_environment",
                "azurerm_role_assignment",
            ],
            "azurerm_linux_function_app": [
                "azurerm_service_plan",
                "azurerm_storage_account",
                "azurerm_role_assignment",
            ],
            "azurerm_virtual_network": [
                "azurerm_subnet",
                "azurerm_virtual_network_peering",
            ],
            "azurerm_log_analytics_workspace": [
                "azurerm_monitor_diagnostic_setting",
            ],
            "aws_lb": [
                "aws_lb_target_group",
                "aws_lb_listener",
                "aws_lb_target_group_attachment",
            ],
            "aws_ec2_transit_gateway": [
                "aws_ec2_transit_gateway_vpc_attachment",
                "aws_ec2_transit_gateway_route_table",
            ],
            "aws_cloudwatch_event_bus": [
                "aws_cloudwatch_event_rule",
                "aws_cloudwatch_event_target",
                "aws_lambda_permission",
            ],
            "aws_cloudwatch_event_rule": [
                "aws_cloudwatch_event_target",
                "aws_lambda_permission",
            ],
            "aws_lambda_function": [
                "aws_iam_role",
                "aws_cloudwatch_log_group",
            ],
            "aws_sfn_state_machine": [
                "aws_iam_role",
            ],
            "aws_apigatewayv2_api": [
                "aws_apigatewayv2_stage",
                "aws_apigatewayv2_route",
                "aws_apigatewayv2_integration",
            ],
            "aws_sns_topic": [
                "aws_sns_topic_subscription",
                "aws_sqs_queue",
            ],
        }

        for r in resources:
            rt = r.get("type", "").strip()
            if rt and rt not in seen:
                seen.add(rt)
                result.append(rt)
                if include_complementary:
                    for comp in complementary_map.get(rt, []):
                        if comp not in seen:
                            seen.add(comp)
                            result.append(comp)
        return result

    def _resolve_provider_version(self, provider_type: str) -> str:
        """
        Returns the latest provider version — from cache if fresh,
        or from the Registry API if stale / missing.
        """
        namespace = f"hashicorp/{provider_type}"
        cached = self._store.get_provider_version(namespace)
        if cached and not self._force_refresh:
            log.info("Provider version from cache: %s = %s", namespace, cached)
            return cached

        try:
            latest = self._fetcher.get_latest_provider_version(provider_type)
            self._store.save_provider_version(namespace, latest)
            return latest
        except Exception as exc:
            log.warning(
                "Could not fetch provider version for '%s': %s — using fallback '~> 3.0'",
                provider_type,
                exc,
            )
            # Fallback version constraints per provider
            fallbacks = {"azurerm": "3.116.0", "aws": "5.62.0", "google": "5.40.0"}
            return fallbacks.get(provider_type, "3.0.0")

    @staticmethod
    def _format_context(
        schemas: dict[str, dict],
        provider_type: str,
        provider_version: str,
        requested_types: list[str],
    ) -> str:
        """
        Formats the schemas into a structured context block for the LLM.
        """
        lines: list[str] = [
            "=" * 70,
            "TERRAFORM REGISTRY CONTEXT & ANTON BABENKO BEST PRACTICES",
            "Source: registry.terraform.io + antonbabenko/terraform-skill",
            "Use ONLY the arguments listed below for each resource type.",
            "=" * 70,
            "",
            f"Provider:         hashicorp/{provider_type}",
            f"Version constraint: ~> {provider_version}",
            f"Version pin (providers.tf): version = \"~> {provider_version}\"",
            "",
            "ANTON BABENKO TERRAFORM-SKILL STANDARDS:",
            "  * BLOCK ORDERING: count/for_each -> arguments -> tags -> depends_on -> lifecycle",
            "  * VARIABLE BLOCKS: description -> type -> default -> validation -> sensitive",
            "  * AVOID IDENTITY CHURN: Prefer for_each with maps/keys over numeric count",
            "  * DESCRIPTIVE LABELS: Use descriptive resource names (e.g. web_server, hub_firewall) instead of generic 'main'",
            "  * ZERO SECRETS: Parameterize credentials with sensitive = true or use Managed Identities",
            "",
        ]

        found = set(schemas.keys())
        not_found = [rt for rt in requested_types if rt not in found]

        for resource_type in requested_types:
            schema = schemas.get(resource_type)
            lines.append(f"{'─' * 60}")
            lines.append(f"Resource: {resource_type}")

            if schema is None:
                lines.append("  ⚠ Schema not available — use with caution")
                # Add deprecation hint if applicable
                if resource_type in _DEPRECATION_HINTS:
                    lines.append(f"  ⛔ {_DEPRECATION_HINTS[resource_type]}")
                lines.append("")
                continue

            # Deprecation override from hints table
            dep = _DEPRECATION_HINTS.get(resource_type) or schema.get("deprecation_note")
            if dep:
                lines.append(f"  ⛔ DEPRECATED: {dep}")

            req = schema.get("required_args", [])
            opt = schema.get("optional_args", [])
            blk = schema.get("block_types", {})

            if req:
                lines.append(f"  Required args : {', '.join(req)}")
            if opt:
                # Show first 20 optional args to keep context size manageable
                shown = opt[:20]
                suffix = f" ... (+{len(opt) - 20} more)" if len(opt) > 20 else ""
                lines.append(f"  Optional args : {', '.join(shown)}{suffix}")
            if blk:
                for block_name, block_info in blk.items():
                    inner = ", ".join(block_info.get("attributes", [])[:8])
                    lines.append(f"  Block '{block_name}' ({block_info.get('nesting','single')}): {inner}")
            lines.append("")

        if not_found:
            lines.append(f"{'─' * 60}")
            lines.append(
                f"⚠ Schemas not found for: {', '.join(not_found)}"
            )
            lines.append(
                "  These resource types may not exist in the provider. Double-check spelling."
            )
            lines.append("")

        # Append CIS & Checkov security knowledge base snippets if available
        sec_context = ContextBuilder._security_rag.get_security_context(provider_type, requested_types)
        if sec_context:
            lines.append(sec_context)
            lines.append("")

        lines.append("=" * 70)
        lines.append("END OF REGISTRY CONTEXT")
        lines.append("=" * 70)
        return "\n".join(lines)

    _security_rag = SecurityRAGRetriever()

    def close(self) -> None:
        self._fetcher.close()
        self._store.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
