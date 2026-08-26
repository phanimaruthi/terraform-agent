"""
tests/test_input_loader.py — Unit tests for UniversalInputLoader.
"""

import tempfile
import unittest
from pathlib import Path

from utils.input_loader import UniversalInputLoader, PRODUCTION_DEFAULTS


class TestUniversalInputLoader(unittest.TestCase):
    def test_load_text_spec(self):
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
            f.write("Architecture: Deploy 2 Azure VMs with an Application Gateway")
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="azure")
            self.assertEqual(loaded.primary_file_type, "text")
            self.assertIn("Azure VMs", loaded.extracted_text)
            self.assertEqual(loaded.injected_defaults["location"], "eastus")
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_yaml_spec(self):
        with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", delete=False) as f:
            f.write("project: cloud-infra\nnetworks:\n  - name: hub-vpc\n    cidr: 10.0.0.0/16\n")
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="aws")
            self.assertEqual(loaded.primary_file_type, "text")
            self.assertEqual(loaded.mime_type, "text/yaml")
            self.assertIn("hub-vpc", loaded.extracted_text)
            self.assertIn("10.0.0.0/16", loaded.extracted_text)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_hcl_spec(self):
        with tempfile.NamedTemporaryFile(suffix=".tf", mode="w", delete=False) as f:
            f.write('resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }\n')
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="aws")
            self.assertEqual(loaded.primary_file_type, "text")
            self.assertIn("aws_vpc", loaded.extracted_text)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_image_confidence_warning(self):
        with tempfile.NamedTemporaryFile(suffix=".png", mode="wb", delete=False) as f:
            f.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4")
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="azure")
            self.assertEqual(loaded.primary_file_type, "image")
            self.assertEqual(loaded.mime_type, "image/png")
            self.assertTrue(len(loaded.confidence_warning) > 0)
            self.assertIn("MUST be verified by a human", loaded.confidence_warning)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_gif_image(self):
        with tempfile.NamedTemporaryFile(suffix=".gif", mode="wb", delete=False) as f:
            f.write(b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="aws")
            self.assertEqual(loaded.primary_file_type, "image")
            self.assertEqual(loaded.mime_type, "image/gif")
            self.assertTrue(len(loaded.confidence_warning) > 0)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_csv_spreadsheet(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", mode="w", delete=False) as f:
            f.write("ResourceName,ResourceType,CIDR\nAppVPC,aws_vpc,10.0.0.0/16\nAppSubnet,aws_subnet,10.0.1.0/24\n")
            temp_path = f.name

        try:
            loaded = UniversalInputLoader.load(temp_path, cloud_provider="aws")
            self.assertEqual(loaded.primary_file_type, "spreadsheet")
            self.assertEqual(len(loaded.table_data), 2)
            self.assertIn("10.0.0.0/16", loaded.extracted_text)
            self.assertEqual(loaded.injected_defaults["region"], "us-east-1")
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_load_custom_prompt_only(self):
        loaded = UniversalInputLoader.load(
            input_path=None,
            cloud_provider="aws",
            custom_prompt="Create a serverless Lambda with API Gateway and DynamoDB",
        )
        self.assertEqual(loaded.custom_prompt, "Create a serverless Lambda with API Gateway and DynamoDB")
        self.assertEqual(loaded.cloud_provider, "aws")
        self.assertIn("region", loaded.injected_defaults)

    def test_defaults_fallback(self):
        aws_defs = PRODUCTION_DEFAULTS["aws"]
        azure_defs = PRODUCTION_DEFAULTS["azure"]
        self.assertEqual(aws_defs["region"], "us-east-1")
        self.assertEqual(azure_defs["location"], "eastus")
        self.assertTrue(aws_defs["multi_az"])
