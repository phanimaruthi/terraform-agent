"""
tests/test_iac_agent.py — Unit tests for IaCAgent
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.iac_agent import IaCAgent

SAMPLE_ARCH = {
    "cloud_provider": "azure",
    "description": "Simple web app.",
    "resources": [
        {
            "id": "rg_main",
            "type": "azurerm_resource_group",
            "name": "main-rg",
            "region": "eastus",
            "properties": {},
            "depends_on": [],
            "tags": {},
        }
    ],
}

SAMPLE_TF_RESPONSE = {
    "providers_tf": 'terraform { required_providers { azurerm = { source = "hashicorp/azurerm" version = "~> 3.0" } } }',
    "variables_tf": 'variable "location" { default = "eastus" }',
    "main_tf": 'resource "azurerm_resource_group" "main_rg" { name = "main-rg" location = var.location }',
    "outputs_tf": 'output "rg_name" { value = azurerm_resource_group.main_rg.name }',
}


class TestIaCAgent(unittest.TestCase):
    def _make_agent(self, tmpdir: Path):
        with patch("utils.llm_client.UnifiedLLMClient"):
            return IaCAgent(api_key="fake-key", output_dir=tmpdir)

    def test_parse_files_valid(self):
        raw = json.dumps(SAMPLE_TF_RESPONSE)
        result = IaCAgent._parse_files(raw)
        self.assertIn("main_tf", result)

    def test_parse_files_missing_key_raises(self):
        incomplete = {"providers_tf": "", "variables_tf": "", "main_tf": ""}
        with self.assertRaises(ValueError):
            IaCAgent._parse_files(json.dumps(incomplete))

    def test_parse_files_invalid_json_raises(self):
        with self.assertRaises(ValueError):
            IaCAgent._parse_files("garbage")

    def test_write_files_creates_all_four(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = self._make_agent(Path(tmpdir))
            written = agent._write_files(SAMPLE_TF_RESPONSE)
            names = {p.name for p in written}
            self.assertTrue({"providers.tf", "variables.tf", "main.tf", "outputs.tf"}.issubset(names))

    def test_write_files_content_correct(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = self._make_agent(Path(tmpdir))
            agent._write_files(SAMPLE_TF_RESPONSE)
            main_tf = Path(tmpdir) / "main.tf"
            self.assertIn("azurerm_resource_group", main_tf.read_text())


if __name__ == "__main__":
    unittest.main()
