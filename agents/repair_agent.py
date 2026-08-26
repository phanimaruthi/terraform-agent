"""
agents/repair_agent.py — Phase 3: Registry-Grounded Self-Healing Loop
=======================================================================
Reads validation / security-scan errors, sends ALL .tf files + error logs
+ live registry context to Gemini, receives patched HCL, writes it back.

Key upgrades over v1:
- Reads ALL four .tf files (not just main.tf) for full context
- Writes back whichever files Gemini modifies
- Injects registry_context into every repair prompt (grounded fixes)
- Updated prompt: allows ADDING missing resources (not just patching existing)
"""

import json
import logging
import textwrap
from pathlib import Path
from typing import Any, TYPE_CHECKING

from config import settings
from utils.llm_client import UnifiedLLMClient

if TYPE_CHECKING:
    from utils.runner import TerraformRunner

log = logging.getLogger(__name__)

_REPAIR_SYSTEM_PROMPT = """
You are an expert Terraform principal debugging and self-healing engine with access to live Terraform Registry documentation.

You will receive:
1. A REGISTRY CONTEXT block — the verified attribute names and required arguments
   for every resource type in this configuration. This is the ground truth.
2. The current broken .tf file contents (providers.tf, variables.tf, main.tf, outputs.tf).
3. Error output from terraform init, terraform validate, tflint, tfsec, or checkov.

Your job:
- Analyse every error carefully.
- Produce corrected versions of the files that resolve ALL listed errors.
- Use ONLY attribute names from the REGISTRY CONTEXT for each resource type.
- You MAY add new resources if they are structurally required to fix an error
  (e.g. a missing IAM role, a missing NSG association, a missing private DNS zone).

SPECIAL TROUBLESHOOTING RULES:
1. FIXING "Error: Cycle: aws_security_group...":
   - This occurs when security groups reference each other in a circular loop inside inline ingress/egress blocks.
   - TO RESOLVE: Break the cycle by using unidirectional rule flows (e.g., ALB SG allows public 80/443, App SG allows ingress from ALB SG, DB SG allows ingress from App SG; App/DB SGs use `cidr_blocks = ["0.0.0.0/0"]` for egress rather than referencing ALB SG). Alternatively, move circular ingress rules into standalone `aws_security_group_rule` or `aws_vpc_security_group_ingress_rule` resources.
2. FIXING "Error: Invalid single-argument block definition":
   - This occurs when multiple arguments/tags are compressed into a single line inside `{ ... }`.
   - TO RESOLVE: Expand the resource block so EVERY attribute is on its own separate line with indentation, and closing braces are on their own lines.
3. FIXING "unconfigurable attribute" or "Insufficient blocks":
   - Follow the Registry Context strictly to add required child blocks and remove deprecated arguments.
4. FIXING "azurerm_linux_function_app" missing storage or service plan:
   - Always ensure `azurerm_storage_account` exists and pass `storage_account_name = azurerm_storage_account.<name>.name` and `storage_account_access_key = azurerm_storage_account.<name>.primary_access_key`. Ensure `site_config {}` and `service_plan_id` are configured.
5. FIXING "azurerm_container_app" missing container or traffic_weight:
   - In `template`: include at least one `container { name = "app", image = "mcr.microsoft.com/azuredocs/aci-helloworld:latest", cpu = 0.25, memory = "0.5Gi" }`.
   - In `ingress`: include `traffic_weight { percentage = 100, latest_revision = true }`. Do not configure `location` directly on the container app.
6. FIXING "Duplicate local value definition":
   - Remove duplicate `locals { ... }` block definitions from `main.tf` if `locals.tf` exists, or keep only one local definition per variable name across all files.
7. FIXING "Error: Invalid resource type azurerm_function_app":
   - Replace with `azurerm_linux_function_app` and ensure `azurerm_storage_account` and `azurerm_service_plan` are referenced.
8. FIXING Unassociated NSGs or Subnets:
   - For every spoke/workload subnet, ensure `azurerm_subnet_network_security_group_association` exists (except for `AzureFirewallSubnet` and `GatewaySubnet`).
9. FIXING Missing Route Tables (UDR) in Hub-and-Spoke:
   - Ensure spoke subnets have `azurerm_subnet_route_table_association` pointing default route `0.0.0.0/0` to the firewall private IP.
10. FIXING Missing Gateway Transit on VNet Peering:
    - Set `allow_gateway_transit = true` on hub peerings and `use_remote_gateways = true` on spoke peerings.
11. FIXING "Error: Cycle: azurerm_linux_virtual_machine..., azurerm_role_assignment...":
    - This occurs when a VM's role assignment creates a circular reference with the VM resource.
    - TO RESOLVE: Ensure `azurerm_role_assignment` sets `scope` to a parent scope (`azurerm_resource_group.rg.id`, `azurerm_storage_account.sa.id`, or `data.azurerm_subscription.current.id`), and ensure the VM resource DOES NOT have `depends_on = [azurerm_role_assignment...]` or reference the role assignment.
12. FIXING "Error: Unsupported block type on main.tf ... in resource 'azurerm_monitor_diagnostic_setting': metric { Blocks of type 'metric' are not expected here" or "one of enabled_log,enabled_metric must be specified":
    - Networking resources in Azure (firewalls, gateways, vWAN hubs) require an explicit log configuration.
    - TO RESOLVE: Include `enabled_log { category_group = "allLogs" }` inside the `azurerm_monitor_diagnostic_setting` resource, and omit any `metric { ... }` or `enabled_metric` blocks.
13. FIXING "Error: Unsupported argument ... in resource 'azurerm_linux_virtual_machine': key_name = var.ssh_key_name An argument named 'key_name' is not expected here":
    - 'key_name' is an AWS EC2-only argument and does not exist in AzureRM.
    - TO RESOLVE: Remove 'key_name' from `azurerm_linux_virtual_machine` and replace it with:
      `admin_ssh_key { username = "azureuser", public_key = var.admin_ssh_public_key }` (and declare `variable "admin_ssh_public_key"` in `variables.tf`).

- Output a JSON object with keys: "providers_tf", "variables_tf", "main_tf", "outputs_tf".
  Only include keys for files you actually changed — omit unchanged files.
  Each value is the COMPLETE corrected HCL content for that file.
- No markdown fences, no explanations — only the JSON object.
""".strip()

_TF_REPAIR_SCHEMA = {
    "type": "object",
    "properties": {
        "providers_tf": {"type": "string"},
        "variables_tf": {"type": "string"},
        "main_tf":      {"type": "string"},
        "outputs_tf":   {"type": "string"},
    },
    # All optional — LLM returns only changed files
}


class RepairResult:
    """Wrapper holding self-healing outcome that behaves as a boolean and exposes diagnostic fields."""
    def __init__(
        self,
        success: bool,
        attempts_used: int = 1,
        errors_resolved: list[str] | None = None,
        final_error: str = "",
    ) -> None:
        self.success = success
        self.attempts_used = attempts_used
        self.errors_resolved = errors_resolved or []
        self.final_error = final_error

    def __bool__(self) -> bool:
        return self.success


class RepairAgent:
    """
    Autonomous self-healing agent for Terraform HCL errors.
    """

    def __init__(
        self,
        api_key: str | None = None,
        runner: Any = None,
        output_dir: Path | str = Path("terraform_workspace"),
        max_attempts: int = 5,
        skip_security_scan: bool = False,
        registry_context: str = "",
        model: str | None = None,
        **kwargs: Any,
    ) -> None:
        if api_key == "":
            raise ValueError("API key must not be empty.")
        self.api_key = api_key or settings.AZURE_OPENAI_API_KEY or settings.GEMINI_API_KEY
        if not self.api_key:
            raise ValueError("API key must not be empty.")
        self._model_name = model or (settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY else settings.GEMINI_MODEL)
        self._runner = runner
        self._output_dir = Path(output_dir)
        self._max_attempts = max_attempts
        self._skip_security = skip_security_scan
        self._registry_context = registry_context   # injected into every repair call
        self.llm = UnifiedLLMClient(model=self._model_name, api_key=self.api_key)
        log.debug("RepairAgent initialised with provider %s, model %s", self.llm.provider, self.llm.model)

        # Map of tf file key → path on disk
        self._tf_files: dict[str, Path] = {
            "providers_tf": self._output_dir / "providers.tf",
            "variables_tf": self._output_dir / "variables.tf",
            "main_tf":      self._output_dir / "main.tf",
            "outputs_tf":   self._output_dir / "outputs.tf",
        }

    # ─── Public API ──────────────────────────────────────────────────────────

    def validate_and_repair(
        self,
        runner: Any = None,
        workspace_dir: Path | str | None = None,
        context: str = "",
        skip_security: bool = True,
    ) -> RepairResult:
        """Backward-compatible alias for run_healing_loop."""
        if runner is not None:
            self._runner = runner
        if workspace_dir is not None:
            self._output_dir = Path(workspace_dir)
            self._tf_files = {
                "providers_tf": self._output_dir / "providers.tf",
                "variables_tf": self._output_dir / "variables.tf",
                "main_tf":      self._output_dir / "main.tf",
                "outputs_tf":   self._output_dir / "outputs.tf",
            }
        if context:
            self._registry_context = context
        self._skip_security = skip_security
        return self.run_healing_loop()

    def run_healing_loop(self) -> RepairResult:
        """
        Iterates through validation and security checks, repairing on failure.

        Returns:
            RepairResult evaluating to True on success and exposing diagnostic properties.
        """
        errors_resolved: list[str] = []
        last_error: str = ""
        for attempt in range(1, self._max_attempts + 1):
            log.info("Self-healing attempt %d / %d", attempt, self._max_attempts)
            errors = self._collect_errors()

            if not errors:
                log.info("All validation and security checks PASSED.")
                return RepairResult(success=True, attempts_used=attempt, errors_resolved=errors_resolved)

            last_error = errors
            errors_resolved.append(f"Attempt {attempt}: {errors[:200]}")
            log.warning("Errors detected:\n%s", errors)
            log.info("Sending ALL .tf files + registry context to RepairAgent (Gemini)...")
            self._apply_patch(errors)

        log.error("Max repair attempts (%d) exhausted. Manual review required.", self._max_attempts)
        return RepairResult(
            success=False,
            attempts_used=self._max_attempts,
            errors_resolved=errors_resolved,
            final_error=last_error,
        )

    # ─── Internal pipeline ───────────────────────────────────────────────────

    def _collect_errors(self) -> str:
        """
        Runs each check in sequence; returns a combined error string,
        or empty string if everything passes.
        """
        all_errors: list[str] = []

        # 1. terraform init — gate: must pass before anything else
        ok, out = self._runner.init()
        if not ok:
            return f"[terraform init]\n{out}"

        # 2. terraform fmt (best-effort auto-format, non-fatal)
        self._runner.fmt()

        # 3. terraform validate (syntax/semantic gate - fail early if invalid HCL)
        ok, out = self._runner.validate()
        if not ok:
            return f"[terraform validate]\n{out}"

        # 4. tflint
        ok, out = self._runner.tflint()
        if not ok:
            all_errors.append(f"[tflint]\n{out}")

        if not self._skip_security:
            # 5. checkov (directory scan — catches issues in ALL .tf files)
            ok, out = self._runner.checkov()
            if not ok:
                all_errors.append(f"[checkov]\n{out}")

            # 6. tfsec
            ok, out = self._runner.tfsec()
            if not ok:
                all_errors.append(f"[tfsec]\n{out}")

        return "\n\n".join(all_errors)

    def _read_all_tf_files(self) -> dict[str, str]:
        """Reads all four .tf files from disk. Missing files become empty strings."""
        contents = {}
        for key, path in self._tf_files.items():
            if path.exists():
                contents[key] = path.read_text(encoding="utf-8")
            else:
                contents[key] = ""
                log.debug("File not found (skipping): %s", path)
        return contents

    def _apply_patch(self, errors: str) -> None:
        """
        Sends ALL .tf files + registry context + errors to Gemini.
        Writes back whichever files the model changed.
        """
        current_files = self._read_all_tf_files()

        # Build file dump section
        files_section = "\n\n".join(
            f"=== {key.upper().replace('_', '.')} ===\n{content}"
            for key, content in current_files.items()
            if content.strip()
        )

        # Registry context section
        registry_section = (
            f"{self._registry_context}\n\n"
            if self._registry_context
            else "⚠ No registry context available — use best-effort fixes.\n\n"
        )

        prompt = textwrap.dedent(f"""
            {registry_section}

            ─────────────────────────────────────────
            CURRENT TERRAFORM FILES:
            {files_section}

            ─────────────────────────────────────────
            ERRORS TO FIX:
            {errors}

            Fix all errors using ONLY attribute names from the Registry Context.
            Return the corrected files as a JSON object.
            Include ONLY the files you changed.
        """).strip()

        # 1. Primary dispatch via UnifiedLLMClient (Azure OpenAI / OpenAI / Gemini)
        try:
            log.info("RepairAgent: generating repair via %s (%s)", self.llm.provider, self.llm.model)
            patched_files = self.llm.generate_json(
                system_prompt=_REPAIR_SYSTEM_PROMPT,
                user_prompt=prompt,
                temperature=0.05,
            )
            if any(k in patched_files for k in self._tf_files):
                self._write_patched_files(patched_files)
                return
        except Exception as exc:
            if self.llm.provider == "azure_openai" or not settings.GEMINI_API_KEY:
                log.error("Azure OpenAI repair failed: %s", exc)
                raise
            log.warning("Primary LLM repair failed in RepairAgent (%s). Attempting Gemini fallback rotation...", exc)

        # 2. Gemini fallback loop only if Gemini API key exists
        _FALLBACK_MODELS = [
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-3.7-flash",
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
        ]
        models_to_try = list(dict.fromkeys(_FALLBACK_MODELS))

        response = None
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
                        log.info("RepairAgent: generating repair with fallback model '%s' (attempt %d/2)", model_cand, attempt + 1)
                        response = gemini_client.models.generate_content(
                            model=model_cand,
                            contents=prompt,
                            config=genai_types.GenerateContentConfig(
                                system_instruction=_REPAIR_SYSTEM_PROMPT,
                                response_mime_type="application/json",
                                response_schema=_TF_REPAIR_SCHEMA,
                                temperature=0.05,
                            ),
                        )
                        break
                    except Exception as exc:
                        last_exc = exc
                        log.warning("Fallback model '%s' hit error (%s). Trying next...", model_cand, exc)
                        break
                if response is not None:
                    break

        if response is None:
            raise RuntimeError(f"Repair call failed across all providers: {last_exc}") from last_exc

        raw = response.text.strip()
        try:
            patched_files = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Repair agent returned invalid JSON patch: {exc}") from exc

        # Detect empty response object
        if not any(k in patched_files for k in self._tf_files):
            raise ValueError(
                "Repair agent returned an empty patch ({}) — no files were provided. "
                "This repair attempt is invalid."
            )

        self._write_patched_files(patched_files)

    def _write_patched_files(self, patched_files: dict[str, Any]) -> list[str]:
        """Writes patched contents to disk and returns list of changed file names."""
        written: list[str] = []
        for key, path in self._tf_files.items():
            if key in patched_files and patched_files[key]:
                new_content = str(patched_files[key])
                clean_content = new_content.strip()
                # Strip accidental leading and trailing markdown fences only
                if clean_content.startswith("```"):
                    lines = clean_content.splitlines()
                    if lines and lines[0].startswith("```"):
                        lines = lines[1:]
                    if lines and lines[-1].startswith("```"):
                        lines = lines[:-1]
                    new_content = "\n".join(lines)

                new_content = self._sanitize_hcl(new_content)
                path.write_text(new_content, encoding="utf-8")
                written.append(path.name)
                log.info("Patched %s (%d bytes)", path.name, len(new_content))

        # If patched main.tf contains locals, clean up any conflicting locals.tf
        main_tf_path = self._output_dir / "main.tf"
        locals_tf_path = self._output_dir / "locals.tf"
        if main_tf_path.exists() and locals_tf_path.exists():
            main_text = main_tf_path.read_text(encoding="utf-8")
            if "locals {" in main_text or "common_tags" in main_text or "mandatory_tags" in main_text:
                locals_tf_path.unlink(missing_ok=True)
                log.info("Cleaned up conflicting locals.tf because main.tf defines its own locals.")

        if written:
            log.info("Repair applied to: %s", ", ".join(written))
        else:
            log.warning("Repair agent returned empty patch — no files updated")
        return written

    @staticmethod
    def _sanitize_hcl(content: str) -> str:
        """Expands single-line block definitions, strips invalid provider arguments, and fixes HCL syntax."""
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
            clean = re.sub(r'^\s*key_name\s*=.*$\n?', '', body, flags=re.MULTILINE)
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
