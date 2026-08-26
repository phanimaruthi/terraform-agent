"""
config.py — Centralised settings loaded from environment variables.
Never hardcode credentials here. Use a .env file for local development.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env", override=False)
except ImportError:
    pass  # python-dotenv is optional


@dataclass(frozen=True)
class Settings:
    # ── Gemini ─────────────────────────────────────────────────────────────
    GEMINI_API_KEY: str = field(
        default_factory=lambda: os.environ.get("GEMINI_API_KEY", "")
    )
    GEMINI_MODEL: str = field(
        default_factory=lambda: os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
    )

    # ── OpenAI ─────────────────────────────────────────────────────────────
    OPENAI_API_KEY: str = field(
        default_factory=lambda: os.environ.get("OPENAI_API_KEY", "")
    )
    OPENAI_MODEL: str = field(
        default_factory=lambda: os.environ.get("OPENAI_MODEL", "gpt-4o")
    )

    # ── Azure OpenAI ───────────────────────────────────────────────────────
    AZURE_OPENAI_API_KEY: str = field(
        default_factory=lambda: os.environ.get("AZURE_OPENAI_API_KEY", "")
    )
    AZURE_OPENAI_ENDPOINT: str = field(
        default_factory=lambda: os.environ.get("AZURE_OPENAI_ENDPOINT", "")
    )
    AZURE_OPENAI_API_VERSION: str = field(
        default_factory=lambda: os.environ.get("AZURE_OPENAI_API_VERSION", "2024-08-01-preview")
    )
    AZURE_OPENAI_DEPLOYMENT_NAME: str = field(
        default_factory=lambda: os.environ.get("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4o")
    )
    LLM_PROVIDER: str = field(
        default_factory=lambda: os.environ.get(
            "LLM_PROVIDER",
            "azure_openai" if os.environ.get("AZURE_OPENAI_API_KEY") else ("openai" if os.environ.get("OPENAI_API_KEY") else "gemini")
        )
    )

    # ── Terraform ──────────────────────────────────────────────────────────
    TERRAFORM_BIN: str = field(
        default_factory=lambda: os.environ.get("TERRAFORM_BIN", "terraform")
    )
    CHECKOV_BIN: str = field(
        default_factory=lambda: os.environ.get("CHECKOV_BIN", "checkov")
    )
    TFLINT_BIN: str = field(
        default_factory=lambda: os.environ.get("TFLINT_BIN", "tflint")
    )
    TFSEC_BIN: str = field(
        default_factory=lambda: os.environ.get("TFSEC_BIN", "tfsec")
    )

    # ── RAG & Registry Grounding ───────────────────────────────────────────
    ENABLE_RAG: bool = field(
        default_factory=lambda: os.environ.get("ENABLE_RAG", "true").lower() in ("true", "1", "yes")
    )
    ENABLE_SECURITY_KB: bool = field(
        default_factory=lambda: os.environ.get("ENABLE_SECURITY_KB", "true").lower() in ("true", "1", "yes")
    )
    REGISTRY_API_BASE_URL: str = field(
        default_factory=lambda: os.environ.get("REGISTRY_API_BASE_URL", "https://registry.terraform.io/v1/providers")
    )
    RAG_CACHE_TTL_DAYS: int = field(
        default_factory=lambda: int(os.environ.get("RAG_CACHE_TTL_DAYS", "7"))
    )

    def validate(self) -> None:
        if not self.GEMINI_API_KEY and not self.OPENAI_API_KEY and not self.AZURE_OPENAI_API_KEY:
            raise EnvironmentError(
                "No LLM API key detected. Please set GEMINI_API_KEY, OPENAI_API_KEY, "
                "or AZURE_OPENAI_API_KEY in your .env file."
            )


settings = Settings()
