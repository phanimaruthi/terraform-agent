# AI Terraform Provisioning Agent — Architecture & Mentor Walkthrough Guide

An end-to-end technical reference and presentation guide designed for **beginners, developers, and mentor reviews**.

---

## 🌟 1. Executive Summary

Traditional Infrastructure-as-Code (IaC) development requires DevOps engineers to manually write hundreds of lines of Terraform code, look up provider schema attributes, wire complex CIDRs, and configure security rules. 

While general LLMs can write code snippets, **they frequently hallucinate deprecated arguments, create security loopholes (open SSH/DB ports), or miss critical architectural dependencies.**

The **AI Terraform Provisioning Agent** solves this through a **6-stage closed-loop autonomous system** that:
1. Ingests any visual or written format (**Images, PDFs, Excel sheets, Prompts**).
2. Grounds code generation with **live provider schemas from `registry.terraform.io` (RAG)**.
3. Automatically self-heals syntax and compilation errors via a **closed-loop feedback cycle**.
4. Enforces a **zero-risk static security guard** before any planning.
5. Calculates an objective **Architecture Fidelity Score (0–100%)**.

---

## 🔄 2. End-to-End Activity Diagram

The flowchart below shows how user inputs flow through the multi-agent pipeline:

```mermaid
flowchart TD
    Start([User Provides Input]) --> InputType{Input Modality}
    
    InputType -->|Architecture Diagram| LoadImg[UniversalInputLoader: Ingest Image]
    InputType -->|PDF Architecture Spec| LoadPDF[UniversalInputLoader: Extract PDF Text]
    InputType -->|Excel / CSV Inventory| LoadSheet[UniversalInputLoader: Parse Tables]
    InputType -->|Natural Language Prompt| LoadPrompt[UniversalInputLoader: Ingest Prompt]
    
    LoadImg --> P1[Phase 1: Universal Multimodal Extraction<br/>Gemini / Azure OpenAI / OpenAI]
    LoadPDF --> P1
    LoadSheet --> P1
    LoadPrompt --> P1
    
    P1 --> InjectDefaults[Inject Missing Production Defaults<br/>CIDRs, Subnets, SKUs, Tags]
    InjectDefaults --> SpecJSON[Structured Architecture JSON]
    
    SpecJSON --> P1_3[Phase 1.3: Spec Extraction & Pydantic Validation<br/>InfraSpec with CIDR & Port Checks]
    P1_3 --> P1_5[Phase 1.5: Registry Grounding RAG<br/>registry.terraform.io + CIS Security KB]
    P1_5 --> PullSchema{Schema in SQLite Cache?}
    PullSchema -->|Yes| FastContext[Load Attribute Schema from Cache]
    PullSchema -->|No| FetchReg[Fetch Schema from Registry API & Store]
    FetchReg --> FastContext
    FastContext --> GroundedContext[Schema Context String]
    
    GroundedContext --> P1_8[Phase 1.8: Pre-Generation Review Gate<br/>Gap Analysis & Assumptions Review]
    P1_8 --> P2[Phase 2: IaC Generation<br/>IaCAgent Grounded Synthesis]
    SpecJSON --> P2
    
    P2 --> WriteFiles[Write providers.tf, variables.tf,<br/>main.tf, outputs.tf]
    WriteFiles --> P3[Phase 3: Validation & Self-Healing Loop]
    
    P3 --> InitCmd[terraform init -upgrade]
    InitCmd --> InitCheck{init Passed?}
    InitCheck -->|No| RepairInit[Phase 3: RepairAgent Gemini Patch]
    RepairInit --> P3
    
    InitCheck -->|Yes| FmtCmd[terraform fmt]
    FmtCmd --> ValidateCmd[terraform validate]
    ValidateCmd --> ValCheck{validate Passed?}
    ValCheck -->|No| RepairVal[Phase 3: RepairAgent Gemini Patch]
    RepairVal --> P3
    
    ValCheck -->|Yes| P3_5[Phase 3.5: Static Policy Guard]
    P3_5 --> ScanPolicies{Open Ports 22/5432 or Wildcard IAM?}
    ScanPolicies -->|Violations Found| PolicyHalt[Risk Score > 0: Abort / Re-patch]
    ScanPolicies -->|Zero Violations| P3_7[Phase 3.7: Architecture Reconciler]
    
    P3_7 --> CalcScore[Compute Fidelity Score across 8 Dimensions]
    CalcScore --> CheckScore{Fidelity Score >= 85%?}
    CheckScore -->|Approved| OutputWorkspace[Ready for Plan / Human Review]
    CheckScore -->|Warn / Gap| GapReport[Highlight Missing Resources & Gaps]
    GapReport --> OutputWorkspace
    
    OutputWorkspace --> ExecMode{Execution Mode}
    ExecMode -->|--validate-only| FinishVal([$0 Billing: Complete])
    ExecMode -->|--dry-run| PlanOnly[terraform plan -out=tfplan]
    ExecMode -->|--allow-apply| ApprovalGate{Human Approval: Proceed?}
    ApprovalGate -->|Yes| TerraformApply[terraform apply -auto-approve]
    ApprovalGate -->|No| CancelApply([Deployment Aborted])
```

---

## ⚡ 3. System Architecture & Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    actor User as User / DevOps Engineer
    participant UI as Web UI / CLI
    participant Vision as VisionAgent (Gemini 3.5/3.6)
    participant Reg as Registry Grounding (RAG)
    participant IaC as IaCAgent (Gemini 3.5/3.6)
    participant Runner as Terraform CLI Runner
    participant Repair as RepairAgent (Self-Healing)
    participant Guard as Static Policy Guard
    participant Reconcile as Architecture Reconciler

    User->>UI: Upload Diagram / Sheet / Prompt
    UI->>Vision: Send input + Target Cloud (AWS/Azure/GCP)
    Vision-->>UI: Structured Architecture JSON (37+ resources)
    
    UI->>Reg: Query resource schemas (aws_vpc, aws_lb, etc.)
    Reg-->>UI: Live Provider HCL2 Schema Constraints (11,000+ chars)
    
    UI->>IaC: Generate Terraform (Spec JSON + Registry Context)
    IaC-->>UI: Generated main.tf, variables.tf, providers.tf, outputs.tf
    
    UI->>Runner: Execute terraform init -upgrade & validate
    alt Compilation Error Occurs
        Runner-->>Repair: Compiler Error (Line number & context)
        Repair->>IaC: Prompt Repair Patch
        Repair-->>Runner: Apply patched main.tf
        Runner-->>UI: Validation PASSED ✓
    else Clean Pass
        Runner-->>UI: Validation PASSED ✓
    end
    
    UI->>Guard: Scan HCL2 AST for open ports (22, 5432) & secrets
    Guard-->>UI: Security Status: PASSED (Risk Score: 0/0)
    
    UI->>Reconcile: Cross-examine Topology Coverage
    Reconcile-->>UI: Fidelity Report: 90-100% (APPROVED ✓)
    
    UI-->>User: Display Live Stage Status, Code Tabs, Fidelity Score & 1-Click ZIP
```

---

## 📖 4. Beginner's Glossary: What are these terms?

| Term | What it Means in Plain English |
|---|---|
| **Terraform** | An open-source tool that lets you define cloud infrastructure using code files instead of clicking around in cloud web consoles. |
| **HCL2** | *HashiCorp Configuration Language 2* — the declarative syntax used to write Terraform files (`resource "aws_vpc" { ... }`). |
| **RAG (Retrieval-Augmented Generation)** | Giving the AI model a live reference manual (Terraform Registry docs) before it writes code, preventing it from guessing or making up fake argument names. |
| **Self-Healing Loop** | When code fails validation, the system feeds the compiler error back into the AI, which patches the specific broken line automatically without human intervention. |
| **Static Policy Guard** | A pre-flight security scanner that checks your code for dangerous misconfigurations (e.g. exposing port 22 SSH or port 5432 database to `0.0.0.0/0`). |
| **Semantic Fidelity** | Measuring whether the generated code actually represents every single resource, subnet, and routing connection drawn in the architecture diagram. |

---

## 💻 5. "What to Type & What to Check" Cheat Sheet

### Option A: Using the Interactive Web UI (Recommended for Demos)
1. **Start the Server:**
   ```powershell
   python server.py --port 8000
   ```
2. **Open in Browser:** Navigate to `http://localhost:8000`
3. **What to do in the UI:**
   * Drop any diagram image (`diagrams/aws_hub_and_spoke.jpg` or `diagrams/aws_microservices_architecture.jpg`).
   * Select your cloud provider (`AWS`, `Azure`, or `GCP`).
   * Choose **Validate ($0)** mode.
   * Click **Generate & Validate Terraform**.
4. **What to watch live:**
   * Watch the **Live Pipeline Stages** advance through stages 1 to 3.7.
   * View the **Architecture Fidelity Score** and **Resource Coverage Checklist**.
   * Inspect the generated code across tabs (`main.tf`, `variables.tf`, `providers.tf`, `outputs.tf`).
   * Click **Download ZIP** to save the complete project.

---

### Option B: Using the Command Line Interface (CLI)

#### 1. AWS Hub and Spoke Architecture Diagram:
```powershell
python main.py --diagram diagrams\aws_hub_and_spoke.jpg --cloud aws --validate-only
```

#### 2. Azure Virtual WAN Multi-Hub Architecture Diagram:
```powershell
python main.py --input diagrams\azure_vwan_multi_hub.png --cloud azure --validate-only
```

#### 3. AWS Microservices Architecture Diagram:
```powershell
python main.py --diagram diagrams\aws_microservices_architecture.jpg --cloud aws --validate-only
```

#### 4. CSV / Excel Resource Inventory:
```powershell
python main.py --input data\hybrid_inventory.csv --cloud aws --validate-only
```

#### 5. Natural Language Prompt:
```powershell
python main.py --prompt "Create an AWS 3-tier production architecture with VPC, ALB, 2 EC2 instances, Multi-AZ Postgres RDS, and strict security groups in us-east-1" --cloud aws --validate-only
```

---

## 🔍 6. What Files to Inspect & What to Look For

After running any generation, check the [`terraform_workspace/`](file:///C:/Users/parim/.gemini/antigravity/scratch/ai-terraform-agent/terraform_workspace) folder:

| File | What to Inspect |
|---|---|
| [`main.tf`](file:///C:/Users/parim/.gemini/antigravity/scratch/ai-terraform-agent/terraform_workspace/main.tf) | Check resource definitions, multi-AZ subnets, security group ingress rules, load balancer listeners, and RDS database subnet groups. |
| [`variables.tf`](file:///C:/Users/parim/.gemini/antigravity/scratch/ai-terraform-agent/terraform_workspace/variables.tf) | Verify parameterized CIDR blocks, regions (`us-east-1`, `eastus`), and resource tags. |
| [`providers.tf`](file:///C:/Users/parim/.gemini/antigravity/scratch/ai-terraform-agent/terraform_workspace/providers.tf) | Verify official provider constraints (`hashicorp/aws ~> 6.60.0`, `hashicorp/azurerm ~> 5.1.0`). |
| [`outputs.tf`](file:///C:/Users/parim/.gemini/antigravity/scratch/ai-terraform-agent/terraform_workspace/outputs.tf) | Verify exported VPC IDs, ALB DNS names, and database connection endpoints. |

---

## 🎙️ 7. Mentor Presentation Script (Walkthrough)

When presenting this project to your mentor or colleagues, follow this simple 3-step script:

### Step 1: The Problem (30 seconds)
> *"Writing Terraform by hand is time-consuming and error-prone. While standard LLMs can generate basic code, they frequently make up invalid parameters, expose database ports to the internet, and require hours of manual debugging."*

### Step 2: Our Solution (1 minute)
> *"We built an autonomous, production-hardened AI Terraform Provisioning Agent. It takes diagrams, spreadsheets, PDFs, or prompts and grounds the AI with official Terraform Registry schemas so it never invents fake attributes. If Terraform finds a compilation error, our Autonomous Self-Healing agent catches the exact compiler line number and patches the code in real time."*

### Step 3: The Live Demo (2 minutes)
> 1. Show `http://localhost:8000` or run `python main.py --diagram diagrams\aws_hub_and_spoke.jpg --cloud aws --validate-only`.
> 2. Point out **Phase 1.5 Registry Grounding** fetching 11,000+ chars of official schema.
> 3. Show **Phase 3 Validation & Self-Healing** passing `terraform validate`.
> 4. Point out **Phase 3.5 Policy Guard** enforcing zero open sensitive ports (Risk Score: 0/0).
> 5. Highlight the **Phase 3.7 Architecture Fidelity Report** achieving a **90–100% coverage score**.
