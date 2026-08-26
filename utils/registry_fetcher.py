"""
utils/registry_fetcher.py — Terraform Registry API Client
==========================================================
Fetches the latest provider version from the official Terraform Registry
REST API (v1). Uses only the stable, documented endpoint:

  GET https://registry.terraform.io/v1/providers/{namespace}/{type}/versions

Also fetches curated community module metadata when available:
  GET https://registry.terraform.io/v1/modules/{namespace}/{name}/{provider}/versions

No undocumented or internal endpoints are used.
"""

import logging
from typing import Any

import requests

log = logging.getLogger(__name__)

_REGISTRY_BASE = "https://registry.terraform.io/v1"
_TIMEOUT = 15  # seconds
_USER_AGENT = "ai-terraform-agent/1.0 (+https://github.com/your-org/ai-terraform-agent)"

# ─── Provider → Registry namespace mapping ────────────────────────────────────
_PROVIDER_NAMESPACE: dict[str, str] = {
    "azurerm": "hashicorp",
    "aws":     "hashicorp",
    "google":  "hashicorp",
    "random":  "hashicorp",
    "null":    "hashicorp",
    "local":   "hashicorp",
    "tls":     "hashicorp",
    "time":    "hashicorp",
}


class RegistryFetcher:
    """Fetches provider and module metadata from registry.terraform.io."""

    def __init__(self, timeout: int = _TIMEOUT) -> None:
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        })
        self._timeout = timeout

    # ─── Public API ──────────────────────────────────────────────────────────

    @staticmethod
    def _parse_semver(version_str: str) -> list[int]:
        """Extracts integer parts of a semver string for numerical sorting."""
        import re
        return [int(x) for x in re.findall(r"\d+", version_str)]

    def get_latest_provider_version(self, provider_type: str) -> str:
        """
        Returns the latest stable version string for a provider.
        e.g. get_latest_provider_version("aws") → "5.89.0" or "6.60.0"
        """
        namespace = _PROVIDER_NAMESPACE.get(provider_type.lower(), "hashicorp")
        url = f"{_REGISTRY_BASE}/providers/{namespace}/{provider_type}/versions"

        log.info("Fetching latest version for provider '%s' from registry ...", provider_type)
        data = self._get_json(url)

        versions = data.get("versions", [])
        if not versions:
            raise ValueError(f"No versions found for provider '{provider_type}'")

        # Filter out pre-release/rc/beta tags and sort by true semver
        stable_versions = [
            v["version"] for v in versions
            if not v.get("beta", False) and "-" not in v["version"]
        ]
        if not stable_versions:
            stable_versions = [v["version"] for v in versions]

        latest = sorted(stable_versions, key=self._parse_semver)[-1]
        log.info("Latest '%s' provider version: %s", provider_type, latest)
        return latest

    def get_provider_info(self, provider_type: str) -> dict[str, Any]:
        """
        Returns full provider metadata dict from the registry.
        Includes: id, source, versions list.
        """
        namespace = _PROVIDER_NAMESPACE.get(provider_type.lower(), "hashicorp")
        url = f"{_REGISTRY_BASE}/providers/{namespace}/{provider_type}/versions"
        return self._get_json(url)

    def get_module_versions(
        self,
        namespace: str,
        name: str,
        provider: str,
    ) -> list[str]:
        """
        Returns all available versions for a Terraform module.
        e.g. get_module_versions("terraform-aws-modules", "vpc", "aws")

        Uses: GET /v1/modules/{namespace}/{name}/{provider}/versions
        """
        url = f"{_REGISTRY_BASE}/modules/{namespace}/{name}/{provider}/versions"
        log.info("Fetching module versions: %s/%s/%s", namespace, name, provider)
        try:
            data = self._get_json(url)
        except requests.HTTPError as exc:
            log.warning("Module not found in registry: %s", exc)
            return []

        modules = data.get("modules", [])
        if not modules:
            return []
        return [v["version"] for v in modules[0].get("versions", [])]

    def get_latest_module_version(
        self,
        namespace: str,
        name: str,
        provider: str,
    ) -> str | None:
        """Returns just the latest version string for a module, or None."""
        versions = self.get_module_versions(namespace, name, provider)
        if not versions:
            return None
        return sorted(versions, key=self._parse_semver)[-1]

    def get_module_details(
        self,
        namespace: str,
        name: str,
        provider: str,
        version: str,
    ) -> dict[str, Any]:
        """
        Returns full module metadata for a specific version, including:
        inputs, outputs, dependencies, resources created.

        Uses: GET /v1/modules/{namespace}/{name}/{provider}/{version}
        """
        url = f"{_REGISTRY_BASE}/modules/{namespace}/{name}/{provider}/{version}"
        log.info("Fetching module details: %s/%s/%s@%s", namespace, name, provider, version)
        return self._get_json(url)

    # ─── Internal helpers ────────────────────────────────────────────────────

    def _get_json(self, url: str) -> dict[str, Any]:
        try:
            resp = self._session.get(url, timeout=self._timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.ConnectionError as exc:
            raise RuntimeError(
                f"Cannot reach registry.terraform.io — check network: {exc}"
            ) from exc
        except requests.Timeout:
            raise RuntimeError(
                f"registry.terraform.io timed out after {self._timeout}s"
            )
        except requests.HTTPError as exc:
            raise requests.HTTPError(
                f"Registry API returned {exc.response.status_code} for {url}"
            ) from exc

    def close(self) -> None:
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
