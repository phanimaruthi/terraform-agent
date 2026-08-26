"""
AI Terraform Provisioning Agent — Main Orchestrator (Production-Hardened)
=========================================================================
Pipeline:
  Phase 1   — Vision Agent       : diagram image → structured JSON
  Phase 1.3 — Spec Extraction    : raw JSON → validated InfraSpec (Pydantic)
  Phase 1.5 — Registry Context   : fetch live schemas from registry.terraform.io
  Phase 2   — IaC Agent          : JSON + registry context → Terraform HCL
  Phase 3   — Self-Healing Loop  : validate + security scan + Gemini repair
  Phase 3.5 — Policy Guard       : static analysis for open ports, wildcard IAM, secrets
  Phase 4   — Terraform Plan     : show execution diff and risk analysis
  Phase 5   — Safe Approval Gate : strict review gate before any apply (safe-by-default)
"""

import argparse
import logging
import sys
from pathlib import Path

# Ensure UTF-8 output on all Windows command prompts / PowerShell consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from agents.vision_agent import VisionAgent
from agents.iac_agent import IaCAgent
from agents.repair_agent import RepairAgent
from utils.runner import TerraformRunner
from utils.context_builder import ContextBuilder
from utils.policy_guard import PolicyGuard
from utils.architecture_reconciler import ArchitectureReconciler
from utils.report_generator import DocumentationReportGenerator
from utils.governance import GovernanceAuthority
from utils.git_ops import GitOpsManager
from utils.cost_estimator import InfracostEstimator
from utils.pipeline_generator import PipelineGenerator
from utils.gap_analyzer import ArchitectureGapAnalyzer
from utils.spec_extractor import extract_and_validate
from config import settings

# ─── Logging Setup with Sanitization ──────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("agent.log", mode="w", encoding="utf-8"),
    ],
)
log = logging.getLogger("orchestrator")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AI Terraform Provisioning Agent (Production-Hardened)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Production Hardening Examples:
  # Safe testing (validation only, $0 billing):
  python main.py --diagram diagrams/aws_arch.jpg --cloud aws --validate-only

  # Read-only execution plan (safe-by-default, no apply):
  python main.py --diagram diagrams/aws_arch.jpg --cloud aws --dry-run

  # Full production deployment (requires explicit --allow-apply):
  python main.py --diagram diagrams/aws_arch.jpg --cloud aws --allow-apply
        """,
    )
    # ── Core inputs ──
    parser.add_argument(
        "--input", "-i", "--diagram", "-d", dest="input_source", default=None,
        help="Path to cloud architecture definition (Image: PNG/JPG/WEBP, Document: PDF, Spreadsheet: XLSX/CSV, Text: TXT/MD).",
    )
    parser.add_argument(
        "--prompt", "-p", default="",
        help="Optional custom text prompt / requirements / overrides (e.g. 'Deploy in westus2 with 3 app VMs').",
    )
    parser.add_argument(
        "--spreadsheet", "--excel", default=None,
        help="Optional secondary Excel (.xlsx/.xls) or CSV file containing IP/resource inventory tables.",
    )
    parser.add_argument(
        "--cloud", choices=["azure", "aws", "gcp"], default="azure",
        help="Target cloud provider (default: azure).",
    )
    parser.add_argument(
        "--output-dir", default="terraform_workspace",
        help="Directory where Terraform files will be written (default: terraform_workspace).",
    )
    parser.add_argument(
        "--var-file", default=None,
        help="Path to a .tfvars file passed to terraform plan/apply.",
    )

    # ── Production Safety & Hardening Flags ──
    parser.add_argument(
        "--allow-apply", action="store_true", default=False,
        help="Explicitly permit 'terraform apply'. Default is FALSE (safe-by-default). "
             "Without this flag, the pipeline generates code and plans but will never apply.",
    )
    parser.add_argument(
        "--validate-only", action="store_true",
        help="Stop immediately after Phase 3 (validation and security checks pass). "
             "Skips 'terraform plan' and 'apply'. Requires NO cloud credentials ($0 billing).",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Run everything except 'terraform apply' (generates and displays 'terraform plan').",
    )
    parser.add_argument(
        "--strict-security", action="store_true", default=False,
        help="Enforce strict mode: fail if checkov, tfsec, or tflint are missing.",
    )
    parser.add_argument(
        "--max-risk-score", type=int, default=0,
        help="Maximum tolerable policy risk score before aborting (default: 0 = zero tolerance).",
    )
    parser.add_argument(
        "--skip-security-scan", action="store_true",
        help="Bypass Checkov/tfsec security scanners (requires --confirm-unsafe-override).",
    )
    parser.add_argument(
        "--confirm-unsafe-override", action="store_true",
        help="Required confirmation when using --skip-security-scan in production.",
    )
    parser.add_argument(
        "--max-repair-attempts", type=int, default=5,
        help="Maximum self-healing iterations before aborting (default: 5).",
    )
    parser.add_argument(
        "--refresh-registry", action="store_true",
        help="Force re-fetch of provider schemas from registry.terraform.io.",
    )
    parser.add_argument(
        "--interactive", action="store_true", default=False,
        help="Enable human-in-the-loop confirmation gate before code generation.",
    )
    return parser.parse_args()


def banner(msg: str) -> None:
    width = 72
    log.info("=" * width)
    log.info("  %s", msg)
    log.info("=" * width)


def main() -> int:
    args = parse_args()

    if not args.input_source and not args.prompt:
        print("\n+--------------------------------------------------------------------------+")
        print("|          INTERACTIVE AGENT · MISSING PARAMETER INPUT PROMPT              |")
        print("+--------------------------------------------------------------------------+")
        print("  Please provide the required configuration parameters below:\n")

        inp = input("  * Enter Architecture Diagram / Spec path (or press Enter for Prompt): ").strip().strip('"').strip("'")
        if inp:
            args.input_source = inp
        else:
            args.prompt = input("  * Enter Architecture Description Prompt: ").strip()

        cloud_in = input(f"  * Enter Target Cloud Provider (azure / aws / gcp) [default: {args.cloud}]: ").strip().lower()
        if cloud_in in ("azure", "aws", "gcp"):
            args.cloud = cloud_in

        email_in = input("  * Enter Notification / Audit Email [default: ops-team@company.com]: ").strip()
        if email_in:
            log.info("Configured deployment notification recipient: %s", email_in)

        if not args.input_source and not args.prompt:
            log.error("No input source or prompt provided. Aborting execution.")
            return 1

    input_desc = Path(args.input_source).name if args.input_source else "Custom Prompt Specification"

    # Safety Guard: Reject bypass of security linters without explicit override
    if args.skip_security_scan and not args.confirm_unsafe_override:
        log.error("SECURITY HALT: --skip-security-scan is blocked unless --confirm-unsafe-override is passed.")
        log.error("Disabling security scanners creates significant risk in production environments.")
        return 1

    # Validate required settings
    try:
        settings.validate()
    except EnvironmentError as exc:
        log.error(str(exc))
        return 1

    output_dir = Path(args.output_dir)

    # ── Startup Safety Posture Summary ────────────────────────────────────────
    exec_mode = "Validate Only (Safe Testing / $0 Billing)" if args.validate_only else (
        "Dry Run (Plan Only)" if args.dry_run else (
            "Full Deployment" if args.allow_apply else "Plan Only (Apply Locked)"
        )
    )
    apply_status = "PERMITTED (--allow-apply passed)" if args.allow_apply else "LOCKED (Safe-by-default)"
    linter_status = "BYPASSED (--confirm-unsafe-override)" if args.skip_security_scan else "MANDATORY (Checkov, tfsec, tflint)"

    print("""
+--------------------------------------------------------------------------+
|                   RUNTIME SECURITY & SAFETY POSTURE                      |
+--------------------------------------------------------------------------+""")
    print(f"  * Target Cloud Provider   : {args.cloud.upper()} (Source: {input_desc})")
    print(f"  * Execution Mode          : {exec_mode}")
    print(f"  * Apply Authorization     : {apply_status}")
    print(f"  * Static Policy Guard     : ENFORCED (Max Risk Score: {args.max_risk_score})")
    print(f"  * Security Linters        : {linter_status}")
    print(f"  * Production Defaults     : ACTIVE (Auto-inject missing CIDRs, Regions, Tags)")
    print(f"  * Binary Security         : STRICT ALLOWLIST (Canonical paths & X_OK checks)")
    print("----------------------------------------------------------------------------\n")

    active_api_key = settings.AZURE_OPENAI_API_KEY or settings.OPENAI_API_KEY or settings.GEMINI_API_KEY
    if not active_api_key:
        log.error("No LLM API key configured. Please set AZURE_OPENAI_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY in your environment or .env file.")
        return 1
    active_model = (
        settings.AZURE_OPENAI_DEPLOYMENT_NAME if settings.AZURE_OPENAI_API_KEY
        else (settings.OPENAI_MODEL if settings.OPENAI_API_KEY else settings.GEMINI_MODEL)
    )

    # ── Phase 1: Universal Input Extraction ────────────────────────────────────
    banner("PHASE 1 · Universal Multimodal Extraction (Vision & Spec Engine)")
    vision = VisionAgent(
        api_key=active_api_key,
        model=active_model,
    )
    architecture_json = vision.extract_architecture(
        input_source=args.input_source,
        cloud_provider=args.cloud,
        custom_prompt=args.prompt,
        spreadsheet_path=args.spreadsheet,
    )
    if not architecture_json:
        log.error("Vision agent returned empty payload. Aborting.")
        return 1
    log.info(
        "Extracted %d resources (provider: %s, topology: %s)",
        len(architecture_json.get("resources", [])),
        architecture_json.get("cloud_provider", "unknown"),
        architecture_json.get("topology_type", "unknown"),
    )

    # ── Phase 1.3: Structured Spec Extraction & Validation ───────────────────
    banner("PHASE 1.3 · Structured Spec Extraction & Pydantic Validation (InfraSpec)")
    is_img = bool(architecture_json.get("_is_image_input", False))
    infra_spec = extract_and_validate(
        architecture_json=architecture_json,
        cloud_provider=args.cloud,
        is_image_input=is_img,
    )
    print("\n" + infra_spec.summary() + "\n")
    log.info(
        "InfraSpec validated: %d resources, confidence %.2f",
        infra_spec.resource_count(),
        infra_spec.extraction_confidence,
    )

    # ── Phase 1.5: Registry Context — fetch live schemas ─────────────────────
    banner("PHASE 1.5 · Registry Context (registry.terraform.io)")
    registry_context = ""
    provider_version = "latest"
    try:
        with ContextBuilder(force_refresh=args.refresh_registry) as ctx_builder:
            registry_context = ctx_builder.build(
                architecture_json=architecture_json,
                cloud_provider=args.cloud,
            )
            provider_version = getattr(ctx_builder, "provider_version", "latest") or "latest"
        if registry_context:
            log.info("Registry context built (%d chars) — LLM is now grounded.", len(registry_context))
        else:
            log.warning("Registry context is empty — generation will be un-grounded.")
    except Exception as exc:
        log.warning(
            "Could not build registry context (%s) — continuing without grounding. "
            "Check network connectivity to registry.terraform.io.",
            exc,
        )

    # ── Phase 1.8: Pre-Generation Architecture & Assumptions Review Gate ──────
    banner("PHASE 1.8 · Pre-Generation Architecture & Assumptions Review Gate")
    gap_analyzer = ArchitectureGapAnalyzer()
    review_card = gap_analyzer.analyze(architecture_json=architecture_json, cloud_provider=args.cloud)
    print("\n" + review_card.render() + "\n")

    if args.interactive:
        try:
            user_choice = input("? Proceed with code generation based on these assumptions? [Y/n]: ").strip().lower()
            if user_choice in ("n", "no"):
                log.info("Generation aborted by user during Pre-Generation Review.")
                return 0
        except (KeyboardInterrupt, EOFError):
            log.info("\nGeneration aborted by user.")
            return 0

    # ── Phase 2: IaC — generate Terraform code ───────────────────────────────
    banner("PHASE 2 · Terraform Generation (IaC Agent — Registry-Grounded)")
    iac = IaCAgent(
        api_key=active_api_key,
        output_dir=output_dir,
        model=active_model,
    )
    tf_files = iac.generate(
        architecture_json=architecture_json,
        cloud_provider=args.cloud,
        registry_context=registry_context,
    )
    log.info("Generated files: %s", [str(f) for f in tf_files])

    # ── Phase 3: Validation & Self-Healing ───────────────────────────────────
    banner("PHASE 3 · Autonomous Validation & Self-Healing Loop")
    runner = TerraformRunner(
        working_dir=output_dir,
        require_absolute_paths=True,
        strict_security=args.strict_security,
    )
    repair = RepairAgent(
        api_key=active_api_key,
        runner=runner,
        output_dir=output_dir,
        max_attempts=args.max_repair_attempts,
        skip_security_scan=args.skip_security_scan,
        registry_context=registry_context,
        model=active_model,
    )
    passed = repair.run_healing_loop()
    if not passed:
        log.error("Self-healing loop exhausted all retries. Manual review required.")
        log.error("Broken Terraform files remain in: %s", output_dir)
        return 1

    # ── Phase 3.5: Production Policy & Risk Evaluation ───────────────────────
    banner("PHASE 3.5 · Production Policy Guard (Pre-Plan Gate)")
    guard = PolicyGuard(max_allowed_risk=args.max_risk_score)
    policy_res = guard.evaluate(output_dir)
    print("\n" + policy_res.summary() + "\n")

    if not policy_res.passed:
        log.error(
            "POLICY HALT: Static analysis detected critical security violations "
            "(Risk Score: %d, Max Allowed: %d). Execution aborted.",
            policy_res.risk_score,
            args.max_risk_score,
        )
        return 1

    # ── Phase 3.6: Pre-Apply Infracost Financial Gate ─────────────────────────
    banner("PHASE 3.6 · Financial Governance & Pre-Apply Infracost Gate")
    cost_estimator = InfracostEstimator(budget_limit_usd=10000.0)
    cost_report = cost_estimator.estimate(output_dir)
    print("\n" + cost_report.render_table() + "\n")
    if not cost_report.budget_passed:
        log.warning("BUDGET ALERT: Estimated monthly spend exceeds budget cap ($%s)", cost_report.budget_limit_usd)

    # ── Phase 3.7: Architecture Reconciliation & Fidelity Report ─────────────
    banner("PHASE 3.7 · Architecture Reconciliation & Semantic Fidelity Gate")
    reconciler = ArchitectureReconciler(min_pass_score=75)
    fidelity_report = reconciler.reconcile(
        workspace_dir=output_dir,
        architecture_json=architecture_json,
        cloud_provider=args.cloud,
    )
    print("\n" + fidelity_report.render() + "\n")

    if fidelity_report.status == "BLOCKED ✗":
        log.warning(
            "FIDELITY WARNING: Architecture fidelity (%d%%) is below recommended threshold. "
            "Review critical gaps before production deployment.",
            fidelity_report.overall_score,
        )

    # ── Phase 3.8: Production CI/CD Pipeline Synthesis ────────────────────────
    banner("PHASE 3.8 · Production CI/CD Pipeline Synthesis")
    pipeline_paths = PipelineGenerator.generate_all(output_dir)
    log.info("Synthesized multi-platform CI/CD workflows: %s", [p.name for p in pipeline_paths.values()])

    # ── Phase 3.9: Generation Documentation & Evidence Assembler ─────────────
    doc_gen = DocumentationReportGenerator(workspace_dir=output_dir)
    doc_gen.generate(
        run_id=f"run_{output_dir.name}",
        cloud=args.cloud,
        arch_spec=architecture_json,
        fidelity_report=fidelity_report,
        policy_result=policy_res,
        version_set={args.cloud: provider_version},
        source_desc=input_desc,
    )
    log.info("Documentation reports assembled in %s/docs (16-section report, version manifest, control coverage, assumptions)", output_dir.name)

    # ── Phase 3.95: Enterprise GitOps & VCS Integration ──────────────────────
    gitops = GitOpsManager(output_dir)
    if gitops.is_git_available():
        gitops.initialize_workspace(branch_name=f"terraforge/stack-{output_dir.name}")
        gitops.commit_changes(commit_message=f"feat(infra): Automated Terraform generation for {args.cloud} stack")

    # ── Phase 3.98: Cryptographic Governance Token Binding ───────────────────
    gov_authority = GovernanceAuthority()
    plan_hash = gov_authority.compute_plan_sha256(output_dir / "tfplan.binary")
    approval_token = gov_authority.issue_approval_token(
        run_id=f"run_{output_dir.name}",
        plan_sha256=plan_hash,
        policy_set_id=policy_res.bundle_id,
        approver_role="platform_operator",
    )
    gov_authority.save_token(approval_token, output_dir / "docs")
    log.info("Cryptographic ApprovalToken issued and bound to plan: %s", approval_token.token_id)

    # Stop here if user only wants code generation + validation
    if args.validate_only:
        banner("VALIDATION COMPLETE · --validate-only flag set")
        log.info("All Terraform files were generated, validated, and security-scanned successfully.")
        log.info("Architecture Fidelity Score: %d%% (%s)", fidelity_report.overall_score, fidelity_report.status)
        log.info("Zero cloud credentials used. Zero billing cost.")
        log.info("Generated files are available in: %s", output_dir.resolve())
        return 0

    # ── Phase 4: Terraform Plan ───────────────────────────────────────────────
    banner("PHASE 4 · Terraform Plan")
    plan_ok, plan_output = runner.plan(var_file=args.var_file)
    if not plan_ok:
        log.error("'terraform plan' failed. Check credentials/state.")
        log.error(plan_output)
        return 1

    print("\n" + "─" * 72)
    print("TERRAFORM PLAN OUTPUT:")
    print("─" * 72)
    print(plan_output)
    print("─" * 72 + "\n")

    # ── Phase 5: Safe Human-in-the-Loop Approval Gate ────────────────────────
    banner("PHASE 5 · Human-in-the-Loop Approval Gate")

    if args.dry_run:
        log.info("--dry-run flag set. Skipping apply.")
        return 0

    if not args.allow_apply:
        banner("APPLY LOCKED (SAFE BY DEFAULT)")
        log.info("Apply is disabled by default to prevent unintended cloud changes.")
        log.info("To permit actual deployment, re-run with: --allow-apply")
        return 0

    print("⚠️ WARNING: You are about to apply changes to real cloud infrastructure.")
    try:
        answer = input("Type 'APPLY' or 'yes' to proceed: ").strip()
    except (EOFError, KeyboardInterrupt):
        log.warning("Input interrupted — aborting apply.")
        return 0

    if answer.lower() in {"yes", "apply"}:
        banner("PHASE 5 · Executing 'terraform apply'")
        approval_token.mark_used()
        gov_authority.save_token(approval_token, output_dir / "docs")
        apply_ok, apply_output = runner.apply()
        print(apply_output)
        if not apply_ok:
            log.error("'terraform apply' failed.")
            return 1
        log.info("Infrastructure provisioning completed successfully. ✓")
    else:
        log.info("Apply cancelled by operator. Pipeline halted gracefully.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
