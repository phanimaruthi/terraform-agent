# AI Terraform Provisioning Agent (Production-Hardened)

An autonomous AI pipeline that ingests **Cloud Architecture Diagrams, PDF Specifications, Excel/CSV Spreadsheets, or Natural Language Prompts** and produces **validated, grounded, production-grade Terraform code** with automated self-healing and static policy security gates.

```
Architecture Diagram / PDF / Excel / YAML / Prompt
                   │
                   ▼
┌───────────────────────────────────────────────┐
│   Phase 1: Universal Multimodal Extraction    │  Gemini / Azure OpenAI / OpenAI
│   input_loader.py & vision_agent.py           │  → Ingests images, PDFs (pdfplumber),
└──────────────────────┬────────────────────────┘    Excel (pandas), YAML/HCL, prompts
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 1.3: Spec Extraction & Validation     │  Pydantic v2 InfraSpec
│   spec_extractor.py & infra_spec.py           │  → Strict CIDR & port validation
└──────────────────────┬────────────────────────┘  → Image confidence-warning gate
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 1.5: Live Registry Grounding (RAG)    │  registry.terraform.io + CIS KB
│   context_builder.py & security_rag.py        │  → Fetches official provider schemas
└──────────────────────┬────────────────────────┘  → Injects CIS/Checkov security rules
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 1.8: Pre-Generation Review Gate       │  Assumptions & Gap Analyzer
│   gap_analyzer.py                             │  → Consolidates duplicates & defaults
└──────────────────────┬────────────────────────┘
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 2: Terraform Generation (IaC Agent)   │  Grounding Context + Architecture Spec
│   iac_agent.py                                │  → providers.tf, variables.tf, main.tf
└──────────────────────┬────────────────────────┘
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 3: Autonomous Validation Loop         │  Self-Healing Engine (5 Attempts)
│   repair_agent.py                             │  • terraform init -upgrade / fmt / validate
└──────────────────────┬────────────────────────┘  • checkov / tfsec / tflint
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 3.5: Static Policy Guard              │  Pre-Plan Security Gate
│   policy_guard.py                             │  • Blocks 0.0.0.0/0 on SSH, DB, RDP
└──────────────────────┬────────────────────────┘  • Blocks wildcard IAM policies & secrets
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 3.6: Pre-Apply Infracost Estimation   │  Financial & Budget Gate
│   cost_estimator.py                           │  • Monthly cost breakdown & budget limit
└──────────────────────┬────────────────────────┘
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 3.7: Architecture Reconciliation Gate │  Fidelity Score (0 - 100%)
│   architecture_reconciler.py                  │  • Verifies VPCs, Subnets, TGW, DB, ALB
└──────────────────────┬────────────────────────┘
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 3.8 & 3.9: CI/CD & Governance Audit   │  Automated Release Artifacts
│   pipeline_generator.py & report_generator.py │  • GitHub Actions / Harness / GitLab CI
└──────────────────────┬────────────────────────┘  • Cryptographic ApprovalToken
                       │
                       ▼
┌───────────────────────────────────────────────┐
│   Phase 4 & 5: Plan & Safe Approval Gate      │  Human-in-the-Loop (HITL)
│   main.py                                     │  • Safe by default (--allow-apply locked)
└───────────────────────────────────────────────┘
```

---

## 🚀 Quick Launch: Interactive Web UI (Recommended)

Start the modern web studio:
```bash
python server.py --port 8000
```
Open **`http://localhost:8000`** in your browser to upload diagrams, view live stage transitions, inspect self-healing logs, review fidelity scores, and download Terraform code with 1 click.

---

## 📚 Deep-Dive Architecture & Mentor Guide

For the complete technical breakdown, Mermaid activity diagrams, and mentor presentation script, see:
👉 **[`ARCHITECTURE_GUIDE.md`](ARCHITECTURE_GUIDE.md)**

---

## 📦 Installation & Setup

```bash
# 1. Clone the repository
git clone <repo-url>
cd ai-terraform-agent

# 2. Create and activate virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set up environment variables
cp .env.example .env
# Edit .env and paste your GEMINI_API_KEY
```

---

## ⚡ Usage Examples

### 1. From an Architecture Diagram Image
```bash
python main.py --diagram diagrams/aws_hub_and_spoke.jpg --cloud aws --validate-only
```

### 2. From an Azure Virtual WAN Multi-Hub Diagram
```bash
python main.py --input diagrams/azure_vwan_multi_hub.png --cloud azure --validate-only
```

### 3. From a Multi-Tab Excel Inventory + Architecture Diagram
```bash
python main.py --diagram diagrams/azure_avnm_hub_spoke.png --spreadsheet demo_enterprise_inventory.xlsx --cloud azure --interactive --validate-only
```

### 4. From a Natural Language Prompt
```bash
python main.py --prompt "Create an AWS 3-tier production architecture with ALB, 2 EC2 instances, Multi-AZ Postgres RDS, and strict security groups in us-east-1" --cloud aws --validate-only
```

---

## ⚙️ CLI Flags Reference

| Flag | Description | Default |
|---|---|---|
| `--diagram`, `--input`, `-d` | Path to image diagram, PDF spec, or vector diagram (.drawio/.svg) | None |
| `--spreadsheet`, `--excel` | Path to supplementary Excel (.xlsx/.xls) or CSV inventory | None |
| `--prompt`, `-p` | Natural language architecture prompt | None |
| `--cloud`, `-c` | Target cloud provider (`aws`, `azure`, `gcp`) | `azure` |
| `--interactive` | Enables interactive Human-in-the-Loop review gates | `False` |
| `--validate-only` | Safe validation mode (generates & validates, $0 billing) | `False` |
| `--dry-run` | Runs `terraform plan` without applying | `False` |
| `--allow-apply` | Unlocks `terraform apply` after human confirmation | `False` |
| `--max-risk-score` | Max allowed security risk score (0 = zero tolerance) | `0` |
| `--output-dir` | Target directory for generated `.tf` files | `terraform_workspace` |

---

## 🧪 Running Unit Tests

```bash
python -m pytest tests/ -v
```
*85 comprehensive unit and integration tests covering input loaders, Pydantic InfraSpec, spec extractors, runners, policy guards, context builders, and repair agent components.*

---

## 🔒 Security Best Practices

* **Zero Hardcoded Secrets:** No API keys or cloud credentials are stored in code or committed to git.
* **Ignored Files:** `.env`, `.terraform/`, `*.tfstate`, `*.tfvars`, `agent.log`, and `.registry_cache/` are gitignored.
* **Safe Subprocess Execution:** All CLI executions use strict allowlists and argument arrays with zero shell injection vectors.

