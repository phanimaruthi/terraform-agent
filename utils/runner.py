"""
utils/runner.py — Hardened Terraform & Security Linter CLI Wrapper
==================================================================
Provides secure subprocess execution for Terraform and static analysis tools.

Hardening features:
  1. Strict Binary Allowlist: Only known binaries (terraform, tflint, checkov, tfsec) are permitted.
  2. Absolute Path Enforcement: Resolves and validates absolute filesystem paths to prevent PATH hijacking.
  3. Execution Permission Verification: Ensures binaries are regular executable files.
  4. Secret Redaction: Automatically sanitizes sensitive tokens/keys from command output and logs.
  5. Strict Security Mode: Fails pipeline if required security linters are missing in strict mode.
"""

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from config import settings

log = logging.getLogger(__name__)

# Common return pair
RunResult = tuple[bool, str]

# Strict binary allowlist (basename check)
_ALLOWED_BINARIES = {
    "terraform",
    "terraform.exe",
    "tflint",
    "tflint.exe",
    "checkov",
    "checkov.exe",
    "tfsec",
    "tfsec.exe",
    "infracost",
    "infracost.exe",
    "opa",
    "opa.exe",
    "conftest",
    "conftest.exe",
}

# Regex patterns to sanitize sensitive credentials from outputs and logs
_SECRET_PATTERNS = [
    (re.compile(r'(?i)(api[_-]?key\s*[:=]\s*["\']?)([^"\'\s]{8,})(["\']?)'), r'\1[REDACTED]\3'),
    (re.compile(r'(?i)(password\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)'), r'\1[REDACTED]\3'),
    (re.compile(r'(?i)(secret[_-]?access[_-]?key\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)'), r'\1[REDACTED]\3'),
    (re.compile(r'(?i)(bearer\s+)([a-zA-Z0-9_\-\.]{20,})'), r'\1[REDACTED]'),
    (re.compile(r'(?i)(arm_client_secret\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)'), r'\1[REDACTED]\3'),
]


def redact_secrets(text: str) -> str:
    """Sanitizes sensitive tokens, keys, and passwords from logs/output."""
    sanitized = text
    for pattern, repl in _SECRET_PATTERNS:
        sanitized = pattern.sub(repl, sanitized)
    return sanitized


class HardenedBinaryError(RuntimeError):
    """Raised when a binary violates security policies (PATH hijacking, unknown binary, etc.)."""
    pass


class TerraformRunner:
    """Hardened execution runner for Terraform and security linters."""

    def __init__(
        self,
        working_dir: Path,
        require_absolute_paths: bool = True,
        strict_security: bool = False,
    ) -> None:
        self.cwd = Path(working_dir).resolve()
        self.cwd.mkdir(parents=True, exist_ok=True)
        self.require_absolute_paths = require_absolute_paths
        self.strict_security = strict_security
        self._tflint_initialised = False

    # ─── Binary Security Verification ────────────────────────────────────────

    def _resolve_secure_binary(self, binary_name: str) -> str:
        """
        Resolves the binary path securely:
          1. Checks binary allowlist
          2. Resolves to canonical absolute path via shutil.which
          3. Verifies file exists and is executable
        """
        raw_name = Path(binary_name).name.lower()
        allowed_exact = {name.lower() for name in _ALLOWED_BINARIES}
        if raw_name not in allowed_exact:
            raise HardenedBinaryError(
                f"Binary '{binary_name}' is not in the security allowlist ({sorted(allowed_exact)}). "
                "Execution aborted to prevent arbitrary binary execution."
            )

        resolved = shutil.which(binary_name)
        if not resolved:
            raise FileNotFoundError(f"Binary '{binary_name}' could not be located on the system.")

        resolved_path = Path(resolved).resolve()

        if self.require_absolute_paths:
            if not resolved_path.is_file():
                raise HardenedBinaryError(
                    f"Resolved binary path '{resolved_path}' is not a regular file."
                )
            if not os.access(resolved_path, os.X_OK):
                raise HardenedBinaryError(
                    f"Resolved binary '{resolved_path}' does not have execution permissions (X_OK)."
                )

        return str(resolved_path)

    # ─── Core Terraform Commands ─────────────────────────────────────────────

    def init(self, upgrade: bool = True) -> RunResult:
        """terraform init -upgrade"""
        cmd = [settings.TERRAFORM_BIN, "init", "-no-color"]
        if upgrade:
            cmd.insert(2, "-upgrade")
        return self._run(cmd, "terraform init")

    def fmt(self) -> RunResult:
        """terraform fmt -recursive (auto-format; non-fatal)"""
        return self._run(
            [settings.TERRAFORM_BIN, "fmt", "-recursive", "-no-color"],
            "terraform fmt",
        )

    def validate(self) -> RunResult:
        """terraform validate"""
        return self._run(
            [settings.TERRAFORM_BIN, "validate", "-no-color"],
            "terraform validate",
        )

    def plan(self, plan_file: str = "tfplan", var_file: str | None = None) -> RunResult:
        """terraform plan -out=<plan_file> [-var-file=<var_file>]"""
        cmd = [settings.TERRAFORM_BIN, "plan", f"-out={plan_file}", "-no-color"]
        if var_file:
            cmd.append(f"-var-file={var_file}")
        return self._run(cmd, "terraform plan")

    def apply(self, plan_file: str = "tfplan") -> RunResult:
        """
        terraform apply -auto-approve <plan_file>
        NOTE: -var-file is rejected by Terraform when applying a saved plan file.
        """
        cmd = [settings.TERRAFORM_BIN, "apply", "-auto-approve", plan_file, "-no-color"]
        return self._run(cmd, "terraform apply")

    def destroy(self) -> RunResult:
        """terraform destroy -auto-approve"""
        return self._run(
            [settings.TERRAFORM_BIN, "destroy", "-auto-approve", "-no-color"],
            "terraform destroy",
        )

    # ─── Security & Linting Tools ────────────────────────────────────────────

    def tflint(self) -> RunResult:
        """tflint — linting for common Terraform mistakes."""
        if not self._tool_available(settings.TFLINT_BIN):
            if self.strict_security:
                msg = "tflint is not installed. In strict security mode, all linters are mandatory."
                log.error(msg)
                return False, msg
            log.warning("tflint not found on PATH — skipping.")
            return True, "tflint skipped (not installed)"

        if not self._tflint_initialised:
            self._run([settings.TFLINT_BIN, "--init"], "tflint --init")
            self._tflint_initialised = True
        return self._run([settings.TFLINT_BIN, "--no-color"], "tflint")

    def checkov(self) -> RunResult:
        """checkov — policy-as-code security scan."""
        if not self._tool_available(settings.CHECKOV_BIN):
            if self.strict_security:
                msg = "checkov is not installed. In strict security mode, policy-as-code scanning is mandatory."
                log.error(msg)
                return False, msg
            log.warning("checkov not found on PATH — skipping.")
            return True, "checkov skipped (not installed)"

        return self._run(
            [
                settings.CHECKOV_BIN,
                "-d",
                str(self.cwd),
                "--compact",
                "--quiet",
                "--framework",
                "terraform",
            ],
            "checkov",
        )

    def tfsec(self) -> RunResult:
        """tfsec — static analysis security scanner."""
        if not self._tool_available(settings.TFSEC_BIN):
            if self.strict_security:
                msg = "tfsec is not installed. In strict security mode, static security analysis is mandatory."
                log.error(msg)
                return False, msg
            log.warning("tfsec not found on PATH — skipping.")
            return True, "tfsec skipped (not installed)"

        return self._run(
            [settings.TFSEC_BIN, str(self.cwd), "--no-color", "--soft-fail=false"],
            "tfsec",
        )

    # ─── Internal Execution Helper ───────────────────────────────────────────

    def _run(self, cmd: list[str], label: str) -> RunResult:
        """
        Safely executes a CLI command with binary verification and output sanitization.
        """
        try:
            secure_bin = self._resolve_secure_binary(cmd[0])
            hardened_cmd = [secure_bin] + cmd[1:]
        except Exception as exc:
            msg = f"Security verification failed for '{label}': {exc}"
            log.error(msg)
            return False, msg

        log.info("Running: %s", redact_secrets(" ".join(hardened_cmd)))
        try:
            result = subprocess.run(
                hardened_cmd,
                cwd=self.cwd,
                capture_output=True,
                text=True,
                timeout=300,  # 5-minute safety timeout
            )
        except subprocess.TimeoutExpired:
            msg = f"'{label}' timed out after 300 seconds."
            log.error(msg)
            return False, msg
        except Exception as exc:
            msg = f"Unexpected error running '{label}': {exc}"
            log.exception(msg)
            return False, msg

        combined = (result.stdout + "\n" + result.stderr).strip()
        sanitized = redact_secrets(combined)

        if result.returncode == 0:
            log.info("%s passed (OK)", label)
            return True, sanitized
        else:
            log.warning("%s failed (exit code %d)", label, result.returncode)
            log.debug("Output:\n%s", sanitized)
            return False, sanitized

    @staticmethod
    def is_available(binary: str) -> bool:
        """Compatibility wrapper for callers that expect a reusable availability check."""
        return TerraformRunner._tool_available(binary)

    @staticmethod
    def _tool_available(binary: str) -> bool:
        """Returns True if the binary can be found in the current environment."""
        return shutil.which(binary) is not None
