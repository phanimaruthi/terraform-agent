"""
server.py — Interactive Full-Stack Web Backend Server for AI Terraform Agent
=============================================================================
Provides REST and Server-Sent Events (SSE) streaming APIs for the Web UI.
"""

import asyncio
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, Optional

# Ensure UTF-8 output on Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from agents.vision_agent import VisionAgent
from agents.iac_agent import IaCAgent
from agents.repair_agent import RepairAgent
from utils.input_loader import UniversalInputLoader
from utils.runner import TerraformRunner
from utils.context_builder import ContextBuilder
from utils.architecture_reconciler import ArchitectureReconciler
from utils.report_generator import DocumentationReportGenerator
from utils.governance import GovernanceAuthority
from utils.git_ops import GitOpsManager
from utils.gap_analyzer import ArchitectureGapAnalyzer
from utils.cost_estimator import InfracostEstimator
from utils.pipeline_generator import PipelineGenerator
from utils.policy_guard import PolicyGuard
from utils.spec_extractor import extract_and_validate
from config import settings

# ─── App & Logging Setup ──────────────────────────────────────────────────────
app = FastAPI(title="AI Terraform Provisioning Agent API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).parent / "frontend"
WORKSPACE_DIR = Path(__file__).parent / "terraform_workspace"
UPLOADS_DIR = Path(__file__).parent / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)
WORKSPACE_DIR.mkdir(exist_ok=True)

# In-memory Task Event Hub for Real-Time Streaming
task_events: Dict[str, list[dict[str, Any]]] = {}
task_status: Dict[str, dict[str, Any]] = {}
task_queues: Dict[str, asyncio.Queue] = {}


class SSELogHandler(logging.Handler):
    """Custom logging handler to broadcast agent logs to active SSE streams."""
    def __init__(self, task_id: str, loop: asyncio.AbstractEventLoop):
        super().__init__()
        self.task_id = task_id
        self.loop = loop

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            event = {
                "type": "log",
                "level": record.levelname,
                "logger": record.name,
                "message": msg,
            }
            if self.task_id in task_queues:
                self.loop.call_soon_threadsafe(
                    task_queues[self.task_id].put_nowait, event
                )
        except Exception:
            pass


def emit_event(task_id: str, event_type: str, data: dict[str, Any], loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
    """Helper to emit a structured event into the task queue."""
    event = {"type": event_type, "data": data}
    if task_id not in task_events:
        task_events[task_id] = []
    task_events[task_id].append(event)

    if task_id in task_queues:
        if loop and loop.is_running():
            loop.call_soon_threadsafe(task_queues[task_id].put_nowait, event)
        else:
            try:
                task_queues[task_id].put_nowait(event)
            except Exception:
                pass


# ─── Core Pipeline Worker ─────────────────────────────────────────────────────
def run_agent_pipeline_sync(
    task_id: str,
    input_path: Optional[Path],
    prompt: Optional[str],
    cloud_provider: str,
    exec_mode: str,
    api_key_override: Optional[str],
    loop: asyncio.AbstractEventLoop,
    spreadsheet_path: Optional[Path] = None,
    email: Optional[str] = None,
) -> None:
    """Executes the complete 10-stage pipeline in a background thread."""
    task_status[task_id] = {"status": "running", "error": None}
    if email:
        logging.getLogger("server").info("Pipeline task %s configured with alert email: %s", task_id, email)
    api_key = api_key_override.strip() if api_key_override else (
        settings.AZURE_OPENAI_API_KEY or settings.OPENAI_API_KEY or settings.GEMINI_API_KEY
    )
    active_model = (
        settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY
        else (settings.OPENAI_MODEL if settings.OPENAI_API_KEY else settings.GEMINI_MODEL)
    )

    if not api_key:
        err = "No LLM API key configured. Please configure an Azure OpenAI, OpenAI, or Gemini API key in the UI Settings or .env file."
        emit_event(task_id, "error", {"message": err}, loop)
        task_status[task_id] = {"status": "failed", "error": err}
        return

    # Attach thread-safe log listener
    logger = logging.getLogger()
    sse_handler = SSELogHandler(task_id, loop)
    sse_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s — %(message)s"))
    logger.addHandler(sse_handler)

    try:
        # ─── Stage 1: Multimodal Extraction ────────────────────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 1,
            "name": "Multimodal Extraction",
            "status": "running",
            "desc": "Ingesting architecture diagram and spreadsheet configuration..."
        }, loop)

        vision = VisionAgent(api_key=api_key, model=active_model)
        arch_spec = vision.extract_architecture(
            input_source=input_path,
            cloud_provider=cloud_provider,
            custom_prompt=prompt,
            spreadsheet_path=spreadsheet_path,
        )

        resources_count = len(arch_spec.get("resources", []))
        topology_type = arch_spec.get("topology_type", "custom")
        provider_name = arch_spec.get("cloud_provider", cloud_provider).lower()

        emit_event(task_id, "stage_change", {
            "stage": 1,
            "name": "Multimodal Extraction",
            "status": "completed",
            "resources_count": resources_count,
            "topology": topology_type,
            "provider": provider_name,
            "spec": arch_spec,
        }, loop)

        # ─── Stage 1.3: Structured Spec Extraction & Pydantic Validation ────────
        emit_event(task_id, "stage_change", {
            "stage": 1.3,
            "name": "Spec Extraction & Validation",
            "status": "running",
            "desc": "Validating CIDRs, ports, and topologies with Pydantic InfraSpec..."
        }, loop)

        infra_spec = extract_and_validate(
            arch_spec,
            cloud_provider=cloud_provider,
            is_image_input=bool(input_path),
        )

        # Tier categorization for interactive UI review
        raw_resources = arch_spec.get("resources", [])
        tiers_map: dict[str, list[dict]] = {}
        for r in raw_resources:
            t = (r.get("tier") or "general").lower()
            tiers_map.setdefault(t, []).append({
                "id": r.get("id", ""),
                "name": r.get("name", ""),
                "type": r.get("type", ""),
                "tier": t,
                "attributes": r.get("attributes", {}),
            })

        emit_event(task_id, "spec_extraction", {
            "summary": infra_spec.summary(),
            "confidence": infra_spec.extraction_confidence,
            "resource_count": infra_spec.resource_count(),
            "notes": infra_spec.extraction_notes,
            "resources": raw_resources,
            "tiers": tiers_map,
            "topology": topology_type,
            "traffic_flows": arch_spec.get("traffic_flows", []),
            "description": arch_spec.get("description", ""),
        }, loop)

        emit_event(task_id, "stage_change", {
            "stage": 1.3,
            "name": "Spec Extraction & Validation",
            "status": "completed",
            "resource_count": infra_spec.resource_count(),
            "confidence": infra_spec.extraction_confidence,
            "tiers_count": len(tiers_map),
        }, loop)

        # ─── Stage 1.5: Registry Grounding (RAG) ───────────────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 1.5,
            "name": "Registry Grounding (RAG)",
            "status": "running",
            "desc": "Fetching official provider schema and CIS compliance rules..."
        }, loop)

        builder = ContextBuilder(cache_dir=Path(".registry_cache"))
        context = builder.build(arch_spec, cloud_provider=cloud_provider)
        provider_version = getattr(builder, "provider_version", "latest") or "latest"

        emit_event(task_id, "stage_change", {
            "stage": 1.5,
            "name": "Registry Grounding (RAG)",
            "status": "completed",
            "context_chars": len(context),
            "version": provider_version,
        }, loop)

        # ─── Stage 1.8: Pre-Generation Architecture Review Gate ───────────────
        emit_event(task_id, "stage_change", {
            "stage": 1.8,
            "name": "Pre-Generation Review Gate",
            "status": "running",
            "desc": "Analyzing gaps, consolidating duplicates, and validating defaults..."
        }, loop)

        gap_analyzer = ArchitectureGapAnalyzer()
        review_card = gap_analyzer.analyze(arch_spec, cloud_provider=cloud_provider)

        emit_event(task_id, "pre_gen_review", {
            "card": review_card.render(),
            "explicit": review_card.explicit_resources,
            "duplicates": review_card.consolidated_duplicates,
            "inferred": review_card.inferred_defaults,
            "security": review_card.security_posture,
        }, loop)

        emit_event(task_id, "stage_change", {
            "stage": 1.8,
            "name": "Pre-Generation Review Gate",
            "status": "completed",
            "card": review_card.render(),
        }, loop)

        # ─── Stage 2: Terraform Generation ─────────────────────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 2,
            "name": "Terraform Generation",
            "status": "running",
            "desc": "Generating clean, modular HCL2 code grounded in registry schemas..."
        }, loop)

        # Clean workspace of stale lock files
        (WORKSPACE_DIR / ".terraform.lock.hcl").unlink(missing_ok=True)
        iac = IaCAgent(api_key=api_key, model=active_model)
        gen_result = iac.generate(arch_spec, cloud_provider=cloud_provider, registry_context=context, output_dir=WORKSPACE_DIR)

        emit_event(task_id, "stage_change", {
            "stage": 2,
            "name": "Terraform Generation",
            "status": "completed",
            "files": gen_result.file_paths,
        }, loop)

        # ─── Stage 3: Autonomous Validation & Self-Healing Loop ────────────────
        emit_event(task_id, "stage_change", {
            "stage": 3,
            "name": "Validation & Self-Healing",
            "status": "running",
            "desc": "Compiling with terraform init, fmt, validate, and automated repairs..."
        }, loop)

        runner = TerraformRunner(working_dir=WORKSPACE_DIR)
        repairer = RepairAgent(api_key=api_key, model=active_model, max_attempts=5)
        repair_result = repairer.validate_and_repair(
            runner=runner,
            workspace_dir=WORKSPACE_DIR,
            context=context,
            skip_security=True,
        )

        if not repair_result.success:
            emit_event(task_id, "diagnostic", {
                "success": False,
                "errors": repair_result.errors_resolved,
                "final_error": repair_result.final_error,
            }, loop)
            raise RuntimeError(f"Self-healing validation failed: {repair_result.final_error}")

        emit_event(task_id, "stage_change", {
            "stage": 3,
            "name": "Validation & Self-Healing",
            "status": "completed",
            "attempts": repair_result.attempts_used,
            "errors_fixed": len(repair_result.errors_resolved),
        }, loop)

        # ─── Stage 3.5: Static Policy Guard ────────────────────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 3.5,
            "name": "Static Policy Guard",
            "status": "running",
            "desc": "Auditing HCL files for security violations (open SSH, DB, wildcard IAM)..."
        }, loop)

        guard = PolicyGuard(max_allowed_risk=0)
        policy_result = guard.evaluate(WORKSPACE_DIR)

        emit_event(task_id, "policy_guard", {
            "passed": policy_result.passed,
            "risk_score": policy_result.risk_score,
            "max_allowed": policy_result.max_allowed_score,
            "violations": [
                {
                    "severity": v.severity,
                    "rule_id": v.rule_id,
                    "file": v.file_name,
                    "resource": f"{v.resource_type}.{v.resource_name}",
                    "message": v.message,
                    "risk_points": v.risk_points,
                }
                for v in policy_result.violations
            ],
        }, loop)

        # In apply (deploy) mode, block deployment if policy violations exist.
        # In validate/plan modes, log findings and continue so the user can inspect all dashboard panels.
        if exec_mode == "apply" and not policy_result.passed:
            raise RuntimeError(f"Deployment Blocked by Policy Guard: Risk score {policy_result.risk_score} exceeds max allowed 0.")

        emit_event(task_id, "stage_change", {
            "stage": 3.5,
            "name": "Static Policy Guard",
            "status": "completed",
            "risk_score": policy_result.risk_score,
            "passed": policy_result.passed,
        }, loop)

        # ─── Stage 3.6: Pre-Apply Infracost Financial Gate ─────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 3.6,
            "name": "Infracost Financial Gate",
            "status": "running",
            "desc": "Estimating monthly infrastructure costs and checking budget limits..."
        }, loop)

        cost_estimator = InfracostEstimator(budget_limit_usd=10000.0)
        cost_report = cost_estimator.estimate(WORKSPACE_DIR)
        monthly_cost_val = getattr(cost_report, "total_monthly_usd", getattr(cost_report, "total_monthly_cost_usd", 0.0))
        breakdown_val = getattr(cost_report, "resource_breakdown", {
            item.resource_name: item.monthly_cost_usd for item in getattr(cost_report, "items", [])
        })

        emit_event(task_id, "infracost_report", {
            "monthly_cost": monthly_cost_val,
            "currency": getattr(cost_report, "currency", "USD"),
            "budget_limit": getattr(cost_report, "budget_limit_usd", 10000.0),
            "budget_passed": getattr(cost_report, "budget_passed", True),
            "breakdown": breakdown_val,
        }, loop)

        emit_event(task_id, "stage_change", {
            "stage": 3.6,
            "name": "Infracost Financial Gate",
            "status": "completed",
            "monthly_cost": monthly_cost_val,
            "budget_passed": getattr(cost_report, "budget_passed", True),
        }, loop)

        # ─── Stage 3.7: Architecture Reconciliation & Fidelity Gate ─────────────
        emit_event(task_id, "stage_change", {
            "stage": 3.7,
            "name": "Architecture Fidelity Reconciler",
            "status": "running",
            "desc": "Comparing generated code against architecture topology..."
        }, loop)

        reconciler = ArchitectureReconciler()
        fidelity_report = reconciler.reconcile(
            workspace_dir=WORKSPACE_DIR,
            architecture_json=arch_spec,
            cloud_provider=cloud_provider,
        )

        emit_event(task_id, "fidelity_report", {
            "overall_score": fidelity_report.overall_score,
            "status": fidelity_report.status,
            "dimensions": [
                {
                    "dimension": ds.dimension,
                    "score": ds.score,
                    "status": ds.status,
                    "details": ds.details,
                }
                for ds in fidelity_report.dimension_scores
            ],
            "resource_coverage": fidelity_report.resource_coverage,
            "routing_coverage": fidelity_report.routing_coverage,
            "security_coverage": fidelity_report.security_coverage,
            "ha_coverage": fidelity_report.ha_coverage,
            "critical_gaps": fidelity_report.critical_gaps,
        }, loop)

        emit_event(task_id, "stage_change", {
            "stage": 3.7,
            "name": "Architecture Fidelity Reconciler",
            "status": "completed",
            "score": fidelity_report.overall_score,
        }, loop)

        # ─── Stage 3.8: Production CI/CD Pipeline Synthesis ────────────────────
        emit_event(task_id, "stage_change", {
            "stage": 3.8,
            "name": "CI/CD & Governance Pipeline",
            "status": "running",
            "desc": "Synthesizing GitHub Actions, GitLab CI, and Azure DevOps multi-stage pipelines..."
        }, loop)

        pipeline_paths = PipelineGenerator.generate_all(WORKSPACE_DIR)

        emit_event(task_id, "cicd_synthesis", {
            "pipelines": [p.name for p in pipeline_paths.values()],
            "platforms": list(pipeline_paths.keys()),
        }, loop)

        emit_event(task_id, "stage_change", {
            "stage": 3.8,
            "name": "CI/CD & Governance Pipeline",
            "status": "completed",
            "pipelines_count": len(pipeline_paths),
        }, loop)

        # ─── Stage 3.9: Assemble Documentation Reports (R-14) ──────────────────
        doc_gen = DocumentationReportGenerator(workspace_dir=WORKSPACE_DIR)
        doc_gen.generate(
            run_id=task_id,
            cloud=cloud_provider,
            arch_spec=arch_spec,
            fidelity_report=fidelity_report,
            policy_result=policy_result,
            version_set={cloud_provider: provider_version},
            source_desc=input_path.name if input_path else "Custom Architecture Prompt",
        )

        # ─── Stage 3.95: Enterprise GitOps & VCS Integration ──────────────────
        gitops = GitOpsManager(WORKSPACE_DIR)
        if gitops.is_git_available():
            gitops.initialize_workspace(branch_name=f"terraforge/task-{task_id[:8]}")
            gitops.commit_changes(commit_message=f"feat(infra): Automated Terraform provisioning for task {task_id[:8]}")

        # ─── Stage 3.98: Cryptographic Governance Token Binding ───────────────
        gov_authority = GovernanceAuthority()
        plan_hash = gov_authority.compute_plan_sha256(WORKSPACE_DIR / "tfplan.binary")
        approval_token = gov_authority.issue_approval_token(
            run_id=task_id,
            plan_sha256=plan_hash,
            policy_set_id=policy_result.bundle_id,
            approver_role="web_operator",
        )
        gov_authority.save_token(approval_token, WORKSPACE_DIR / "docs")
        emit_event(task_id, "approval_token", {
            "token_id": approval_token.token_id,
            "expires_at": approval_token.expires_at,
            "plan_sha256": approval_token.binds.plan_sha256,
        }, loop)

        # ─── Complete Final Event ──────────────────────────────────────────────
        emit_event(task_id, "completed", {
            "success": True,
            "fidelity_score": fidelity_report.overall_score,
            "status": fidelity_report.status,
            "files": [f.name for f in WORKSPACE_DIR.glob("*.tf")],
            "approval_token_id": approval_token.token_id,
        }, loop)

        task_status[task_id] = {"status": "completed", "error": None}

    except Exception as exc:
        logging.getLogger("server").exception("Pipeline failed for task %s", task_id)
        emit_event(task_id, "error", {"message": str(exc)}, loop)
        task_status[task_id] = {"status": "failed", "error": str(exc)}
    finally:
        logger.removeHandler(sse_handler)


# ─── API Routes ───────────────────────────────────────────────────────────────

@app.get("/api/health")
def get_health() -> dict[str, Any]:
    """Returns runtime health and binary availability."""
    runner = TerraformRunner(working_dir=WORKSPACE_DIR)
    has_api_key = bool(settings.AZURE_OPENAI_API_KEY or settings.OPENAI_API_KEY or settings.GEMINI_API_KEY)
    active_model = (
        settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY
        else (settings.OPENAI_MODEL if settings.OPENAI_API_KEY else settings.GEMINI_MODEL)
    )
    return {
        "status": "ok",
        "api_key_configured": has_api_key,
        "provider": settings.LLM_PROVIDER,
        "model": active_model,
        "terraform_available": runner.is_available("terraform"),
        "tflint_available": runner.is_available("tflint"),
        "checkov_available": runner.is_available("checkov"),
        "tfsec_available": runner.is_available("tfsec"),
    }


@app.post("/api/run")
async def run_pipeline(
    file: Optional[UploadFile] = File(None),
    spreadsheet: Optional[UploadFile] = File(None),
    prompt: Optional[str] = Form(None),
    cloud: str = Form("aws"),
    mode: str = Form("validate"),
    email: Optional[str] = Form(None),
    api_key: Optional[str] = Form(None),
) -> dict[str, Any]:
    """Accepts architecture input and starts asynchronous background execution."""
    task_id = str(uuid.uuid4())
    task_queues[task_id] = asyncio.Queue()
    task_events[task_id] = []

    input_path = None
    if file and file.filename:
        safe_filename = f"{task_id}_{file.filename}"
        input_path = UPLOADS_DIR / safe_filename
        with open(input_path, "wb") as f:
            content = await file.read()
            f.write(content)

    spreadsheet_path = None
    if spreadsheet and spreadsheet.filename:
        safe_sheet_name = f"{task_id}_sheet_{spreadsheet.filename}"
        spreadsheet_path = UPLOADS_DIR / safe_sheet_name
        with open(spreadsheet_path, "wb") as f:
            sheet_content = await spreadsheet.read()
            f.write(sheet_content)

    loop = asyncio.get_running_loop()
    threading.Thread(
        target=run_agent_pipeline_sync,
        args=(task_id, input_path, prompt, cloud, mode, api_key, loop, spreadsheet_path, email),
        daemon=True,
    ).start()

    return {"task_id": task_id, "status": "started"}


@app.get("/api/stream/{task_id}")
async def stream_task_events(task_id: str) -> StreamingResponse:
    """Server-Sent Events endpoint streaming pipeline progress and logs."""
    if task_id not in task_queues:
        task_queues[task_id] = asyncio.Queue()

    async def event_generator() -> AsyncGenerator[str, None]:
        # Send history events first
        if task_id in task_events:
            for ev in task_events[task_id]:
                yield f"data: {json.dumps(ev)}\n\n"

        # Stream new events live
        while True:
            try:
                event = await asyncio.wait_for(task_queues[task_id].get(), timeout=25.0)
                yield f"data: {json.dumps(event)}\n\n"
                if event.get("type") in ["completed", "error"]:
                    break
            except asyncio.TimeoutError:
                # Keep-alive heartbeat
                yield ": heartbeat\n\n"
            except asyncio.CancelledError:
                break

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.get("/api/workspace")
def get_workspace_files() -> dict[str, Any]:
    """Returns generated Terraform files from workspace."""
    tf_files = {}
    for p in sorted(WORKSPACE_DIR.glob("*.tf")):
        try:
            content = p.read_text(encoding="utf-8")
            tf_files[p.name] = {
                "filename": p.name,
                "content": content,
                "lines": len(content.splitlines()),
                "size_bytes": len(content.encode("utf-8")),
            }
        except Exception as e:
            tf_files[p.name] = {"filename": p.name, "content": f"Error: {e}", "lines": 0}

    return {"workspace": str(WORKSPACE_DIR), "files": tf_files}


@app.get("/api/download")
def download_workspace_zip() -> StreamingResponse:
    """Creates in-memory zip archive of the complete generated IaC bundle including CI/CD and docs."""
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # Include all root .tf, .tfvars, .yml, .json, .md files
        for p in WORKSPACE_DIR.rglob("*"):
            if p.is_file() and not p.name.startswith(".terraform") and not p.name.endswith(".tfstate") and not p.name.endswith(".backup"):
                try:
                    rel_path = p.relative_to(WORKSPACE_DIR)
                    zf.write(p, arcname=str(rel_path))
                except Exception:
                    pass
    zip_buffer.seek(0)
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=terraforge-production-bundle.zip"},
    )


# ─── Static Files & Frontend Routing ─────────────────────────────────────────
FRONTEND_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

@app.get("/")
def serve_index() -> FileResponse:
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return JSONResponse({"status": "Frontend initialized."})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"\n===========================================================")
    print(f"  AI Terraform Agent — Interactive Web UI")
    print(f"  URL: http://localhost:{port}")
    print(f"===========================================================\n")
    uvicorn.run(app, host="0.0.0.0", port=port)
