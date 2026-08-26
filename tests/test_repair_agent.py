"""
tests/test_repair_agent.py — Unit tests for RepairAgent
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.repair_agent import RepairAgent
from utils.runner import TerraformRunner


class TestRepairAgent(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.output_dir = Path(self.tmpdir)
        (self.output_dir / "main.tf").write_text('resource "azurerm_resource_group" "rg" {}', encoding="utf-8")
        (self.output_dir / "providers.tf").write_text('provider "azurerm" {}', encoding="utf-8")
        (self.output_dir / "variables.tf").write_text('variable "location" {}', encoding="utf-8")
        (self.output_dir / "outputs.tf").write_text('output "rg_id" {}', encoding="utf-8")

        self.mock_runner = MagicMock(spec=TerraformRunner)

    def test_init_raises_without_api_key(self):
        with self.assertRaises(ValueError):
            RepairAgent(api_key="", runner=self.mock_runner, output_dir=self.output_dir)

    def test_collect_errors_returns_early_on_init_fail(self):
        self.mock_runner.init.return_value = (False, "Init error")
        agent = RepairAgent(api_key="fake-key", runner=self.mock_runner, output_dir=self.output_dir)
        errors = agent._collect_errors()
        self.assertIn("[terraform init]", errors)
        self.mock_runner.validate.assert_not_called()

    def test_collect_errors_returns_early_on_validate_fail(self):
        self.mock_runner.init.return_value = (True, "Init ok")
        self.mock_runner.validate.return_value = (False, "Syntax error at line 5")
        agent = RepairAgent(api_key="fake-key", runner=self.mock_runner, output_dir=self.output_dir)
        errors = agent._collect_errors()
        self.assertIn("[terraform validate]", errors)
        # Security scans should NOT be run on invalid syntax
        self.mock_runner.checkov.assert_not_called()
        self.mock_runner.tfsec.assert_not_called()

    def test_collect_errors_passes_when_all_ok(self):
        self.mock_runner.init.return_value = (True, "Init ok")
        self.mock_runner.validate.return_value = (True, "Valid")
        self.mock_runner.tflint.return_value = (True, "Lint ok")
        self.mock_runner.checkov.return_value = (True, "Checkov ok")
        self.mock_runner.tfsec.return_value = (True, "Tfsec ok")
        agent = RepairAgent(api_key="fake-key", runner=self.mock_runner, output_dir=self.output_dir)
        errors = agent._collect_errors()
        self.assertEqual(errors, "")

    @patch("agents.repair_agent.UnifiedLLMClient")
    def test_apply_patch_writes_only_changed_files(self, mock_llm_cls):
        mock_llm = MagicMock()
        mock_llm_cls.return_value = mock_llm
        mock_llm.generate_json.return_value = {
            "main_tf": 'resource "azurerm_resource_group" "rg" { name = "fixed" }'
        }

        agent = RepairAgent(api_key="fake-key", runner=self.mock_runner, output_dir=self.output_dir)
        agent._apply_patch("Syntax error")

        # main.tf should be updated
        self.assertIn('name = "fixed"', (self.output_dir / "main.tf").read_text())
        # providers.tf should be untouched
        self.assertEqual((self.output_dir / "providers.tf").read_text(), 'provider "azurerm" {}')


if __name__ == "__main__":
    unittest.main()
