"""
utils/schema_extractor.py — Provider Schema Extraction via Terraform CLI
=========================================================================
Uses `terraform providers schema -json` (the canonical, officially supported
method) to extract the exact argument list for every resource in a provider.

Workflow:
  1. Write a minimal providers.tf to a temp workspace
  2. Run `terraform init` to download the provider binary
  3. Run `terraform providers schema -json` — parses the full schema JSON
  4. Extract required / optional args + nested block types per resource
  5. Store results in DocStore
"""

import json
import logging
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any

from config import settings
from utils.doc_store import DocStore

log = logging.getLogger(__name__)

# Terraform attribute type strings we flatten to human-readable labels
_SCALAR_TYPES = {"string", "number", "bool"}

# ─── Provider source mapping ────────────────────────────────────────────────
_PROVIDER_SOURCE: dict[str, str] = {
    "azurerm": "hashicorp/azurerm",
    "aws":     "hashicorp/aws",
    "google":  "hashicorp/google",
    "random":  "hashicorp/random",
    "null":    "hashicorp/null",
    "local":   "hashicorp/local",
    "tls":     "hashicorp/tls",
}


class SchemaExtractor:
    """
    Downloads a provider and extracts its resource schemas using
    `terraform providers schema -json`.
    """

    def __init__(self, doc_store: DocStore) -> None:
        self._store = doc_store

    # ─── Public API ──────────────────────────────────────────────────────────

    def extract_and_store(
        self,
        provider_type: str,
        provider_version: str,
        resource_types: list[str],
    ) -> int:
        """
        Downloads the provider (reuses persistent cache if available),
        runs `terraform providers schema -json`, then stores schemas for
        all resource_types found in the result.

        Returns the number of schemas successfully stored.
        """
        log.info(
            "SchemaExtractor: extracting schemas for provider '%s' v%s ...",
            provider_type,
            provider_version,
        )
        source = _PROVIDER_SOURCE.get(provider_type.lower(), f"hashicorp/{provider_type}")

        # Bug 4 fix: use a PERSISTENT directory so the provider binary
        # (~200 MB for azurerm) is reused across runs, not re-downloaded every time.
        provider_cache = Path(__file__).parent.parent / ".provider_cache" / provider_type
        provider_cache.mkdir(parents=True, exist_ok=True)

        self._write_providers_tf(provider_cache, source, provider_version)

        if not self._terraform_init(provider_cache):
            log.error("terraform init failed — cannot extract schemas for '%s'", provider_type)
            return 0

        raw_schema = self._terraform_schema(provider_cache)
        if raw_schema is None:
            log.error("terraform providers schema failed for '%s'", provider_type)
            return 0

        count = self._parse_and_store(
            raw_schema,
            provider=source,
            provider_version=provider_version,
            filter_types=set(resource_types),
        )
        log.info("SchemaExtractor: stored %d schemas for '%s'", count, provider_type)
        self._store.log_event(
            "schema_extract",
            f"provider={source} version={provider_version} count={count}",
        )
        return count

    # ─── Internal helpers ─────────────────────────────────────────────────────

    @staticmethod
    def _write_providers_tf(
        workspace: Path,
        source: str,
        version: str,
    ) -> None:
        """Writes a minimal providers.tf to trigger terraform init."""
        content = textwrap.dedent(f"""
            terraform {{
              required_providers {{
                {source.split("/")[-1]} = {{
                  source  = "{source}"
                  version = "~> {version}"
                }}
              }}
            }}
        """).strip()
        (workspace / "providers.tf").write_text(content, encoding="utf-8")
        log.debug("Wrote minimal providers.tf to %s", workspace)

    def _terraform_init(self, workspace: Path) -> bool:
        """Runs terraform init -backend=false in the temp workspace."""
        try:
            result = subprocess.run(
                [settings.TERRAFORM_BIN, "init", "-backend=false", "-no-color"],
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0:
                log.error("terraform init stderr:\n%s", result.stderr)
                return False
            return True
        except FileNotFoundError:
            log.error("'terraform' binary not found on PATH.")
            return False
        except subprocess.TimeoutExpired:
            log.error("terraform init timed out.")
            return False

    def _terraform_schema(self, workspace: Path) -> dict[str, Any] | None:
        """Runs `terraform providers schema -json` and returns parsed JSON."""
        try:
            result = subprocess.run(
                [settings.TERRAFORM_BIN, "providers", "schema", "-json"],
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode != 0:
                log.error("terraform providers schema stderr:\n%s", result.stderr)
                return None
            return json.loads(result.stdout)
        except (FileNotFoundError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            log.error("Schema extraction failed: %s", exc)
            return None

    def _parse_and_store(
        self,
        raw_schema: dict[str, Any],
        provider: str,
        provider_version: str,
        filter_types: set[str],
    ) -> int:
        """
        Parses the `terraform providers schema -json` output format and
        stores each resource schema in the DocStore.

        The schema JSON has this structure:
        {
          "provider_schemas": {
            "registry.terraform.io/hashicorp/azurerm": {
              "resource_schemas": {
                "azurerm_virtual_network": {
                  "block": {
                    "attributes": {
                      "name": {"type": "string", "required": true},
                      "location": {"type": "string", "required": true},
                      ...
                    },
                    "block_types": {
                      "subnet": {"nesting_mode": "list", "block": {...}}
                    }
                  }
                }
              }
            }
          }
        }
        """
        provider_schemas = raw_schema.get("provider_schemas", {})
        # Find the matching provider key (registry prefix varies)
        provider_key = next(
            (k for k in provider_schemas if provider in k),
            None,
        )
        if provider_key is None:
            log.warning("Provider '%s' not found in schema output. Keys: %s",
                        provider, list(provider_schemas.keys()))
            return 0

        resource_schemas = provider_schemas[provider_key].get("resource_schemas", {})
        count = 0

        for resource_type, schema_def in resource_schemas.items():
            # Only store types that the current diagram needs (or all if filter empty)
            if filter_types and resource_type not in filter_types:
                continue

            block = schema_def.get("block", {})
            attributes = block.get("attributes", {})
            block_types = block.get("block_types", {})

            required_args = []
            optional_args = []
            for attr_name, attr_meta in attributes.items():
                if attr_name in {"id"}:
                    continue  # skip computed-only
                if attr_meta.get("required"):
                    required_args.append(attr_name)
                else:
                    optional_args.append(attr_name)

            # Summarise nested block types (e.g. high_availability{}) including sub-blocks
            def _extract_block_info(b_meta: dict[str, Any]) -> dict[str, Any]:
                inner_block = b_meta.get("block", {})
                inner_attrs = list(inner_block.get("attributes", {}).keys())
                nested_blocks = {}
                for sub_name, sub_meta in inner_block.get("block_types", {}).items():
                    nested_blocks[sub_name] = {
                        "nesting": sub_meta.get("nesting_mode", "single"),
                        "attributes": list(sub_meta.get("block", {}).get("attributes", {}).keys()),
                    }
                res: dict[str, Any] = {
                    "nesting": b_meta.get("nesting_mode", "single"),
                    "attributes": inner_attrs,
                }
                if nested_blocks:
                    res["sub_blocks"] = nested_blocks
                return res

            block_summary: dict[str, Any] = {}
            for block_name, block_meta in block_types.items():
                block_summary[block_name] = _extract_block_info(block_meta)

            self._store.save_schema(
                resource_type=resource_type,
                provider=provider,
                provider_version=provider_version,
                required_args=sorted(required_args),
                optional_args=sorted(optional_args),
                block_types=block_summary,
            )
            count += 1

        return count
