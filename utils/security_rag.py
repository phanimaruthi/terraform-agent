"""
utils/security_rag.py — Curated CIS & Checkov Security Knowledge Base RAG Retriever
===================================================================================
Provides semantic retrieval across the curated multi-cloud security database
(AWS, Azure, GCP CIS Benchmarks and Checkov rules) as a robust local backup
and enrichment layer for Terraform code generation.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class SecurityRAGRetriever:
    """Retrieves CIS benchmark snippets, remediation examples, and anti-patterns."""

    def __init__(self, kb_dir: Path | str = "knowledge_base/security"):
        self.kb_dir = Path(kb_dir)
        self._cache: dict[str, list[dict[str, Any]]] = {}

    def get_security_context(
        self,
        cloud_provider: str,
        resource_types: list[str],
        limit_per_type: int = 2,
    ) -> str:
        """
        Retrieves matching security practice rules and remediation HCL snippets
        for the given resource types.
        """
        provider = cloud_provider.lower()
        practices = self._load_practices(provider)
        if not practices:
            return ""

        matched_snippets: list[str] = []
        seen_ids: set[str] = set()

        for rt in resource_types:
            count = 0
            for p in practices:
                pid = p.get("id", "")
                if pid in seen_ids:
                    continue

                rtypes = p.get("resource_types", [])
                if any(rt in t for t in rtypes) or any(t in rt for t in rtypes):
                    title = p.get("title", "Security Standard")
                    severity = p.get("severity", "medium").upper()
                    content = p.get("content", "").strip()

                    if content:
                        seen_ids.add(pid)
                        matched_snippets.append(
                            f"[{severity}] {title} (Target: {rt}):\n{content[:650]}"
                        )
                        count += 1
                        if count >= limit_per_type:
                            break

        if not matched_snippets:
            return ""

        header = [
            "=" * 70,
            f"SECURITY KNOWLEDGE BASE & CIS COMPLIANCE RULES ({provider.upper()})",
            "Source: CIS Benchmarks & Checkov Remediation Standards",
            "=" * 70,
        ]
        return "\n".join(header + matched_snippets[:8] + ["=" * 70])

    def _load_practices(self, provider: str) -> list[dict[str, Any]]:
        if provider in self._cache:
            return self._cache[provider]

        kb_file = self.kb_dir / f"{provider}_security_practices.yaml"
        if not kb_file.exists():
            return []

        try:
            import yaml
            data = yaml.safe_load(kb_file.read_text(encoding="utf-8")) or {}
            practices = data.get("practices", [])
            self._cache[provider] = practices
            log.info("SecurityRAG: loaded %d curated practices for %s", len(practices), provider)
            return practices
        except Exception as exc:
            log.warning("SecurityRAG: failed to parse %s (%s)", kb_file, exc)
            return []
