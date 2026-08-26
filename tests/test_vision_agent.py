"""
tests/test_vision_agent.py — Unit tests for VisionAgent
"""

import base64
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, mock_open

from agents.vision_agent import VisionAgent


SAMPLE_PAYLOAD = {
    "cloud_provider": "azure",
    "description": "Three-tier web application on Azure.",
    "resources": [
        {
            "id": "vnet_main",
            "type": "azurerm_virtual_network",
            "name": "main-vnet",
            "region": "eastus",
            "properties": {"address_space": ["10.0.0.0/16"]},
            "depends_on": [],
            "tags": {"environment": "production"},
        }
    ],
}


class TestVisionAgent(unittest.TestCase):
    def _make_agent(self):
        with patch("google.generativeai.configure"), \
             patch("google.generativeai.GenerativeModel"):
            return VisionAgent(api_key="fake-key")

    def test_init_raises_without_api_key(self):
        with self.assertRaises(ValueError):
            VisionAgent(api_key="")

    def test_infer_mime_png(self):
        assert VisionAgent._infer_mime(Path("diagram.png")) == "image/png"

    def test_infer_mime_jpg(self):
        assert VisionAgent._infer_mime(Path("diagram.jpg")) == "image/jpeg"

    def test_infer_mime_unknown_defaults_to_png(self):
        assert VisionAgent._infer_mime(Path("diagram.bmp")) == "image/png"

    def test_parse_json_valid(self):
        raw = json.dumps(SAMPLE_PAYLOAD)
        result = VisionAgent._parse_json(raw)
        self.assertEqual(result["cloud_provider"], "azure")

    def test_parse_json_invalid_raises(self):
        with self.assertRaises(ValueError):
            VisionAgent._parse_json("not-json")

    def test_validate_payload_empty_resources_raises(self):
        with self.assertRaises(ValueError):
            VisionAgent._validate_payload({"resources": []})

    def test_validate_payload_missing_resources_raises(self):
        with self.assertRaises(ValueError):
            VisionAgent._validate_payload({})

    def test_load_image_returns_bytes(self):
        path = Path("diagram.png")
        with patch("builtins.open", mock_open(read_data=b"fake-image-bytes")):
            result = VisionAgent._load_image(path)
        self.assertEqual(result, b"fake-image-bytes")


if __name__ == "__main__":
    unittest.main()
