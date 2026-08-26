"""
tests/test_doc_store.py — Unit tests for DocStore SQLite cache
"""

import tempfile
import unittest
from pathlib import Path

from utils.doc_store import DocStore


class TestDocStore(unittest.TestCase):

    def _make_store(self):
        tmpdir = tempfile.mkdtemp()
        return DocStore(db_path=Path(tmpdir) / "test.db", cache_ttl_days=7)

    def test_save_and_get_provider_version(self):
        store = self._make_store()
        store.save_provider_version("hashicorp/azurerm", "3.116.0")
        result = store.get_provider_version("hashicorp/azurerm")
        self.assertEqual(result, "3.116.0")

    def test_get_provider_version_missing_returns_none(self):
        store = self._make_store()
        self.assertIsNone(store.get_provider_version("hashicorp/nonexistent"))

    def test_save_and_get_schema_full_roundtrip(self):
        store = self._make_store()
        store.save_schema(
            resource_type="azurerm_virtual_network",
            provider="hashicorp/azurerm",
            provider_version="3.116.0",
            required_args=["name", "location", "resource_group_name", "address_space"],
            optional_args=["dns_servers", "tags"],
            block_types={"subnet": {"nesting": "list", "attributes": ["name", "address_prefix"]}},
        )
        schema = store.get_schema("azurerm_virtual_network")
        self.assertIsNotNone(schema)
        self.assertEqual(schema["provider_version"], "3.116.0")
        self.assertIn("name", schema["required_args"])
        self.assertIn("dns_servers", schema["optional_args"])
        self.assertIn("subnet", schema["block_types"])

    def test_get_schema_missing_returns_none(self):
        store = self._make_store()
        self.assertIsNone(store.get_schema("azurerm_nonexistent_resource"))

    def test_upsert_overwrites_existing_schema(self):
        store = self._make_store()
        store.save_schema("azurerm_vnet", "hashicorp/azurerm", "3.0.0", ["name"], [], {})
        store.save_schema("azurerm_vnet", "hashicorp/azurerm", "3.116.0", ["name", "location"], [], {})
        schema = store.get_schema("azurerm_vnet")
        self.assertEqual(schema["provider_version"], "3.116.0")
        self.assertIn("location", schema["required_args"])

    def test_get_missing_types_returns_uncached(self):
        store = self._make_store()
        store.save_schema("azurerm_vnet", "hashicorp/azurerm", "3.116.0", [], [], {})
        missing = store.get_missing_types(["azurerm_vnet", "azurerm_subnet", "azurerm_rg"])
        self.assertNotIn("azurerm_vnet", missing)
        self.assertIn("azurerm_subnet", missing)
        self.assertIn("azurerm_rg", missing)

    def test_bulk_get_schemas_returns_only_cached(self):
        store = self._make_store()
        store.save_schema("azurerm_vnet", "hashicorp/azurerm", "3.116.0", [], [], {})
        result = store.bulk_get_schemas(["azurerm_vnet", "azurerm_subnet"])
        self.assertIn("azurerm_vnet", result)
        self.assertNotIn("azurerm_subnet", result)

    def test_log_event_does_not_raise(self):
        store = self._make_store()
        store.log_event("test_event", "detail text")  # should not raise

    def test_context_manager_closes_cleanly(self):
        tmpdir = tempfile.mkdtemp()
        with DocStore(db_path=Path(tmpdir) / "ctx.db") as store:
            store.save_provider_version("hashicorp/aws", "5.62.0")


if __name__ == "__main__":
    unittest.main()
