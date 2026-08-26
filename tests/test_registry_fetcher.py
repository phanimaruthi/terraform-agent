"""
tests/test_registry_fetcher.py — Unit tests for RegistryFetcher
"""

import unittest
from unittest.mock import MagicMock, patch

from utils.registry_fetcher import RegistryFetcher


MOCK_PROVIDER_VERSIONS = {
    "id": "hashicorp/azurerm",
    "versions": [
        {"version": "3.100.0", "protocols": ["6.0"], "platforms": []},
        {"version": "3.110.0", "protocols": ["6.0"], "platforms": []},
        {"version": "3.116.0", "protocols": ["6.0"], "platforms": []},
    ],
}

MOCK_MODULE_VERSIONS = {
    "modules": [
        {
            "versions": [
                {"version": "4.0.0"},
                {"version": "5.0.0"},
                {"version": "5.14.0"},
            ]
        }
    ]
}

MOCK_MODULE_DETAILS = {
    "id": "terraform-aws-modules/vpc/aws/5.14.0",
    "inputs": [{"name": "cidr", "required": True}],
    "outputs": [{"name": "vpc_id"}],
}


class TestRegistryFetcher(unittest.TestCase):

    def _make_fetcher(self):
        return RegistryFetcher()

    @patch("utils.registry_fetcher.requests.Session.get")
    def test_get_latest_provider_version(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: MOCK_PROVIDER_VERSIONS,
            raise_for_status=lambda: None,
        )
        fetcher = self._make_fetcher()
        version = fetcher.get_latest_provider_version("azurerm")
        self.assertEqual(version, "3.116.0")

    @patch("utils.registry_fetcher.requests.Session.get")
    def test_get_latest_provider_version_empty_raises(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"versions": []},
            raise_for_status=lambda: None,
        )
        fetcher = self._make_fetcher()
        with self.assertRaises(ValueError):
            fetcher.get_latest_provider_version("azurerm")

    @patch("utils.registry_fetcher.requests.Session.get")
    def test_get_module_versions(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: MOCK_MODULE_VERSIONS,
            raise_for_status=lambda: None,
        )
        fetcher = self._make_fetcher()
        versions = fetcher.get_module_versions("terraform-aws-modules", "vpc", "aws")
        self.assertIn("5.14.0", versions)
        self.assertEqual(versions[-1], "5.14.0")

    @patch("utils.registry_fetcher.requests.Session.get")
    def test_get_latest_module_version(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: MOCK_MODULE_VERSIONS,
            raise_for_status=lambda: None,
        )
        fetcher = self._make_fetcher()
        latest = fetcher.get_latest_module_version("terraform-aws-modules", "vpc", "aws")
        self.assertEqual(latest, "5.14.0")

    @patch("utils.registry_fetcher.requests.Session.get", side_effect=Exception("network error"))
    def test_network_error_raises_runtime_error(self, _mock):
        import requests
        fetcher = self._make_fetcher()
        fetcher._session.get = MagicMock(side_effect=Exception("conn refused"))
        with self.assertRaises(Exception):
            fetcher._get_json("https://registry.terraform.io/v1/providers/hashicorp/azurerm/versions")


if __name__ == "__main__":
    unittest.main()
