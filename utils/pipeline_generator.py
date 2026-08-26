"""
utils/pipeline_generator.py — Multi-Platform CI/CD Pipeline Synthesizer
=======================================================================
Generates production CI/CD workflows (GitHub Actions, Harness, GitLab CI)
complete with validation, security scanning, Infracost, and approval gates.
"""

from pathlib import Path


class PipelineGenerator:
    """Generates standard CI/CD deployment pipelines for generated Terraform code."""

    @staticmethod
    def generate_all(workspace_dir: Path) -> dict[str, Path]:
        pipelines_dir = workspace_dir / "pipelines"
        pipelines_dir.mkdir(parents=True, exist_ok=True)

        gh_dir = workspace_dir / ".github" / "workflows"
        gh_dir.mkdir(parents=True, exist_ok=True)

        gh_workflow = gh_dir / "terraform-ci.yml"
        gh_workflow.write_text(PipelineGenerator._github_actions(), encoding="utf-8")

        harness_file = pipelines_dir / "harness-pipeline.yaml"
        harness_file.write_text(PipelineGenerator._harness_pipeline(), encoding="utf-8")

        gitlab_file = pipelines_dir / ".gitlab-ci.yml"
        gitlab_file.write_text(PipelineGenerator._gitlab_ci(), encoding="utf-8")

        return {
            "github_actions": gh_workflow,
            "harness": harness_file,
            "gitlab": gitlab_file,
        }

    @staticmethod
    def _github_actions() -> str:
        return """name: "Terraform Production CI/CD"

on:
  pull_request:
    branches: [ "main", "master" ]
  push:
    branches: [ "main", "master" ]

permissions:
  contents: read
  pull-requests: write

jobs:
  validate_and_scan:
    name: "Validate, Lint & Security Scan"
    runs-on: ubuntu-latest
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4

      - name: Setup Terraform
        uses: hashicorp/setup-terraform@v3
        with:
          terraform_version: "1.9.0"

      - name: Terraform Format Check
        run: terraform fmt -check -recursive

      - name: Terraform Init
        run: terraform init -backend=false

      - name: Terraform Validate
        run: terraform validate

      - name: Setup TFLint
        uses: terraform-linters/setup-tflint@v4
        with:
          tflint_version: "v0.50.0"

      - name: Run TFLint
        run: |
          tflint --init
          tflint --recursive

      - name: Run Checkov Security Scan
        uses: bridgecrewio/checkov-action@master
        with:
          framework: terraform
          output_format: cli,json
          output_file_path: checkov_report.json
          soft_fail: true

      - name: Setup Infracost
        uses: infracost/actions/setup@v3
        with:
          api-key: ${{ secrets.INFRACOST_API_KEY }}

      - name: Generate Infracost Cost Breakdown
        run: |
          infracost breakdown --path . --format json --out-file infracost.json
          infracost comment github --path infracost.json --repo ${{ github.repository }} --pull-request ${{ github.event.pull_request.number }} --token ${{ secrets.GITHUB_TOKEN }} --behavior update
        continue-on-error: true
"""

    @staticmethod
    def _harness_pipeline() -> str:
        return """pipeline:
  name: "Terraform Enterprise Provisioning"
  identifier: "terraform_enterprise_provisioning"
  projectIdentifier: "default_project"
  orgIdentifier: "default"
  stages:
    - stage:
        name: "Validation & Governance"
        identifier: "validation_stage"
        type: "IAC"
        spec:
          provisioner:
            type: "Terraform"
            version: "1.9.0"
          steps:
            - step:
                type: "TerraformInit"
                name: "Init"
            - step:
                type: "TerraformValidate"
                name: "Validate"
            - step:
                type: "TerraformPlan"
                name: "Plan"
                spec:
                  exportPlan: true
            - step:
                type: "PolicyEvaluation"
                name: "OPA Governance Gate"
    - stage:
        name: "Human Approval Gate"
        identifier: "approval_gate"
        type: "Approval"
        spec:
          execution:
            steps:
              - step:
                  name: "Review Plan & Cost Estimate"
                  type: "HarnessApproval"
                  timeout: "24h"
    - stage:
        name: "Terraform Apply"
        identifier: "apply_stage"
        type: "IAC"
        spec:
          provisioner:
            type: "Terraform"
          steps:
            - step:
                type: "TerraformApply"
                name: "Apply"
"""

    @staticmethod
    def _gitlab_ci() -> str:
        return """stages:
  - validate
  - security
  - plan
  - apply

image: hashicorp/terraform:latest

format_and_validate:
  stage: validate
  script:
    - terraform fmt -check
    - terraform init -backend=false
    - terraform validate

security_scan:
  stage: security
  image: bridgecrew/checkov:latest
  script:
    - checkov -d . --soft-fail

plan:
  stage: plan
  script:
    - terraform init
    - terraform plan -out=tfplan
  artifacts:
    paths:
      - tfplan

apply:
  stage: apply
  script:
    - terraform apply tfplan
  when: manual
  only:
    - main
"""
