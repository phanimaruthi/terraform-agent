"""
tests/test_context_builder.py — Unit tests for ContextBuilder
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from utils.doc_store import DocStore
from utils.context_builder import ContextBuilder


SAMPLE_ARCH = {
    "cloud_provider": "azure",
    "topology_type": "three_tier",
    "resources": [
        {"id": "vnet_main", "type": "azurerm_virtual_network", "name": "prod-vnet"},
        {"id": "pg",        "type": "azurerm_postgresql_flexible_server", "name": "prod-pg"},
    ],
}

SAMPLE_SCHEMA = {
    "resource_type":    "azurerm_virtual_network",
    "provider":         "hashicorp/azurerm",
    "provider_version": "3.116.0",
    "required_args":    ["address_space", "location", "name", "resource_group_name"],
    "optional_args":    ["dns_servers", "tags"],
    "block_types":      {"subnet": {"nesting": "list", "attributes": ["name", "address_prefix"]}},
    "deprecation_note": None,
}


class TestContextBuilder(unittest.TestCase):

    def _make_store_with_data(self):
        tmpdir = tempfile.mkdtemp()
        store = DocStore(db_path=Path(tmpdir) / "test.db")
        store.save_provider_version("hashicorp/azurerm", "3.116.0")
        store.save_schema(
            resource_type="azurerm_virtual_network",
            provider="hashicorp/azurerm",
            provider_version="3.116.0",
            required_args=["address_space", "location", "name", "resource_group_name"],
            optional_args=["dns_servers", "tags"],
            block_types={"subnet": {"nesting": "list", "attributes": ["name", "address_prefix"]}},
        )
        return store

    def test_extract_resource_types(self):
        types = ContextBuilder._extract_resource_types(SAMPLE_ARCH)
        self.assertIn("azurerm_virtual_network", types)
        self.assertIn("azurerm_postgresql_flexible_server", types)
        self.assertEqual(len(types), 2)

    def test_extract_resource_types_deduplication(self):
        arch = {
            "resources": [
                {"type": "azurerm_virtual_network", "id": "a"},
                {"type": "azurerm_virtual_network", "id": "b"},  # duplicate
            ]
        }
        types = ContextBuilder._extract_resource_types(arch)
        self.assertEqual(types.count("azurerm_virtual_network"), 1)

    def test_format_context_includes_resource_name(self):
        schemas = {"azurerm_virtual_network": SAMPLE_SCHEMA}
        context = ContextBuilder._format_context(
            schemas=schemas,
            provider_type="azurerm",
            provider_version="3.116.0",
            requested_types=["azurerm_virtual_network"],
        )
        self.assertIn("azurerm_virtual_network", context)
        self.assertIn("address_space", context)
        self.assertIn("3.116.0", context)
        self.assertIn("REGISTRY CONTEXT", context)

    def test_format_context_marks_missing_types(self):
        context = ContextBuilder._format_context(
            schemas={},
            provider_type="azurerm",
            provider_version="3.116.0",
            requested_types=["azurerm_nonexistent_resource"],
        )
        self.assertIn("not found", context)

    def test_format_context_includes_deprecation_warning(self):
        from utils.context_builder import _DEPRECATION_HINTS
        deprecated_type = "azurerm_postgresql_server"
        schemas = {
            deprecated_type: {
                **SAMPLE_SCHEMA,
                "resource_type": deprecated_type,
                "deprecation_note": None,
            }
        }
        context = ContextBuilder._format_context(
            schemas=schemas,
            provider_type="azurerm",
            provider_version="3.116.0",
            requested_types=[deprecated_type],
        )
        self.assertIn("DEPRECATED", context)

    def test_build_uses_cached_schemas(self):
        store = self._make_store_with_data()
        mock_fetcher = MagicMock()
        mock_extractor_cls = MagicMock()

        builder = ContextBuilder(doc_store=store, fetcher=mock_fetcher)

        # Only azurerm_virtual_network is cached — pg_server is missing
        with patch("utils.context_builder.SchemaExtractor") as mock_schema_cls:
            mock_schema_cls.return_value.extract_and_store.return_value = 1
            context = builder.build(SAMPLE_ARCH, cloud_provider="azure")

        self.assertIn("REGISTRY CONTEXT", context)
        self.assertIn("azurerm_virtual_network", context)
        # SchemaExtractor should have been called for the missing pg type
        mock_schema_cls.return_value.extract_and_store.assert_called_once()


if __name__ == "__main__":
    unittest.main()
