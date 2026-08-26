"""
tests/test_runner.py — Unit tests for hardened TerraformRunner
"""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from utils.runner import TerraformRunner, redact_secrets, HardenedBinaryError


class TestTerraformRunnerHardening(unittest.TestCase):
    def setUp(self):
        self.runner = TerraformRunner(
            working_dir=Path("terraform_workspace"),
            require_absolute_paths=False,
            strict_security=False,
        )

    def test_secret_redaction(self):
        raw = 'Error: AWS_SECRET_ACCESS_KEY="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY" failed'
        sanitized = redact_secrets(raw)
        self.assertNotIn("wJalrXUtnFEMI", sanitized)
        self.assertIn("[REDACTED]", sanitized)

    def test_unauthorized_binary_blocked(self):
        with self.assertRaises(HardenedBinaryError):
            self.runner._resolve_secure_binary("malicious_script.sh")

    @patch("utils.runner.shutil.which", return_value=None)
    def test_strict_security_fails_on_missing_linter(self, _mock_which):
        strict_runner = TerraformRunner(
            working_dir=Path("terraform_workspace"),
            strict_security=True,
        )
        ok, out = strict_runner.tflint()
        self.assertFalse(ok)
        self.assertIn("mandatory", out)


class TestTerraformRunnerInit(unittest.TestCase):
    def setUp(self):
        self.runner = TerraformRunner(
            working_dir=Path("terraform_workspace"),
            require_absolute_paths=False,
            strict_security=False,
        )

    @patch("utils.runner.shutil.which", return_value="terraform")
    @patch("utils.runner.subprocess.run")
    def test_init_success(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(returncode=0, stdout="Initialized!", stderr="")
        ok, out = self.runner.init()
        self.assertTrue(ok)
        self.assertIn("Initialized!", out)

    @patch("utils.runner.shutil.which", return_value="terraform")
    @patch("utils.runner.subprocess.run")
    def test_validate_failure(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Error: Missing required argument"
        )
        ok, out = self.runner.validate()
        self.assertFalse(ok)
        self.assertIn("Missing required argument", out)

    @patch("utils.runner.shutil.which", return_value=None)
    def test_missing_binary_returns_false(self, _mock_which):
        ok, out = self.runner.init()
        self.assertFalse(ok)
        self.assertIn("not be located", out)

    @patch("utils.runner.shutil.which", return_value="terraform")
    @patch("utils.runner.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="terraform", timeout=300))
    def test_timeout_returns_false(self, _mock_run, _mock_which):
        ok, out = self.runner.init()
        self.assertFalse(ok)
        self.assertIn("timed out", out)

    @patch("utils.runner.shutil.which", return_value=None)
    def test_tflint_skipped_when_lenient_security(self, _mock_which):
        ok, out = self.runner.tflint()
        self.assertTrue(ok)
        self.assertIn("skipped", out)


class TestTerraformRunnerCommands(unittest.TestCase):
    def setUp(self):
        self.runner = TerraformRunner(
            working_dir=Path("terraform_workspace"),
            require_absolute_paths=False,
            strict_security=False,
        )

    @patch("utils.runner.shutil.which", return_value="terraform")
    @patch("utils.runner.subprocess.run")
    def test_plan_with_var_file(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(returncode=0, stdout="Plan generated", stderr="")
        ok, out = self.runner.plan(plan_file="tfplan", var_file="prod.tfvars")
        self.assertTrue(ok)
        args, _ = mock_run.call_args
        cmd = args[0]
        self.assertIn("-var-file=prod.tfvars", cmd)

    @patch("utils.runner.shutil.which", return_value="terraform")
    @patch("utils.runner.subprocess.run")
    def test_apply_command(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(returncode=0, stdout="Apply complete", stderr="")
        ok, out = self.runner.apply(plan_file="tfplan")
        self.assertTrue(ok)
        args, _ = mock_run.call_args
        cmd = args[0]
        self.assertIn("tfplan", cmd)
        self.assertIn("-auto-approve", cmd)

    @patch("utils.runner.shutil.which", return_value="checkov")
    @patch("utils.runner.subprocess.run")
    def test_checkov_directory_scan(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(returncode=0, stdout="Scan passed", stderr="")
        ok, out = self.runner.checkov()
        self.assertTrue(ok)
        args, _ = mock_run.call_args
        cmd = args[0]
        self.assertIn("-d", cmd)
        self.assertIn("--framework", cmd)


if __name__ == "__main__":
    unittest.main()
