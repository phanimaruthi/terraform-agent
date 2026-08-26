"""
utils/input_loader.py — Universal Input Ingestion and Normalization Engine.

Supports multi-modal infrastructure definitions from:
1. Diagrams/Images (.png, .jpg, .jpeg, .webp, .gif, .bmp)
2. Architecture Documents & Reports (.pdf) — with table extraction via pdfplumber
3. Resource Inventories & IP Spreadsheets (.xlsx, .xls, .csv) — via pandas dtype=str
4. Text / Markdown Specification files (.txt, .md)
5. Structured Specifications (.yaml, .yml, .json, .tf, .hcl, .toml)
6. Vector Diagrams (.drawio, .xml, .svg)
7. Custom User Prompts & Overrides (--prompt "...")
8. Automatic Production Defaults for any missing parameters.
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Canonical production defaults when not specified by user/diagram/spreadsheet
PRODUCTION_DEFAULTS = {
    "aws": {
        "region": "us-east-1",
        "vpc_cidr": "10.0.0.0/16",
        "subnet_cidrs": ["10.0.1.0/24", "10.0.2.0/24", "10.0.3.0/24"],
        "instance_type": "t3.micro",
        "multi_az": True,
        "environment": "production",
        "tags": {"ManagedBy": "Terraform-Agent", "Environment": "Production"},
    },
    "azure": {
        "location": "eastus",
        "vnet_address_space": ["10.0.0.0/16"],
        "subnet_prefixes": ["10.0.1.0/24", "10.0.2.0/24", "10.0.3.0/24"],
        "vm_size": "Standard_B2s",
        "sku": "Standard",
        "environment": "production",
        "tags": {"ManagedBy": "Terraform-Agent", "Environment": "Production"},
    },
    "gcp": {
        "region": "us-central1",
        "zone": "us-central1-a",
        "network_cidr": "10.0.0.0/16",
        "machine_type": "e2-medium",
        "environment": "production",
        "tags": {"managed_by": "terraform_agent", "environment": "production"},
    },
}


@dataclass
class LoadedInput:
    """Standardized representation of all combined user inputs."""
    primary_file_type: str                  # "image", "pdf", "spreadsheet", "text"
    file_path: Path | None = None
    raw_bytes: bytes | None = None
    mime_type: str = "application/octet-stream"
    extracted_text: str = ""
    table_data: list[dict[str, Any]] = field(default_factory=list)
    sheet_data: list[dict[str, Any]] = field(default_factory=list)
    custom_prompt: str = ""
    cloud_provider: str = "azure"
    injected_defaults: dict[str, Any] = field(default_factory=dict)
    confidence_warning: str = ""


class UniversalInputLoader:
    """Loads, inspects, and normalizes any multi-modal input source."""

    @classmethod
    def load(
        cls,
        input_path: str | Path | None,
        cloud_provider: str = "azure",
        custom_prompt: str = "",
        spreadsheet_path: str | Path | None = None,
    ) -> LoadedInput:
        """
        Main entry point. Dispatches to the appropriate parser based on file extension.
        """
        provider = cloud_provider.lower()
        defaults = PRODUCTION_DEFAULTS.get(provider, PRODUCTION_DEFAULTS["azure"])

        result = LoadedInput(
            primary_file_type="text",
            cloud_provider=provider,
            custom_prompt=custom_prompt.strip() if custom_prompt else "",
            injected_defaults=defaults,
        )

        # 1. Process primary input if provided
        if input_path:
            p = Path(input_path)
            if not p.exists():
                raise FileNotFoundError(f"Input file not found: {p}")

            suffix = p.suffix.lower()
            result.file_path = p

            if suffix in [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"]:
                result.primary_file_type = "image"
                result.raw_bytes = p.read_bytes()
                mime_map = {
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".webp": "image/webp",
                    ".gif": "image/gif",
                    ".bmp": "image/bmp",
                }
                result.mime_type = mime_map.get(suffix, "image/jpeg")
                result.confidence_warning = (
                    "This content was extracted from an image using LLM vision. "
                    "Values (especially CIDRs, IPs, port numbers) MUST be verified by a human before proceeding."
                )
                log.info("UniversalInputLoader: loaded image '%s' (%s)", p.name, result.mime_type)

            elif suffix == ".pdf":
                result.primary_file_type = "pdf"
                result.raw_bytes = p.read_bytes()
                result.mime_type = "application/pdf"
                result.extracted_text = cls._extract_pdf_text(p)
                log.info("UniversalInputLoader: loaded PDF '%s' (%d chars text)", p.name, len(result.extracted_text))

            elif suffix in [".xlsx", ".xls", ".csv"]:
                result.primary_file_type = "spreadsheet"
                result.table_data = cls._extract_spreadsheet_data(p)
                result.extracted_text = cls._format_table_as_markdown(result.table_data, p.name)
                log.info("UniversalInputLoader: loaded spreadsheet '%s' (%d rows)", p.name, len(result.table_data))

            elif suffix in [".drawio", ".xml", ".svg"]:
                result.primary_file_type = "vector_diagram"
                result.extracted_text = cls._extract_vector_diagram(p)
                result.mime_type = "application/xml"
                log.info("UniversalInputLoader: loaded vector diagram '%s' (%d chars text/topology)", p.name, len(result.extracted_text))

            elif suffix in [".txt", ".md", ".json"]:
                result.primary_file_type = "text"
                result.extracted_text = p.read_text(encoding="utf-8", errors="replace")
                result.mime_type = "text/plain"
                log.info("UniversalInputLoader: loaded text document '%s'", p.name)

            elif suffix in [".yaml", ".yml"]:
                result.primary_file_type = "text"
                raw_text = p.read_text(encoding="utf-8", errors="replace")
                result.extracted_text = raw_text
                result.mime_type = "text/yaml"
                # Try to parse as structured YAML
                try:
                    import yaml
                    parsed = yaml.safe_load(raw_text)
                    if isinstance(parsed, dict):
                        result.extracted_text = f"### YAML Specification ({p.name}):\n```yaml\n{raw_text}\n```"
                except Exception:
                    pass
                log.info("UniversalInputLoader: loaded YAML document '%s'", p.name)

            elif suffix in [".tf", ".hcl"]:
                result.primary_file_type = "text"
                result.extracted_text = p.read_text(encoding="utf-8", errors="replace")
                result.mime_type = "text/plain"
                log.info("UniversalInputLoader: loaded HCL/Terraform document '%s'", p.name)

            elif suffix == ".toml":
                result.primary_file_type = "text"
                result.extracted_text = p.read_text(encoding="utf-8", errors="replace")
                result.mime_type = "text/plain"
                log.info("UniversalInputLoader: loaded TOML document '%s'", p.name)

        # 2. Process secondary spreadsheet if supplied via --spreadsheet
        if spreadsheet_path:
            sp = Path(spreadsheet_path)
            if sp.exists():
                extra_table = cls._extract_spreadsheet_data(sp)
                extra_text = cls._format_table_as_markdown(extra_table, sp.name)
                if result.extracted_text:
                    result.extracted_text += "\n\n" + extra_text
                else:
                    result.extracted_text = extra_text
                result.table_data.extend(extra_table)
                log.info("UniversalInputLoader: attached secondary spreadsheet '%s'", sp.name)

        return result

    @classmethod
    def _extract_pdf_text(cls, pdf_path: Path) -> str:
        """Extracts text and tables from all pages in a PDF using pdfplumber."""
        text_chunks = []
        try:
            import pdfplumber
            with pdfplumber.open(str(pdf_path)) as pdf:
                for i, page in enumerate(pdf.pages):
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        text_chunks.append(f"--- [PDF Page {i + 1}] ---\n{page_text}")
                    # Extract tables from each page
                    tables = page.extract_tables()
                    for t_idx, table in enumerate(tables or []):
                        if not table or len(table) < 2:
                            continue
                        headers = [str(h).strip() if h else f"col_{j}" for j, h in enumerate(table[0])]
                        rows_md = []
                        for row in table[1:]:
                            row_vals = [str(v).strip() if v else "" for v in row]
                            rows_md.append("| " + " | ".join(row_vals) + " |")
                        table_md = (
                            f"\n### PDF Table (Page {i + 1}, Table {t_idx + 1}):\n"
                            f"| {' | '.join(headers)} |\n"
                            f"| {' | '.join(['---'] * len(headers))} |\n"
                            + "\n".join(rows_md)
                        )
                        text_chunks.append(table_md)
        except ImportError:
            log.warning("pdfplumber not installed. Falling back to pypdf.")
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(pdf_path))
                for i, page in enumerate(reader.pages):
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        text_chunks.append(f"--- [PDF Page {i + 1}] ---\n{page_text}")
            except Exception as exc:
                log.warning("pypdf extraction failed: %s", exc)
        except Exception as exc:
            log.warning("pdfplumber extraction notice: %s. Falling back to pypdf.", exc)
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(pdf_path))
                for i, page in enumerate(reader.pages):
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        text_chunks.append(f"--- [PDF Page {i + 1}] ---\n{page_text}")
            except Exception as exc2:
                log.warning("pypdf fallback also failed: %s", exc2)
        return "\n\n".join(text_chunks)

    @classmethod
    def _extract_spreadsheet_data(cls, file_path: Path) -> list[dict[str, Any]]:
        """Parses Excel (.xlsx, .xls) or CSV into a list of row dicts using pandas with dtype=str."""
        rows = []
        suffix = file_path.suffix.lower()

        try:
            import pandas as pd
        except ImportError:
            log.warning("pandas not installed. Falling back to basic CSV/openpyxl parsing.")
            return cls._extract_spreadsheet_data_fallback(file_path)

        try:
            if suffix == ".csv":
                df = pd.read_csv(file_path, dtype=str)
                df = df.dropna(how="all").fillna("")
                for _, row in df.iterrows():
                    row_dict = {"sheet": "Sheet1"}
                    for col in df.columns:
                        row_dict[col.strip()] = str(row[col]).strip()
                    rows.append(row_dict)
            elif suffix in [".xlsx", ".xls"]:
                xls = pd.ExcelFile(file_path)
                for sheet_name in xls.sheet_names:
                    df = pd.read_excel(xls, sheet_name=sheet_name, dtype=str)
                    df = df.dropna(how="all").fillna("")
                    for _, row in df.iterrows():
                        row_dict = {"sheet": sheet_name}
                        for col in df.columns:
                            row_dict[col.strip()] = str(row[col]).strip()
                        rows.append(row_dict)
        except Exception as exc:
            log.warning("pandas spreadsheet parse error: %s. Trying fallback.", exc)
            return cls._extract_spreadsheet_data_fallback(file_path)

        return rows

    @classmethod
    def _extract_spreadsheet_data_fallback(cls, file_path: Path) -> list[dict[str, Any]]:
        """Fallback spreadsheet parser using csv/openpyxl when pandas is unavailable."""
        rows = []
        suffix = file_path.suffix.lower()
        if suffix == ".csv":
            try:
                with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        rows.append({k.strip(): v.strip() for k, v in r.items() if k})
            except Exception as exc:
                log.warning("CSV parse error: %s", exc)
        elif suffix in [".xlsx", ".xls"]:
            try:
                import openpyxl
                wb = openpyxl.load_workbook(file_path, data_only=True)
                for sheet_name in wb.sheetnames:
                    sheet = wb[sheet_name]
                    sheet_rows = list(sheet.iter_rows(values_only=True))
                    if not sheet_rows:
                        continue
                    headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(sheet_rows[0])]
                    for r in sheet_rows[1:]:
                        if not any(r):
                            continue
                        row_dict = {"sheet": sheet_name}
                        for h, val in zip(headers, r):
                            row_dict[h] = str(val).strip() if val is not None else ""
                        rows.append(row_dict)
            except Exception as exc:
                log.warning("Excel openpyxl parse error: %s", exc)
        return rows

    @classmethod
    def _format_table_as_markdown(cls, rows: list[dict[str, Any]], filename: str) -> str:
        """Converts structured rows into a clean Markdown table for LLM grounding."""
        if not rows:
            return f"### Spreadsheet Inventory ({filename}): No rows found."

        headers = list(rows[0].keys())
        lines = [
            f"### Resource Inventory Spreadsheet ({filename}):",
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
        for r in rows:
            row_str = " | ".join(str(r.get(h, "")) for h in headers)
            lines.append(f"| {row_str} |")

        return "\n".join(lines)

    @classmethod
    def _extract_vector_diagram(cls, file_path: Path) -> str:
        """Parses DrawIO XML or SVG vector files to extract shapes, labels, and connectors."""
        try:
            import xml.etree.ElementTree as ET
            tree = ET.parse(file_path)
            root = tree.getroot()
            nodes = []
            connectors = []

            for cell in root.iter("mxCell"):
                cid = cell.get("id", "")
                val = cell.get("value", "").strip()
                source = cell.get("source")
                target = cell.get("target")
                style = cell.get("style", "")

                if source and target:
                    connectors.append(f"- Connector (ID: {cid}): from '{source}' to '{target}' [Style: {style}] [Label: '{val}']")
                elif val:
                    nodes.append(f"- Shape/Node (ID: {cid}): '{val}' [Style: {style}]")

            return f"### Vector Diagram Specification ({file_path.name}):\n" + \
                   "**Extracted Nodes & Shapes:**\n" + ("\n".join(nodes) if nodes else "None") + "\n\n" + \
                   "**Extracted Connectors & Edges:**\n" + ("\n".join(connectors) if connectors else "None")
        except Exception as exc:
            log.warning("Vector XML parse error: %s", exc)
            return file_path.read_text(encoding="utf-8", errors="replace")
