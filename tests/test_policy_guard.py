"""
tests/test_policy_guard.py — Unit tests for PolicyGuard static risk engine
"""

import tempfile
import unittest
from pathlib import Path

from utils.policy_guard import PolicyGuard


class TestPolicyGuard(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.workspace = Path(self.tmpdir)

    def test_clean_files_pass_evaluation(self):
        main_tf = """
        resource "aws_security_group" "clean_sg" {
          name   = "clean-sg"
          vpc_id = "vpc-12345"
          ingress {
            from_port   = 443
            to_port     = 443
            protocol    = "tcp"
            cidr_blocks = ["10.0.0.0/16"]
          }
        }
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        guard = PolicyGuard(max_allowed_risk=0)
        result = guard.evaluate(self.workspace)
        self.assertTrue(result.passed)
        self.assertEqual(result.risk_score, 0)
        self.assertEqual(len(result.violations), 0)

    def test_open_ssh_port_triggers_critical_violation(self):
        main_tf = """
        resource "aws_security_group" "dangerous_sg" {
          name = "bad-sg"
          ingress {
            from_port   = 22
            to_port     = 22
            protocol    = "tcp"
            cidr_blocks = ["0.0.0.0/0"]
          }
        }
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        guard = PolicyGuard(max_allowed_risk=0)
        result = guard.evaluate(self.workspace)
        self.assertFalse(result.passed)
        self.assertGreater(result.risk_score, 0)
        self.assertTrue(any(v.rule_id in {"POL-001", "UCM.NET.NO_OPEN_INGRESS"} for v in result.violations))

    def test_wildcard_iam_triggers_critical_violation(self):
        main_tf = """
        resource "aws_iam_policy" "wildcard_policy" {
          name   = "admin-policy"
          policy = jsonencode({
            Statement = [{
              Effect   = "Allow"
              Action   = "*"
              Resource = "*"
            }]
          })
        }
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        guard = PolicyGuard(max_allowed_risk=0)
        result = guard.evaluate(self.workspace)
        self.assertFalse(result.passed)
        self.assertTrue(any(v.rule_id in {"POL-002", "UCM.IAM.NO_WILDCARD"} for v in result.violations))

    def test_public_database_triggers_violation(self):
        main_tf = """
        resource "aws_db_instance" "exposed_db" {
          allocated_storage   = 20
          engine              = "postgres"
          instance_class      = "db.t3.micro"
          publicly_accessible = true
        }
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        guard = PolicyGuard(max_allowed_risk=0)
        result = guard.evaluate(self.workspace)
        self.assertFalse(result.passed)
        self.assertTrue(any(v.rule_id in {"POL-003", "UCM.STORAGE.NO_PUBLIC_READ"} for v in result.violations))

    def test_hardcoded_secret_triggers_violation(self):
        main_tf = """
        resource "aws_db_instance" "hardcoded_pw_db" {
          engine   = "postgres"
          password = "SuperSecretPassword1234!"
        }
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        guard = PolicyGuard(max_allowed_risk=0)
        result = guard.evaluate(self.workspace)
        self.assertFalse(result.passed)
        self.assertTrue(any(v.rule_id in {"POL-005", "UCM.SECRETS.NO_LITERAL_PLAINTEXT"} for v in result.violations))


if __name__ == "__main__":
    unittest.main()
