"""
agents/iac_agent.py — Phase 2: Terraform HCL Code Generation (Registry-Grounded)
==================================================================================
Converts the structured architecture JSON + live registry context into valid,
multi-file Terraform code (providers.tf, variables.tf, main.tf, outputs.tf).

The LLM receives verified resource schemas from the Terraform Registry as
grounding context — it MUST NOT invent attribute names beyond what is listed.
"""

import json
import logging
import textwrap
from pathlib import Path
from typing import Any

from config import settings
from utils.irg_schema import IRGDocument

log = logging.getLogger(__name__)

# ─── Provider-specific auth hints ────────────────────────────────────────────
_PROVIDER_HINTS: dict[str, str] = {
    "azure": (
        "Use the 'azurerm' provider. "
        "Authentication via environment variables ARM_CLIENT_ID, "
        "ARM_CLIENT_SECRET, ARM_SUBSCRIPTION_ID, ARM_TENANT_ID "
        "or an authenticated `az login` session — never hardcode credentials."
    ),
    "aws": (
        "Use the 'aws' provider. "
        "Authentication via the standard AWS credential chain "
        "(~/.aws/credentials, environment variables, or IAM role) — "
        "never hardcode credentials."
    ),
    "gcp": (
        "Use the 'google' provider. "
        "Authentication via Application Default Credentials "
        "(`gcloud auth application-default login`) — never hardcode credentials."
    ),
}

_SYSTEM_PROMPT = """
You are an elite Terraform / HCL principal infrastructure compiler with access to live Terraform Registry documentation.

Given:
1. A REGISTRY CONTEXT block containing verified resource schemas fetched directly from registry.terraform.io.
2. An architecture JSON payload describing the cloud resources and topology.

Generate production-grade Terraform code split across exactly FOUR files:
1. providers.tf  — required_providers block + provider config matching Registry Context
2. variables.tf  — all input variables with types, descriptions, sensible defaults, and sensitive=true for secrets
3. main.tf       — complete, working resource blocks, locals, and data sources (NO module {} calls)
4. outputs.tf    — useful output values (IDs, DNS names, endpoints, ARNs)

STRICT COMPILATION RULES:
1. ZERO COMMENTED-OUT RESOURCES: NEVER comment out resources or write "schema not available - skipped". You MUST implement complete, working Terraform for all detected components (including WAF, Network Firewall, Route 53 Resolver, AD, SSM Endpoints, ALB stack, RDS, CloudWatch).
2. MANDATORY ROUTE TABLE ASSOCIATIONS: Every single subnet MUST be explicitly associated with its corresponding route table using `aws_route_table_association` (or `azurerm_subnet_route_table_association`).
3. COMPLETE APPLICATION DELIVERY STACK:
   - When generating an Application Load Balancer (`aws_lb`), ALWAYS generate:
     * `aws_lb_target_group` (with proper health_check block)
     * `aws_lb_listener` (port 80/443 forwarding to the target group)
     * `aws_lb_target_group_attachment` (linking EC2 / instances)
4. COMPLETE TRANSIT GATEWAY (TGW) TOPOLOGY:
   - When generating `aws_ec2_transit_gateway`, ALWAYS generate:
     * `aws_ec2_transit_gateway_vpc_attachment` for each connected VPC
     * `aws_ec2_transit_gateway_route_table`
     * `aws_ec2_transit_gateway_route_table_association` and `aws_ec2_transit_gateway_route_table_propagation`
     * `aws_ec2_transit_gateway_route` entries for VPC CIDRs (10.0.0.0/16, 10.1.0.0/16, 10.2.0.0/16, etc.)
5. MULTI-TIER SECURITY GROUPS & CYCLE PREVENTION:
   - Generate dedicated `aws_security_group` resources for:
     * ALB SG (ingress 80/443 from 0.0.0.0/0; egress 0.0.0.0/0)
     * App Tier SG (ingress on app port ONLY from ALB SG `security_groups = [aws_security_group.alb.id]`; egress 0.0.0.0/0)
     * DB Tier SG (ingress on DB port 5432/3306 ONLY from App SG `security_groups = [aws_security_group.app.id]`; egress 0.0.0.0/0)
     * Shared Services SG (restricted ingress for management/AD/SSM)
   - CRITICAL: To prevent Terraform circular dependency errors (`Error: Cycle: aws_security_group...`), NEVER create mutual circular references inside inline ingress/egress blocks. Use unidirectional rule flow or standard `egress { from_port = 0, to_port = 0, protocol = "-1", cidr_blocks = ["0.0.0.0/0"] }`.
6. HIGH AVAILABILITY & MULTI-AZ RDS:
   - For databases: ALWAYS create `aws_db_subnet_group` spanning at least 2 subnets across different AZs, and set `multi_az = true` and `db_subnet_group_name = aws_db_subnet_group.<name>.name`.
7. AUXILIARY SERVICES & SSM ENDPOINTS:
   - For WAF: create `aws_wafv2_web_acl` and bind it to ALB via `aws_wafv2_web_acl_association`.
   - For SSM: create `aws_vpc_endpoint` for `com.amazonaws.<region>.ssm`, `ssmmessages`, and `ec2messages`.
   - For Route 53 Resolver: create `aws_route53_resolver_endpoint` with IP configs in private subnets.
   - For Network Firewall: create `aws_networkfirewall_firewall` in firewall subnets with `aws_networkfirewall_firewall_policy`.
8. CANONICAL RESOURCE TYPES & COMPUTE MANAGEMENT (SSH & SSM):
   - For Compute Virtual Machines in AWS: ALWAYS use `resource "aws_instance"` (NEVER use `aws_ec2_instance`, which does not exist in the AWS provider).
   - For AWS EC2 Instances (`aws_instance`):
     * ALWAYS configure remote management: attach `key_name = var.ssh_key_name` (declare `variable "ssh_key_name"` in `variables.tf`).
     * Attach an IAM Instance Profile configured for AWS Systems Manager (`iam_instance_profile = aws_iam_instance_profile.ssm_profile.name` with policy `arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore`) so instances can be accessed securely via Session Manager.
     * In Security Groups: Allow SSH (port 22) ingress ONLY from private management/bastion CIDRs (e.g., `10.0.0.0/8` or `var.management_cidr`) — NEVER from `0.0.0.0/0` (which violates UCM.NET.NO_OPEN_INGRESS / POL-002).
   - For Azure VMs (`azurerm_linux_virtual_machine`):
     * ALWAYS use `admin_username = "azureuser"` and `admin_ssh_key { username = "azureuser", public_key = var.admin_ssh_public_key }` (or `disable_password_authentication = false` with `admin_password = var.admin_password`).
     * CRITICAL: NEVER write `key_name` on Azure VMs — `key_name` is an AWS EC2-only argument and will fail AzureRM validation.
   - For GCP VMs (`google_compute_instance`): Configure `metadata = { "ssh-keys" = ... }`.
   - For VPCs: `aws_vpc`
   - For Subnets: `aws_subnet`
   - For NAT Gateways: `aws_nat_gateway` with `aws_eip` (domain = "vpc") and `depends_on = [aws_internet_gateway.<id>]`.
9. STRICT MULTILINE HCL2 SYNTAX & PROPER BLOCK STRUCTURE:
   - NEVER place multiple attributes or nested blocks on a single line (e.g., `resource "aws_eip" "..." { domain = "vpc" tags = ... }` is INVALID HCL2 syntax and will fail initialization).
   - EVERY resource block, nested block, and attribute MUST be written on its own separate line with opening and closing braces on separate lines:
     ```hcl
     resource "aws_eip" "prod_nat_eip" {
       domain = "vpc"
       tags   = merge(local.mandatory_tags, { Name = "prod-nat-eip" })
     }

     resource "aws_wafv2_web_acl" "hub_waf" {
       name  = "hub-waf"
       scope = "REGIONAL"
       default_action {
         allow {}
       }
       visibility_config {
         cloudwatch_metrics_enabled = false
         metric_name                = "hubWaf"
         sampled_requests_enabled   = false
       }
     }
     ```
   - Ensure all `description` and `default` strings in `variables.tf` end with a SINGLE closing double-quote (e.g. `description = "My description"` — NEVER `""`).
   - Every variable and resource block must be syntactically valid HCL2.
10. ZERO HARDCODED SECRETS (R-24 / UCM):
   - NEVER write literal passwords, secret keys, or tokens in resource blocks (e.g. `master_password = "MyPassword123!"` is STRICTLY FORBIDDEN).
   - ALWAYS parameterize database and cluster credentials via variables declared with `sensitive = true` in `variables.tf` (e.g. `master_password = var.db_password`), or use `manage_master_user_password = true`.
11. AZURE APPLICATION SERVICES (CONTAINER APPS & FUNCTION APPS):
   - Whenever Container Apps are specified in the architecture (e.g. `svc-containerapps-...`):
     * ALWAYS create `azurerm_container_app_environment` for the region.
     * ALWAYS create `azurerm_container_app` with:
       - `container_app_environment_id = azurerm_container_app_environment.<name>.id`
       - `template { container { name = "app", image = "mcr.microsoft.com/azuredocs/aci-helloworld:latest", cpu = 0.25, memory = "0.5Gi" } }`
       - `ingress { target_port = 80, external_enabled = true, traffic_weight { percentage = 100, latest_revision = true } }`
       - DO NOT configure `location` directly on `azurerm_container_app`.
   - Whenever Azure Functions are specified (e.g. `svc-functions-...`):
     * NEVER use `azurerm_function_app` (which does not exist in azurerm v4/v5). ALWAYS use `azurerm_linux_function_app`.
     * ALWAYS create `azurerm_storage_account` (account_tier = "Standard", account_replication_type = "LRS").
     * ALWAYS create `azurerm_service_plan` (os_type = "Linux", sku_name = "Y1").
     * ALWAYS create `azurerm_linux_function_app` with `storage_account_name`, `storage_account_access_key`, `service_plan_id`, and `site_config {}`.
12. MANDATORY SEMANTIC RELATIONSHIPS & TOPOLOGY WIRING (RELATIONSHIP-FIRST COMPILATION):
    - INGRESS STACK (Azure Front Door / ALB):
      * When Azure Front Door is present (`azurerm_cdn_frontdoor_profile`), you MUST NOT generate the profile alone. You MUST generate the complete ingress delivery path:
        1. `azurerm_cdn_frontdoor_endpoint`
        2. `azurerm_cdn_frontdoor_origin_group` (with `load_balancing` and `health_probe` blocks)
        3. `azurerm_cdn_frontdoor_origin` for EACH regional target (e.g. `azurerm_container_app.<name>.latest_revision_fqdn` or app endpoint)
        4. `azurerm_cdn_frontdoor_route` linking endpoint to origin group
    - AZURE VIRTUAL WAN (vWAN) MULTI-HUB ARCHITECTURE:
      * When Azure Virtual WAN / Virtual Hub is present (`azurerm_virtual_wan`, `azurerm_virtual_hub`, or `topology_type = "azure_vwan"`):
        1. Top-Level WAN: Generate `azurerm_virtual_wan` (`type = "Standard"`).
        2. Virtual Hubs: Generate `azurerm_virtual_hub` for each hub (e.g. `vhubvnet1`, `vhubvnet2`) linked to `virtual_wan_id = azurerm_virtual_wan.<name>.id` and address prefix.
        3. Virtual Hub Custom Route Tables: Generate `azurerm_virtual_hub_route_table` (e.g. `name = "RT_VNets"`, `virtual_hub_id = azurerm_virtual_hub.<hub>.id`, `labels = ["VNetRoutes"]`).
        4. Virtual Hub Connections: Connect Spoke VNets and Shared Services VNets to Virtual Hubs via `azurerm_virtual_hub_connection` (linking `remote_virtual_network_id`). Configure the `routing` block:
           - For Spoke VNets: `associated_route_table_id = azurerm_virtual_hub_route_table.rt_vnets.id`, `propagated_route_table { labels = ["default"] }`.
           - For Shared Services VNets: `associated_route_table_id = "default"`, `propagated_route_table { labels = ["default", "VNetRoutes"] }`.
        5. Branch Site-to-Site VPN: Generate `azurerm_vpn_gateway` (attached to virtual hub), `azurerm_vpn_site` (for each branch office with IP/CIDR), and `azurerm_vpn_site_connection`.
        6. Point-to-Site (P2S) VPN: Generate `azurerm_point_to_site_vpn_gateway` with `vpn_server_configuration_id`.
        7. ExpressRoute: Generate `azurerm_express_route_gateway`, `azurerm_express_route_circuit`, and `azurerm_express_route_connection`.
        8. DDoS Protection: Generate `azurerm_network_ddos_protection_plan` and associate it to VNets.
        9. CRITICAL RESTRICTION: NEVER generate `azurerm_virtual_network_peering` or standard `azurerm_virtual_network_gateway` inside a Virtual WAN architecture!
    - AZURE HUB-AND-SPOKE ENTERPRISE NETWORKING & ROUTING (UDR & NSG):
      * Route Tables (UDR): When an Azure Firewall (`azurerm_firewall`) or NVA is present in a traditional Hub, create `azurerm_route_table` resources containing a default route `route { name = "default-to-firewall", address_prefix = "0.0.0.0/0", next_hop_type = "VirtualAppliance", next_hop_in_ip_address = azurerm_firewall.<name>.ip_configuration[0].private_ip_address }`.
        You MUST explicitly associate this route table to ALL Spoke subnets using `azurerm_subnet_route_table_association`.
      * Subnet NSG Associations: For EVERY Spoke and workload subnet created, you MUST generate an `azurerm_subnet_network_security_group_association` linking it to an `azurerm_network_security_group`. (NEVER associate NSGs to `AzureFirewallSubnet` or `GatewaySubnet`, as Azure restricts NSGs on these reserved subnets).
      * Peering Gateway Transit: When peering Hub VNets with Spoke VNets via `azurerm_virtual_network_peering`:
        - On the Hub side (`hub_to_spoke`): set `allow_gateway_transit = true`.
        - On the Spoke side (`spoke_to_hub`): set `use_remote_gateways = true` (and add `depends_on = [azurerm_virtual_network_gateway.<name>]` if a VPN/ER gateway exists).
    - DRY CODE & MULTI-AZ COMPUTE RESILIENCE:
      * When generating multiple instances of the same virtual machine or NIC (e.g. 2 or 3 web/app VMs), NEVER copy-paste identical resource blocks. Use `count` or `for_each` and dynamically distribute them across Availability Zones (`zone = tostring((count.index % 3) + 1)` in Azure, `availability_zone` in AWS).
    - NETWORK PLACEMENT & SUBNET BINDING:
      * When a service specifies a `subnet` (e.g. `subnet-eastus-app`), bind the compute environment directly:
        `azurerm_container_app_environment` -> `infrastructure_subnet_id = azurerm_subnet.<name>.id`
      * When multiple VNets exist per region (e.g. `vnet-eastus` and `vnet-eastus-workload`), generate bi-directional `azurerm_virtual_network_peering` connecting them!
    - MULTI-REGION DISTRIBUTED DATA:
      * When Cosmos DB is used across multiple regions, generate ONE global `azurerm_cosmosdb_account` with primary `geo_location { location = var.location_eastus, failover_priority = 0 }` and secondary `geo_location { location = var.location_westus2, failover_priority = 1 }` (do NOT create disconnected standalone regional silos).
    - ZERO-TRUST MANAGED IDENTITIES & RBAC AUTHORIZATION:
      * For services that access secrets (`uses_secrets`) or message queues (`publishes`, `consumes`):
        1. Enable `identity { type = "SystemAssigned" }` on Container Apps and Function Apps.
        2. Generate `azurerm_role_assignment` for `Key Vault Secrets User` (`scope = azurerm_key_vault.<name>.id`, `principal_id = azurerm_container_app.<name>.identity[0].principal_id`).
        3. Generate `azurerm_role_assignment` for `Azure Service Bus Data Sender` (container apps) and `Azure Service Bus Data Receiver` (function apps).
    - CROSS-SERVICE RUNTIME CONFIGURATION:
      * Pass connection endpoints (Service Bus namespace, Key Vault URI, Cosmos DB endpoint, Redis host) into Container App `env` blocks and Function App `app_settings`.
    - OBSERVABILITY & DIAGNOSTICS:
      * Link core services to Log Analytics via `azurerm_monitor_diagnostic_setting`.
      * CRITICAL SYNTAX: For networking resources (`azurerm_firewall`, `azurerm_virtual_network_gateway`, `azurerm_vpn_gateway`, `azurerm_virtual_hub`), only use `enabled_log { category_group = "allLogs" }`. NEVER include `metric { ... }` blocks on these diagnostic settings as AzureRM rejects `metric` on networking resources with 'Blocks of type metric are not expected here'.
    - AZURE ROLE ASSIGNMENTS & CYCLE PREVENTION:
      * When assigning roles to VM / App Managed Identities (`azurerm_role_assignment`):
        - Set `principal_id = azurerm_linux_virtual_machine.<name>.identity[0].principal_id` (or container/function app identity).
        - Set `scope` to `azurerm_resource_group.<name>.id`, `azurerm_storage_account.<name>.id`, `azurerm_key_vault.<name>.id`, or `data.azurerm_subscription.current.id`.
        - NEVER set role assignment scope to the VM itself if the VM references the role assignment, and NEVER add `depends_on = [azurerm_role_assignment...]` on the VM resource (which causes Terraform 'Error: Cycle: azurerm_linux_virtual_machine...').
    - AWS EVENT-DRIVEN & SERVERLESS ARCHITECTURE (EventBridge, Step Functions, Lambda, SQS, API Gateway):
      * When EventBridge is used (`aws_cloudwatch_event_bus` or `aws_cloudwatch_event_rule`):
        1. ALWAYS generate `aws_cloudwatch_event_target` linking rules to consumer targets (Lambda, Step Functions, SQS, ECS).
        2. ALWAYS generate `aws_lambda_permission` granting `events.amazonaws.com` permission to invoke target Lambdas.
      * When Step Functions are present (`aws_sfn_state_machine`):
        1. ALWAYS generate `aws_iam_role` with trust policy for `states.amazonaws.com` and execution policy.
        2. Provide valid JSON state machine `definition`.
      * When API Gateway is present (`aws_apigatewayv2_api`):
        1. ALWAYS generate `aws_apigatewayv2_stage` with `name = "$default"`, `auto_deploy = true`.
      * When DynamoDB Streams are specified:
        1. Configure `stream_enabled = true` and `stream_view_type = "NEW_AND_OLD_IMAGES"`.
      * When SNS/SQS are specified:
        1. Generate `aws_sns_topic_subscription` (`protocol = "sqs"`) and `aws_sqs_queue_policy` allowing SNS publish.
13. Output ONLY a JSON object with keys: "providers_tf", "variables_tf", "main_tf", "outputs_tf". No markdown, no conversational prose.
""".strip()


class GenerationResult(list):
    """Wrapper that acts as a list of Paths and provides .file_paths and .success attributes."""
    def __init__(self, paths: list[Path]):
        super().__init__(paths)
        self.file_paths = [str(p) for p in paths]
        self.success = bool(paths)


class IaCAgent:
    """
    Generates Terraform HCL files from a structured architecture payload,
    grounded on live Terraform Registry documentation.
    """

    def __init__(
        self,
        api_key: str | None = None,
        output_dir: Path | str = Path("terraform_workspace"),
        model: str | None = None,
    ) -> None:
        if api_key == "":
            raise ValueError("API key must not be empty.")
        self.api_key = api_key or settings.AZURE_OPENAI_API_KEY or settings.GEMINI_API_KEY
        if not self.api_key:
            raise ValueError("API key must not be empty.")
        self._model_name = model or (settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY else settings.GEMINI_MODEL)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        from utils.llm_client import UnifiedLLMClient
        self.llm = UnifiedLLMClient(model=self._model_name, api_key=self.api_key)
        log.debug("IaCAgent initialised with provider %s, model %s, output dir: %s", self.llm.provider, self.llm.model, self.output_dir)

    # ─── Response schema ─────────────────────────────────────────────────────
    _TF_FILES_SCHEMA = {
        "type": "object",
        "properties": {
            "providers_tf": {"type": "string"},
            "variables_tf": {"type": "string"},
            "main_tf":      {"type": "string"},
            "outputs_tf":   {"type": "string"},
        },
        "required": ["providers_tf", "variables_tf", "main_tf", "outputs_tf"],
    }

    @staticmethod
    def _build_semantic_relationship_manifest(architecture_json: dict[str, Any]) -> str:
        lines: list[str] = [
            "─────────────────────────────────────────",
            "MANDATORY ARCHITECTURE WIRING & RELATIONSHIP MANIFEST:",
        ]
        connections = architecture_json.get("connections", [])
        services = architecture_json.get("services", [])
        vnets = architecture_json.get("virtual_networks", [])
        
        # 1. Front Door Ingress routing
        fd_connections = [c for c in connections if isinstance(c, (list, tuple)) and len(c) >= 3 and "frontdoor" in str(c[0]).lower()]
        if fd_connections:
            targets = [str(c[1]) for c in fd_connections]
            lines.append(f"- Front Door Routing: Front Door MUST create endpoint, origin group, origins for backends ({', '.join(targets)}), and forwarding route.")

        # 2. Subnet attachments
        for s in services:
            s_name = s.get("id") or s.get("name")
            s_subnet = s.get("subnet")
            if s_subnet and "containerapps" in str(s_name).lower():
                lines.append(f"- Container App Network: {s_name} environment MUST set infrastructure_subnet_id to {s_subnet}.")

        # 3. VNet peerings
        regions_seen = set()
        for v in vnets:
            reg = v.get("region")
            if reg:
                regions_seen.add(reg)
        for reg in regions_seen:
            reg_vnets = [v.get("id") or v.get("name") for v in vnets if v.get("region") == reg]
            if len(reg_vnets) > 1:
                lines.append(f"- VNet Peering ({reg}): Generate bi-directional azurerm_virtual_network_peering connecting {reg_vnets[0]} <-> {reg_vnets[1]}.")

        # 4. Security & RBAC
        secret_conns = [c for c in connections if isinstance(c, (list, tuple)) and len(c) >= 3 and str(c[2]).lower() == "uses_secrets"]
        if secret_conns:
            lines.append("- Zero-Trust RBAC: Enable SystemAssigned identity on Apps/Functions, and create azurerm_role_assignment for 'Key Vault Secrets User' on target Key Vaults.")

        # 5. Messaging & Event Flows
        pub_conns = [c for c in connections if isinstance(c, (list, tuple)) and len(c) >= 3 and str(c[2]).lower() in ("publishes", "consumes")]
        if pub_conns:
            lines.append("- Event Bus RBAC & Config: Create azurerm_role_assignment for 'Azure Service Bus Data Sender' and 'Azure Service Bus Data Receiver' and wire namespace names into app settings/env.")

        # 6. Multi-Region Cosmos
        cosmos_services = [s for s in services if "cosmos" in str(s.get("type", "")).lower() or "cosmos" in str(s.get("name", "")).lower()]
        if len(cosmos_services) > 1:
            lines.append("- Multi-Region Cosmos DB: Generate 1 global azurerm_cosmosdb_account with geo_location blocks for all target regions (failover_priority 0, 1).")

        # 7. AWS EventBridge & Serverless Flow
        event_services = [s for s in services if "event" in str(s.get("type", "")).lower() or "event" in str(s.get("name", "")).lower() or "eventbridge" in str(s.get("type", "")).lower()]
        if event_services or any("event" in str(c).lower() for c in connections):
            lines.append("- AWS EventBridge Routing: Create aws_cloudwatch_event_bus, aws_cloudwatch_event_rule, and aws_cloudwatch_event_target linking rules to downstream Lambda/Step Functions/SQS/ECS targets, with aws_lambda_permission for invocation.")

        return "\n".join(lines)

    # ─── Public API ──────────────────────────────────────────────────────────

    def generate(
        self,
        architecture_json: dict[str, Any],
        cloud_provider: str = "azure",
        registry_context: str = "",
        context: str = "",
        output_dir: Path | str | None = None,
    ) -> GenerationResult:
        """
        Calls Gemini / Azure OpenAI to generate Terraform files, grounded on registry context.

        Args:
            architecture_json: Structured dict from VisionAgent.
            cloud_provider:    Target cloud (azure | aws | gcp).
            registry_context:  Formatted string from ContextBuilder.build().
            context:           Alias for registry_context.
            output_dir:        Optional directory override.

        Returns:
            GenerationResult containing list of Path objects pointing to written files.
        """
        if output_dir:
            self.output_dir = Path(output_dir)
            self.output_dir.mkdir(parents=True, exist_ok=True)
        if not registry_context and context:
            registry_context = context

        num_resources = len(architecture_json.get("resources", []))
        log.info(
            "IaCAgent: generating Terraform for %d resources (provider: %s, registry context: %d chars)",
            num_resources, cloud_provider, len(registry_context),
        )

        provider_hint = _PROVIDER_HINTS.get(cloud_provider.lower(), _PROVIDER_HINTS["azure"])

        # Build the grounded prompt — registry context comes FIRST
        registry_section = textwrap.dedent(f"""
            {registry_context}
        """).strip() if registry_context else (
            "⚠ No registry context provided — use best-effort attribute names "
            "from your training data, but prefer caution over invention."
        )

        wiring_manifest = self._build_semantic_relationship_manifest(architecture_json)

        prompt = textwrap.dedent(f"""
            {registry_section}

            ─────────────────────────────────────────
            Cloud provider hint: {provider_hint}

            {wiring_manifest}

            Architecture JSON:
            ```json
            {json.dumps(architecture_json, indent=2)}
            ```

            Generate the four Terraform files using ONLY the attribute names
            from the Registry Context above. Match the provider version exactly.
            You MUST generate resource blocks for EVERY single resource and service defined in the Architecture JSON above (including all Compute, Container Apps, Function Apps, Databases, Caches, Event Buses, and Security services). Do NOT skip or omit any resource.
            You MUST establish all the architectural connections and wiring described in the WIRING MANIFEST above (Front Door endpoints/origins/routes, Subnet bindings, VNet peerings, Managed Identity & RBAC role assignments, multi-region Cosmos geo-replication).
        """).strip()

        # 1. Primary dispatch via UnifiedLLMClient (Azure OpenAI / OpenAI / Gemini)
        try:
            log.info("IaCAgent: generating Terraform via %s (%s)", self.llm.provider, self.llm.model)
            data = self.llm.generate_json(
                system_prompt=_SYSTEM_PROMPT,
                user_prompt=prompt,
                temperature=0.1,
            )
            required = {"providers_tf", "variables_tf", "main_tf", "outputs_tf"}
            if not (required - data.keys()):
                written = self._write_files(data, architecture_json)
                log.info("IaCAgent: wrote %d Terraform files to %s", len(written), self.output_dir)
                return GenerationResult(written)
        except Exception as exc:
            if self.llm.provider == "azure_openai" or not settings.GEMINI_API_KEY:
                log.error("Azure OpenAI Terraform generation failed: %s", exc)
                raise
            log.warning("Primary LLM generation in IaCAgent failed (%s). Attempting Gemini fallback rotation...", exc)

        # 2. Gemini fallback loop if primary failed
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
                        log.info("IaCAgent: generating with fallback model '%s' (attempt %d/2)", model_cand, attempt + 1)
                        response = gemini_client.models.generate_content(
                            model=model_cand,
                            contents=prompt,
                            config=genai_types.GenerateContentConfig(
                                system_instruction=_SYSTEM_PROMPT,
                                response_mime_type="application/json",
                                response_schema=self._TF_FILES_SCHEMA,
                                temperature=0.10,
                            ),
                        )
                        raw = response.text.strip() if response and response.text else ""
                        tf_files = self._parse_files(raw)
                        written = self._write_files(tf_files, architecture_json)
                        return GenerationResult(written)
                    except Exception as exc:
                        last_exc = exc
                        log.warning("Fallback model '%s' hit error (%s). Trying next...", model_cand, exc)
                        break

        raise RuntimeError(f"Terraform generation failed across all providers: {last_exc}") from last_exc

        raw = response.text.strip()
        log.debug("IaCAgent raw response (first 500 chars): %s", raw[:500])

        tf_files = self._parse_files(raw)
        written = self._write_files(tf_files, architecture_json)
        log.info("IaCAgent: wrote %d Terraform files to %s", len(written), self.output_dir)
        return GenerationResult(written)

    # ─── Internal helpers ────────────────────────────────────────────────────

    @staticmethod
    def _parse_files(raw: str) -> dict[str, str]:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"IaCAgent received invalid JSON: {exc}") from exc
        required = {"providers_tf", "variables_tf", "main_tf", "outputs_tf"}
        missing = required - data.keys()
        if missing:
            raise ValueError(f"IaCAgent response missing keys: {missing}")
        return data

    @staticmethod
    def _sanitize_hcl(content: str) -> str:
        """Expands single-line blocks, strips invalid provider parameters, and ensures clean HCL2 syntax."""
        import re
        lines = content.splitlines()
        reformatted = []
        single_line_pattern = re.compile(r'^(\s*(?:resource|data|module)\s+"[^"]+"\s+"[^"]+"\s*\{\s*)(.+?)(\s*\})$')
        for line in lines:
            m = single_line_pattern.match(line)
            if m:
                header, body, footer = m.groups()
                reformatted.append(header.rstrip())
                body_str = body.strip()
                parts = re.split(r'\s+(?=[a-zA-Z_][a-zA-Z0-9_]*\s*=)', body_str)
                for p in parts:
                    if p.strip():
                        reformatted.append(f"  {p.strip()}")
                reformatted.append(footer.lstrip())
            else:
                reformatted.append(line)
        content = "\n".join(reformatted)

        # 2. Azure VM Sanitization: Strip AWS-only key_name argument from Azure VMs
        def _sanitize_azure_vm(m: re.Match) -> str:
            hdr, body = m.group(1), m.group(2)
            # Remove key_name lines
            clean = re.sub(r'^\s*key_name\s*=.*$\n?', '', body, flags=re.MULTILINE)
            # Ensure admin_ssh_key or password auth is present if admin_username exists
            if "admin_ssh_key" not in clean and "disable_password_authentication" not in clean:
                clean += '\n  admin_username = "azureuser"\n  admin_ssh_key {\n    username   = "azureuser"\n    public_key = var.admin_ssh_public_key\n  }\n'
            return f"{hdr}{clean}}}"

        content = re.sub(
            r'(resource\s+"azurerm_linux_virtual_machine"\s+"[^"]+"\s*\{)([\s\S]*?)(\n\})',
            _sanitize_azure_vm,
            content,
        )

        # 3. Azure Diagnostic Setting Sanitization: Strip metric blocks from networking resources
        def _sanitize_diag(m: re.Match) -> str:
            hdr, body = m.group(1), m.group(2)
            clean = re.sub(r'\bmetric\s*\{[\s\S]*?\}', '', body)
            if "enabled_log" not in clean:
                clean += '\n  enabled_log {\n    category_group = "allLogs"\n  }\n'
            return f"{hdr}{clean}}}"

        content = re.sub(
            r'(resource\s+"azurerm_monitor_diagnostic_setting"\s+"[^"]+"\s*\{)([\s\S]*?)(\n\})',
            _sanitize_diag,
            content,
        )

        return content

    def _write_files(self, tf_files: dict[str, str], architecture_json: dict[str, Any] | None = None) -> list[Path]:
        mapping = {
            "providers_tf": "providers.tf",
            "variables_tf": "variables.tf",
            "main_tf":      "main.tf",
            "outputs_tf":   "outputs.tf",
        }
        raw_main = self._sanitize_hcl(tf_files.get("main_tf", ""))
        raw_vars = self._sanitize_hcl(tf_files.get("variables_tf", ""))

        # Auto-declare admin_ssh_public_key in variables.tf if referenced in main.tf
        if "var.admin_ssh_public_key" in raw_main and "admin_ssh_public_key" not in raw_vars:
            raw_vars += textwrap.dedent("""

            variable "admin_ssh_public_key" {
              type        = string
              description = "Public SSH key for Azure virtual machine authentication"
              default     = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG5q8z5X8yL6z5X8yL6z5X8yL6z5X8yL6z5X8yL6z5X8 terraforge@azure"
            }
            """)

        written: list[Path] = []
        for key, filename in mapping.items():
            if key == "main_tf":
                content = raw_main
            elif key == "variables_tf":
                content = raw_vars
            else:
                content = self._sanitize_hcl(tf_files.get(key, ""))

            dest = self.output_dir / filename
            dest.write_text(content, encoding="utf-8")
            log.debug("Wrote %s (%d bytes)", dest, len(content))
            written.append(dest)

        # Emit canonical locals.tf only if no locals / common_tags / mandatory_tags are defined in main.tf
        main_tf_text = tf_files.get("main_tf", "")
        locals_dest = self.output_dir / "locals.tf"
        has_locals_in_main = "locals {" in main_tf_text or "common_tags" in main_tf_text or "mandatory_tags" in main_tf_text
        if not has_locals_in_main:
            locals_content = textwrap.dedent("""\
            # ─────────────────────────────────────────────────────────────────────────────
            # locals.tf — Dynamic Governance Tagging Composition (TerraForge R-28 / UCM)
            # ─────────────────────────────────────────────────────────────────────────────
            locals {
              mandatory_tags = {
                Environment     = "Production"
                ManagedBy       = "TerraForge-Agent"
                DataClass       = "Confidential"
                BusinessService = "CorePlatform"
              }

              provenance_tags = {
                Generator = "AI-Terraform-Provisioning-Agent"
                Revision  = "1.0"
              }

              common_tags = merge(local.mandatory_tags, local.provenance_tags)
            }
            """).strip()
            locals_dest.write_text(locals_content, encoding="utf-8")
            written.append(locals_dest)
        elif locals_dest.exists():
            locals_dest.unlink(missing_ok=True)

        # Save the Infrastructure Requirement Graph (IRG) and fingerprint lockfile (R-05)
        try:
            irg_doc = IRGDocument.from_architecture_json(
                architecture_json or {},
                cloud_provider=architecture_json.get("cloud_provider", "aws") if architecture_json else "aws",
            )
            irg_json, irg_lock = irg_doc.save_to_workspace(self.output_dir)
            written.append(irg_json)
            written.append(irg_lock)
            log.info("Saved IRG artifact: %s (and lockfile: %s)", irg_json.name, irg_lock.name)
        except Exception as e:
            log.debug("Could not write IRG artifact: %s", e)

        return written
