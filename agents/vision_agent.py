"""
agents/vision_agent.py — Phase 1: Multimodal Architecture Extraction
======================================================================
Uses Gemini 1.5 Pro's vision capability to convert a cloud architecture
diagram into a validated, structured JSON payload.
"""

import base64
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from config import settings

log = logging.getLogger(__name__)

# ─── Structured-output schema ────────────────────────────────────────────────
_RESOURCE_SCHEMA = {
    "type": "object",
    "properties": {
        "resources": {
            "type": "array",
            "description": "List of cloud resources detected in the diagram.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {
                        "type": "string",
                        "description": "Unique logical identifier for this resource (snake_case).",
                    },
                    "type": {
                        "type": "string",
                        "description": (
                            "Terraform resource type, e.g. azurerm_virtual_network, "
                            "aws_vpc, aws_lb, aws_wafv2_web_acl, aws_networkfirewall_firewall."
                        ),
                    },
                    "name": {
                        "type": "string",
                        "description": "Human-readable display name from the diagram.",
                    },
                    "tier": {
                        "type": "string",
                        "description": "Tier: public_ingress | firewall | app_private | db_private | shared_services | hub_transit.",
                    },
                    "properties": {
                        "type": "object",
                        "description": "Resource-specific key/value configuration pairs (CIDR, engine, ports).",
                    },
                    "depends_on": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of resource IDs this resource depends on.",
                    },
                },
                "required": ["id", "type", "name"],
            },
        },
        "traffic_flows": {
            "type": "array",
            "description": "Traffic flow paths shown in the diagram legend or arrows.",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "target": {"type": "string"},
                    "via": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["source", "target", "description"],
            },
        },
        "cloud_provider": {
            "type": "string",
            "description": "Detected cloud provider: azure | aws | gcp.",
        },
        "topology_type": {
            "type": "string",
            "description": "Topology: hub_and_spoke | 3_tier | event_driven | microservices | generic.",
        },
        "description": {
            "type": "string",
            "description": "Detailed natural-language summary of the architecture and traffic flow.",
        },
    },
    "required": ["resources", "cloud_provider"],
}

_SYSTEM_PROMPT = """
You are a Principal Cloud Infrastructure Architect and Terraform Specialist.
Analyse the provided architecture diagram image or text description and extract the complete, accurate cloud infrastructure specification.

UNIVERSAL EXTRACTION INSTRUCTIONS (ANY ARCHITECTURE / ANY CLOUD PROVIDER):
1. Detect Cloud Provider:
   - Identify whether the architecture is `aws`, `azure`, `gcp`, or `hybrid` based on icons, branding, service names, and annotations.

2. Extract EVERY Visual Component into Typed Resources:
   Categorize each component into its appropriate infrastructure tier:
   - `networking`: VPCs, VNets, Subnets (Public, Private, Management, Inspection, DB), Route Tables, Transit Gateways, vWAN Hubs, VNet Peerings, DNS/Resolvers.
   - `compute`: Virtual Machines, EC2 Instances, VM Scale Sets, Container Apps, ECS/EKS Clusters, Lambda / Azure Functions / Cloud Run, Jump Hosts.
   - `database`: Relational DBs (RDS, Azure SQL, Cloud SQL), NoSQL (Cosmos DB, DynamoDB), Caches (Redis, ElastiCache, MemoryStore).
   - `storage`: S3 Buckets, Azure Storage Accounts / Blob Containers, Google Cloud Storage, File Shares, EBS/Managed Disks.
   - `security`: Network Firewalls, Web ACLs (WAF), Security Groups, Network Security Groups (NSGs), Key Vaults / KMS, DDoS Protection Plans, IAM Profiles / Roles.
   - `ingress_egress`: Application Load Balancers, Network Load Balancers, Azure Front Door / Traffic Manager, Cloud CDN, NAT Gateways, Internet Gateways, Site-to-Site VPNs, Point-to-Site VPNs, ExpressRoute / Direct Connect circuits.
   - `observability`: CloudWatch, Log Analytics Workspaces, Application Insights, Monitoring Dashboards, Event Hubs / EventBridge, Metrics & Alerts, Autoscale Settings.

3. Architecture Topology & Archetype Discrimination:
   - Azure Virtual WAN (vWAN) Multi-Hub:
     * When Virtual WAN orchestrator, Virtual Hubs (`vhubvnet...`), Hub-to-Hub mesh, VNet Connections (`vnetconn...`), VPN Sites, and Virtual Hub Route Tables (`RT_VNets`) are present:
       - Classify `topology_type = "azure_vwan"`
       - Map to native vWAN primitives: `azurerm_virtual_wan`, `azurerm_virtual_hub`, `azurerm_virtual_hub_connection`, `azurerm_virtual_hub_route_table`, `azurerm_vpn_gateway`, `azurerm_vpn_site`, `azurerm_point_to_site_vpn_gateway`, `azurerm_express_route_gateway`, `azurerm_network_ddos_protection_plan`.
       - DO NOT generate traditional `azurerm_virtual_network_peering` or standard `azurerm_virtual_network_gateway` for a Virtual WAN architecture!
   - Classic Hub-and-Spoke (AWS / Azure / GCP):
     * Hub VPC/VNet with Inspection / Shared Services peered to Spoke Workloads via Transit Gateway / VNet Peering / VPC Peering.
   - Multi-Tier Web / Mobile Applications:
     * Presentation (Web) -> Business Logic (App) -> Persistence (DB) across Availability Zones.
   - Microservices & Event-Driven:
     * API Gateways, Message Queues (SQS, Event Hubs, PubSub), Event Buses, Serverless Containers.

4. Map Exact Terraform Resource Types:
   - Every single component MUST have a valid, canonical `type` string matching the Terraform provider (e.g. `aws_instance`, `azurerm_linux_virtual_machine`, `google_compute_instance`, `azurerm_virtual_hub`, `aws_lb`, etc.).

5. Output JSON Structure:
   The output MUST be a strict JSON object with:
   - `cloud_provider`: "azure" | "aws" | "gcp"
   - `topology_type`: "azure_vwan" | "hub_and_spoke" | "3_tier" | "microservices" | "serverless" | "custom"
   - `description`: Detailed natural-language summary of what is detected, traffic flow, and high-availability zones.
   - `resources`: Array of objects with `id`, `type`, `name`, `tier`, `attributes`, `connections`.
   - `traffic_flows`: Array of flow paths (source, target, via, description).
""".strip()


class VisionAgent:
    """Converts an architecture diagram image into a structured JSON payload."""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        if api_key == "":
            raise ValueError("API key must not be empty.")
        self.api_key = api_key or settings.AZURE_OPENAI_API_KEY or settings.GEMINI_API_KEY
        if not self.api_key:
            raise ValueError("API key must not be empty.")
        self._model_name = model or (settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY else settings.GEMINI_MODEL)
        from utils.llm_client import UnifiedLLMClient
        self.llm = UnifiedLLMClient(model=self._model_name, api_key=self.api_key)
        log.debug("VisionAgent initialised with provider %s, model %s", self.llm.provider, self.llm.model)

    # ─── Public API ──────────────────────────────────────────────────────────

    def analyze(
        self,
        diagram_path: Path | str,
        cloud_provider: str = "azure",
        custom_prompt: str = "",
        spreadsheet_path: Path | str | None = None,
    ) -> dict[str, Any]:
        """Backward-compatible alias for extract_architecture."""
        return self.extract_architecture(
            input_source=diagram_path,
            cloud_provider=cloud_provider,
            custom_prompt=custom_prompt,
            spreadsheet_path=spreadsheet_path,
        )

    def analyze_from_prompt(
        self,
        prompt: str,
        cloud_provider: str = "azure",
    ) -> dict[str, Any]:
        """Backward-compatible alias for prompt-only architecture extraction."""
        return self.extract_architecture(
            input_source=prompt,
            cloud_provider=cloud_provider,
            custom_prompt=prompt,
        )

    def extract_architecture(
        self,
        input_source: Path | str | Any,
        cloud_provider: str = "azure",
        custom_prompt: str = "",
        spreadsheet_path: Path | str | None = None,
    ) -> dict[str, Any]:
        """
        Extracts structured architecture from any multimodal input source:
        - Image Diagrams (PNG/JPG/WEBP)
        - PDF Architecture Documents (.pdf)
        - Excel/CSV Spreadsheets (.xlsx, .xls, .csv)
        - Text/Markdown specifications (.txt, .md)
        - Custom user prompts & production defaults
        """
        from utils.input_loader import UniversalInputLoader, LoadedInput

        if isinstance(input_source, LoadedInput):
            loaded = input_source
        else:
            loaded = UniversalInputLoader.load(
                input_path=input_source,
                cloud_provider=cloud_provider,
                custom_prompt=custom_prompt,
                spreadsheet_path=spreadsheet_path,
            )

        log.info("VisionAgent: processing input type '%s' for cloud '%s'", loaded.primary_file_type, loaded.cloud_provider)

        prompt_sections = [
            f"Target Cloud Provider: {loaded.cloud_provider.upper()}",
            "Task: Extract all cloud resources, topology, traffic flows, and security zones from the input.",
        ]

        if loaded.extracted_text:
            prompt_sections.append(f"Document / Spreadsheet Content:\n{loaded.extracted_text}")

        if loaded.custom_prompt:
            prompt_sections.append(f"User Custom Instructions / Overrides:\n{loaded.custom_prompt}")

        defaults_json = json.dumps(loaded.injected_defaults, indent=2)
        prompt_sections.append(
            f"Standard Production Defaults (Use these values if not explicitly specified in the input):\n{defaults_json}"
        )

        user_prompt = "\n\n".join(prompt_sections)

        # 1. Primary dispatch via UnifiedLLMClient (Azure OpenAI / OpenAI / Gemini)
        try:
            log.info("VisionAgent: extracting architecture via %s (%s)", self.llm.provider, self.llm.model)
            payload = self.llm.generate_json(
                system_prompt=_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                image_bytes=loaded.raw_bytes if loaded.raw_bytes else None,
                mime_type=loaded.mime_type or "image/jpeg",
                temperature=0.1,
            )
            self._validate_payload(payload)
            # Attach confidence warning for image-based inputs
            if loaded.primary_file_type == "image":
                payload["_confidence_warning"] = (
                    "This content was extracted from an image using LLM vision. "
                    "Values (especially CIDRs, IPs, port numbers) MUST be verified by a human before proceeding."
                )
                payload["_is_image_input"] = True
            log.info(
                "VisionAgent: extracted %d resources (provider: %s)",
                len(payload.get("resources", [])),
                payload.get("cloud_provider", "unknown"),
            )
            return payload
        except Exception as exc:
            if self.llm.provider == "azure_openai" or not settings.GEMINI_API_KEY:
                log.error("Azure OpenAI vision extraction failed: %s", exc)
                raise
            log.warning("Primary LLM call in VisionAgent failed (%s). Attempting Gemini fallback rotation...", exc)

        # 2. Gemini fallback loop if primary failed
        contents_parts: list[Any] = []
        if loaded.raw_bytes:
            contents_parts.append(genai_types.Part.from_bytes(data=loaded.raw_bytes, mime_type=loaded.mime_type))
        contents_parts.append(user_prompt)

        _FALLBACK_MODELS = [
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-3.7-flash",
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
        ]
        models_to_try = list(dict.fromkeys(_FALLBACK_MODELS))

        last_exc = None
        gemini_client = None
        if settings.GEMINI_API_KEY:
            try:
                from google import genai
                from google.genai import types as genai_types
                gemini_client = genai.Client(api_key=settings.GEMINI_API_KEY)
            except Exception as e:
                log.warning("Could not initialize google.genai client: %s", e)
        if gemini_client:
            for model_cand in models_to_try:
                for attempt in range(2):
                    try:
                        log.info("VisionAgent: extracting with fallback model '%s' (attempt %d/2)", model_cand, attempt + 1)
                        resp = gemini_client.models.generate_content(
                            model=model_cand,
                            contents=contents_parts,
                            config=genai_types.GenerateContentConfig(
                                system_instruction=_SYSTEM_PROMPT,
                                response_mime_type="application/json",
                                response_schema=_RESOURCE_SCHEMA,
                                temperature=0.1,
                            ),
                        )
                        raw_text = resp.text.strip() if resp and resp.text else ""
                        payload = self._parse_json(raw_text)
                        self._validate_payload(payload)
                        return payload
                    except Exception as exc:
                        last_exc = exc
                        log.warning("Fallback model '%s' hit error (%s). Trying next...", model_cand, exc)
                        break

        raise RuntimeError(f"Vision extraction failed across all providers: {last_exc}") from last_exc

    # ─── Internal helpers ────────────────────────────────────────────────────

    @staticmethod
    def _load_image(path: Path) -> bytes:
        with open(path, "rb") as fh:
            return fh.read()

    @staticmethod
    def _infer_mime(path: Path) -> str:
        ext = path.suffix.lower()
        return {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "image/png")

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any]:
        text = text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Resilient repair for cutoffs / unbalanced quotes or braces
        cleaned = text
        if cleaned.count('"') % 2 != 0:
            cleaned += '"'
        open_curly = cleaned.count('{') - cleaned.count('}')
        open_square = cleaned.count('[') - cleaned.count(']')
        if open_square > 0:
            cleaned += ']' * open_square
        if open_curly > 0:
            cleaned += '}' * open_curly

        try:
            return json.loads(cleaned)
        except Exception:
            pass

        # Regex search for outer JSON payload
        m = re.search(r'(\{[\s\S]*\})', text)
        if m:
            cand = m.group(1)
            if cand.count('"') % 2 != 0:
                cand += '"'
            c_curly = cand.count('{') - cand.count('}')
            c_square = cand.count('[') - cand.count(']')
            if c_square > 0:
                cand += ']' * c_square
            if c_curly > 0:
                cand += '}' * c_curly
            try:
                return json.loads(cand)
            except Exception:
                pass

        raise ValueError("Invalid JSON from VisionAgent: Unable to parse response structure.")

    @staticmethod
    def _validate_payload(payload: dict[str, Any]) -> None:
        if "resources" not in payload or not isinstance(payload["resources"], list):
            for alt_key in ("components", "resource_mappings", "items", "nodes", "elements"):
                if alt_key in payload and isinstance(payload[alt_key], list):
                    payload["resources"] = payload[alt_key]
                    break
        if "resources" not in payload or not isinstance(payload["resources"], list):
            raise ValueError("VisionAgent payload missing 'resources' list.")
        if not payload["resources"]:
            raise ValueError("No resources detected in the diagram.")
