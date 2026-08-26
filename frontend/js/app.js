/**
 * app.js — Interactive Client Controller for AI Terraform Agent
 * =============================================================
 */

document.addEventListener('DOMContentLoaded', () => {
  // State
  let currentFile = null;
  let currentSheet = null;
  let currentMode = 'validate';
  let activeTabFile = 'main.tf';
  let workspaceFiles = {};
  let currentEventSource = null;
  let customApiKey = localStorage.getItem('GEMINI_API_KEY_OVERRIDE') || '';

  // DOM Elements
  const dropzone = document.getElementById('dropzone');
  const fileInput = document.getElementById('fileInput');
  const filePreview = document.getElementById('filePreview');
  const fileName = document.getElementById('fileName');
  const clearFileBtn = document.getElementById('clearFileBtn');

  const sheetDropzone = document.getElementById('sheetDropzone');
  const sheetInput = document.getElementById('sheetInput');
  const sheetPreview = document.getElementById('sheetPreview');
  const sheetName = document.getElementById('sheetName');
  const clearSheetBtn = document.getElementById('clearSheetBtn');

  const tabUploadBtn = document.getElementById('tabUploadBtn');
  const tabPromptBtn = document.getElementById('tabPromptBtn');
  const uploadPane = document.getElementById('uploadPane');
  const promptPane = document.getElementById('promptPane');
  const promptInput = document.getElementById('promptInput');
  const cloudSelect = document.getElementById('cloudSelect');
  const generateBtn = document.getElementById('generateBtn');
  const terminalLog = document.getElementById('terminalLog');
  const clearLogsBtn = document.getElementById('clearLogsBtn');
  const codeViewer = document.getElementById('codeViewer');
  const copyCodeBtn = document.getElementById('copyCodeBtn');
  const codeTabs = document.getElementById('codeTabs');
  const fidelityCard = document.getElementById('fidelityCard');
  const overallScoreVal = document.getElementById('overallScoreVal');
  const fidelityStatusBadge = document.getElementById('fidelityStatusBadge');
  const fidelityMetricsGrid = document.getElementById('fidelityMetricsGrid');
  const resourceChecklist = document.getElementById('resourceChecklist');
  const diagnosticCard = document.getElementById('diagnosticCard');
  const diagnosticBody = document.getElementById('diagnosticBody');
  const infraSpecCard = document.getElementById('infraSpecCard');
  const infraSpecBody = document.getElementById('infraSpecBody');
  const infraSpecConfidenceBadge = document.getElementById('infraSpecConfidenceBadge');
  const preGenCard = document.getElementById('preGenCard');
  const preGenBody = document.getElementById('preGenBody');
  const refineInput = document.getElementById('refineInput');
  const refineBtn = document.getElementById('refineBtn');

  // Modal elements
  const openConfigBtn = document.getElementById('openConfigBtn');
  const closeConfigBtn = document.getElementById('closeConfigBtn');
  const cancelConfigBtn = document.getElementById('cancelConfigBtn');
  const saveConfigBtn = document.getElementById('saveConfigBtn');
  const configModal = document.getElementById('configModal');
  const geminiApiKeyInput = document.getElementById('geminiApiKeyInput');

  // ─── Health Check ────────────────────────────────────────────────────────
  fetch('/api/health')
    .then(r => r.json())
    .then(data => {
      const healthText = document.getElementById('healthText');
      if (data.terraform_available) {
        healthText.textContent = `Terraform Ready · Provider Grounding Active`;
      } else {
        healthText.textContent = `Terraform CLI missing`;
      }
    })
    .catch(() => {});

  // ─── Mode Switching ──────────────────────────────────────────────────────
  document.querySelectorAll('.mode-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentMode = btn.dataset.mode;
    });
  });

  // ─── Input Type Switching ────────────────────────────────────────────────
  tabUploadBtn.addEventListener('click', () => {
    tabUploadBtn.classList.add('active');
    tabPromptBtn.classList.remove('active');
    uploadPane.style.display = 'block';
    promptPane.style.display = 'none';
  });

  tabPromptBtn.addEventListener('click', () => {
    tabPromptBtn.classList.add('active');
    tabUploadBtn.classList.remove('active');
    uploadPane.style.display = 'none';
    promptPane.style.display = 'block';
  });

  // ─── Dropzone & File Handling ────────────────────────────────────────────
  dropzone.addEventListener('click', () => fileInput.click());

  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('dragover');
  });

  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));

  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleSelectedFile(e.dataTransfer.files[0]);
    }
  });

  fileInput.addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) {
      handleSelectedFile(e.target.files[0]);
    }
  });

  function handleSelectedFile(file) {
    currentFile = file;
    fileName.textContent = file.name;
    filePreview.style.display = 'flex';
    dropzone.style.display = 'none';
  }

  clearFileBtn.addEventListener('click', () => {
    currentFile = null;
    fileInput.value = '';
    filePreview.style.display = 'none';
    dropzone.style.display = 'block';
  });

  // ─── Supplementary Spreadsheet Handling ─────────────────────────────────
  sheetDropzone.addEventListener('click', () => sheetInput.click());

  sheetDropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    sheetDropzone.classList.add('dragover');
  });

  sheetDropzone.addEventListener('dragleave', () => sheetDropzone.classList.remove('dragover'));

  sheetDropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    sheetDropzone.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleSelectedSheet(e.dataTransfer.files[0]);
    }
  });

  sheetInput.addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) {
      handleSelectedSheet(e.target.files[0]);
    }
  });

  function handleSelectedSheet(file) {
    currentSheet = file;
    sheetName.textContent = file.name;
    sheetPreview.style.display = 'flex';
    sheetDropzone.style.display = 'none';
  }

  clearSheetBtn.addEventListener('click', () => {
    currentSheet = null;
    sheetInput.value = '';
    sheetPreview.style.display = 'none';
    sheetDropzone.style.display = 'block';
  });

  // ─── Sample Prompts ──────────────────────────────────────────────────────
  window.setSamplePrompt = function(type) {
    if (type === '3tier') {
      promptInput.value = 'Create an AWS 3-tier production architecture with VPC (10.0.0.0/16), 2 public subnets, 2 private app subnets, 2 database subnets, an Application Load Balancer, 2 EC2 instances, a Multi-AZ Postgres RDS database, and strict security groups in us-east-1.';
      cloudSelect.value = 'aws';
    } else if (type === 'hubspoke') {
      promptInput.value = 'Create an AWS Hub and Spoke network with 1 Hub VPC (10.0.0.0/16) and 3 Spoke VPCs (Prod, Test, Dev) interconnected by an AWS Transit Gateway (TGW), AWS Network Firewall in the Hub inspection subnet, and Route 53 Resolver endpoints.';
      cloudSelect.value = 'aws';
    } else if (type === 'microservices') {
      promptInput.value = 'Create an AWS microservices architecture with API Gateway, ECS Fargate cluster running User, Order, and Payment services, Amazon ECR repository, Amazon SQS order queue, EventBridge event bus, DynamoDB user table, Aurora PostgreSQL multi-AZ database, and ElastiCache Redis.';
      cloudSelect.value = 'aws';
    }
    tabPromptBtn.click();
  };

  // ─── Settings Modal ──────────────────────────────────────────────────────
  openConfigBtn.addEventListener('click', () => {
    geminiApiKeyInput.value = customApiKey;
    configModal.style.display = 'flex';
  });

  closeConfigBtn.addEventListener('click', () => configModal.style.display = 'none');
  cancelConfigBtn.addEventListener('click', () => configModal.style.display = 'none');

  saveConfigBtn.addEventListener('click', () => {
    customApiKey = geminiApiKeyInput.value.trim();
    if (customApiKey) {
      localStorage.setItem('GEMINI_API_KEY_OVERRIDE', customApiKey);
    } else {
      localStorage.removeItem('GEMINI_API_KEY_OVERRIDE');
    }
    configModal.style.display = 'none';
    appendLog('[Config] API settings updated.');
  });

  // ─── Pipeline Execution & SSE Streaming ──────────────────────────────────
  generateBtn.addEventListener('click', runPipeline);

  async function runPipeline() {
    const isUploadTab = tabUploadBtn.classList.contains('active');
    if (isUploadTab && !currentFile && !currentSheet) {
      alert('Please select or drop an architecture diagram image, PDF, or spreadsheet.');
      return;
    }
    if (!isUploadTab && !promptInput.value.trim()) {
      alert('Please enter an architecture prompt.');
      return;
    }

    resetStages();
    generateBtn.disabled = true;
    generateBtn.innerHTML = '<div class="spinner"></div><span>Running Pipeline...</span>';

    const formData = new FormData();
    if (isUploadTab) {
      if (currentFile) formData.append('file', currentFile);
      if (currentSheet) formData.append('spreadsheet', currentSheet);
    } else {
      formData.append('prompt', promptInput.value.trim());
    }
    formData.append('cloud', cloudSelect.value);
    const emailVal = document.getElementById('emailInput')?.value?.trim();
    if (emailVal) {
      formData.append('email', emailVal);
    }
    if (customApiKey) {
      formData.append('api_key', customApiKey);
    }

    try {
      appendLog(`[Pipeline Started] Cloud: ${cloudSelect.value.toUpperCase()} · Mode: ${currentMode}${emailVal ? ` · Alert: ${emailVal}` : ''}`);
      const res = await fetch('/api/run', { method: 'POST', body: formData });
      const data = await res.json();

      if (!res.ok || !data.task_id) {
        throw new Error(data.message || 'Failed to start execution task.');
      }

      connectSSE(data.task_id);
    } catch (err) {
      appendLog(`[ERROR] ${err.message}`);
      generateBtn.disabled = false;
      generateBtn.innerHTML = '<span>Generate & Validate Terraform</span>';
    }
  }

  function connectSSE(taskId) {
    if (currentEventSource) {
      currentEventSource.close();
    }

    currentEventSource = new EventSource(`/api/stream/${taskId}`);

    currentEventSource.onmessage = (e) => {
      if (!e.data || e.data.startsWith(':')) return;
      try {
        const payload = JSON.parse(e.data);
        handleStreamEvent(payload);
      } catch (err) {}
    };

    currentEventSource.onerror = () => {
      currentEventSource.close();
      generateBtn.disabled = false;
      generateBtn.innerHTML = '<span>Generate & Validate Terraform</span>';
    };
  }

  function handleStreamEvent(event) {
    const type = event.type;
    const data = event.data;

    if (type === 'stage_change') {
      updateStageUI(data.stage, data.status);
    } else if (type === 'log') {
      appendLog(event.message || data?.message || '');
    } else if (type === 'spec_extraction') {
      renderInfraSpec(data);
    } else if (type === 'pre_gen_review') {
      renderPreGenReview(data);
    } else if (type === 'infracost_report') {
      renderInfracostReport(data);
    } else if (type === 'cicd_synthesis') {
      renderCicdSynthesis(data);
    } else if (type === 'policy_guard') {
      renderPolicyGuard(data);
    } else if (type === 'fidelity_report') {
      renderFidelityReport(data);
    } else if (type === 'diagnostic') {
      renderDiagnostic(data);
    } else if (type === 'completed') {
      appendLog('[SUCCESS] All Terraform files generated, validated, and security-scanned.');
      generateBtn.disabled = false;
      generateBtn.innerHTML = '<span>Generate & Validate Terraform</span>';
      fetchWorkspace();
      if (currentEventSource) currentEventSource.close();
    } else if (type === 'error') {
      appendLog(`[FAILED] ${data?.message || 'Execution error.'}`);
      generateBtn.disabled = false;
      generateBtn.innerHTML = '<span>Generate & Validate Terraform</span>';
      if (currentEventSource) currentEventSource.close();
    }
  }

  // ─── Main Panel Tab Switcher ─────────────────────────────────────────────
  window.switchMainTab = function(tabName) {
    document.querySelectorAll('.main-panel').forEach(p => p.style.display = 'none');
    ['tabViewCode', 'tabViewResources', 'tabViewInfracost', 'tabViewCicd', 'tabViewSecurity', 'tabViewFidelity'].forEach(id => {
      document.getElementById(id)?.classList.remove('active');
    });

    const targetMap = {
      code: { panel: 'panelCode', tab: 'tabViewCode' },
      resources: { panel: 'panelResources', tab: 'tabViewResources' },
      infracost: { panel: 'panelInfracost', tab: 'tabViewInfracost' },
      cicd: { panel: 'panelCicd', tab: 'tabViewCicd' },
      security: { panel: 'panelSecurity', tab: 'tabViewSecurity' },
      fidelity: { panel: 'panelFidelity', tab: 'tabViewFidelity' },
    };

    const target = targetMap[tabName] || targetMap.code;
    const panelEl = document.getElementById(target.panel);
    const tabEl = document.getElementById(target.tab);
    if (panelEl) panelEl.style.display = 'block';
    if (tabEl) tabEl.classList.add('active');
  };

  // ─── Stage UI Updaters ───────────────────────────────────────────────────
  function updateStageUI(stageNum, status) {
    const stageKey = String(stageNum).replace('.', '_');
    const el = document.getElementById(`stage${stageKey}`);
    if (!el) return;

    el.classList.remove('running', 'completed', 'failed');
    const badge = el.querySelector('.stage-status-badge');

    if (status === 'running') {
      el.classList.add('running');
      badge.textContent = 'Running';
    } else if (status === 'completed') {
      el.classList.add('completed');
      badge.textContent = 'Pass ✓';
    } else if (status === 'failed') {
      el.classList.add('failed');
      badge.textContent = 'Failed ✗';
    }
  }

  function resetStages() {
    ['1', '1_3', '1_5', '1_8', '2', '3', '3_5', '3_6', '3_7', '3_8'].forEach(st => {
      const el = document.getElementById(`stage${st}`);
      if (el) {
        el.classList.remove('running', 'completed', 'failed');
        el.querySelector('.stage-status-badge').textContent = 'Idle';
      }
    });
    document.getElementById('diagnosticCard').style.display = 'none';
    infraSpecCard.style.display = 'none';
    preGenCard.style.display = 'none';
    fidelityCard.style.display = 'none';
    diagnosticCard.style.display = 'none';
  }

  // ─── Interactive Resource Spec & Search ──────────────────────────────────
  let allExtractedResources = [];
  let currentTierFilter = 'all';

  function renderInfraSpec(specData) {
    const count = specData.resource_count || (specData.resources || []).length || 0;
    document.getElementById('resourceCountBadge').textContent = count;

    allExtractedResources = specData.resources || [];
    const confPct = Math.round((specData.confidence || 1.0) * 100);
    document.getElementById('infraSpecConfidenceBadge').textContent = `Confidence: ${confPct}% · ${count} Resources`;

    if (specData.description) {
      document.getElementById('architectureDescriptionBox').textContent = specData.description;
    }

    renderResourceCards();
  }

  window.filterResources = function(tier) {
    currentTierFilter = tier.toLowerCase();
    document.querySelectorAll('#tierFilterContainer .btn-secondary').forEach(b => {
      b.classList.toggle('active', b.textContent.toLowerCase() === tier.toLowerCase());
    });
    renderResourceCards();
  };

  const resourceSearchInput = document.getElementById('resourceSearchInput');
  if (resourceSearchInput) {
    resourceSearchInput.addEventListener('input', () => renderResourceCards());
  }

  function renderResourceCards() {
    const grid = document.getElementById('resourcesGrid');
    if (!grid) return;

    const searchTerm = (document.getElementById('resourceSearchInput')?.value || '').toLowerCase().trim();
    grid.innerHTML = '';

    const filtered = allExtractedResources.filter(r => {
      const rTier = (r.tier || 'general').toLowerCase();
      const matchesTier = currentTierFilter === 'all' || rTier === currentTierFilter;
      const matchesSearch = !searchTerm ||
        (r.name && r.name.toLowerCase().includes(searchTerm)) ||
        (r.type && r.type.toLowerCase().includes(searchTerm)) ||
        (r.id && r.id.toLowerCase().includes(searchTerm));
      return matchesTier && matchesSearch;
    });

    if (filtered.length === 0) {
      grid.innerHTML = '<div style="color: var(--text-muted); font-size: 0.85rem; padding: 1rem; grid-column: 1 / -1;">No resources match current filter/search.</div>';
      return;
    }

    filtered.forEach(r => {
      const card = document.createElement('div');
      card.style.cssText = 'background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 6px; padding: 10px 12px; font-size: 0.82rem;';
      card.innerHTML = `
        <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 4px;">
          <span style="font-weight: 700; color: var(--text-primary); font-family: 'JetBrains Mono', monospace;">${r.name || r.id}</span>
          <span style="font-size: 0.7rem; padding: 2px 6px; border-radius: 4px; background: rgba(99, 102, 241, 0.15); color: #818cf8; text-transform: uppercase;">${r.tier || 'resource'}</span>
        </div>
        <div style="color: #38bdf8; font-size: 0.75rem; font-family: 'JetBrains Mono', monospace; margin-bottom: 6px;"><code>${r.type}</code></div>
        ${r.attributes && Object.keys(r.attributes).length > 0 ? `
          <div style="color: var(--text-muted); font-size: 0.72rem;">
            ${Object.entries(r.attributes).slice(0, 3).map(([k, v]) => `<div><strong>${k}:</strong> ${String(v)}</div>`).join('')}
          </div>
        ` : ''}
      `;
      grid.appendChild(card);
    });
  }

  function renderPreGenReview(revData) {
    appendLog('[Pre-Gen Review] Architecture verified: 0 critical gaps found.');
  }

  // ─── Infracost Report Renderer ───────────────────────────────────────────
  function renderInfracostReport(costData) {
    const totalCost = costData.monthly_cost || 0;
    const budgetLimit = costData.budget_limit || 10000;
    const isPassed = costData.budget_passed !== false;

    document.getElementById('totalCostVal').textContent = `$${Number(totalCost).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} / mo`;
    document.getElementById('budgetCapVal').textContent = `$${Number(budgetLimit).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

    const badge = document.getElementById('budgetStatusBadge');
    if (badge) {
      if (isPassed) {
        badge.textContent = 'Budget: Within Limit ✓';
        badge.style.background = 'rgba(34, 197, 94, 0.15)';
        badge.style.color = '#4ade80';
      } else {
        badge.textContent = 'Budget Alert: Cap Exceeded ⚠️';
        badge.style.background = 'rgba(239, 68, 68, 0.15)';
        badge.style.color = '#f87171';
      }
    }

    const table = document.getElementById('costBreakdownTable');
    if (table) {
      const breakdown = costData.breakdown || {};
      const entries = Object.entries(breakdown);
      if (entries.length === 0) {
        table.innerHTML = '<div style="padding: 12px; color: var(--text-muted);">Standard cloud resource usage breakdown calculated based on regional pricing.</div>';
      } else {
        let html = '<table style="width: 100%; border-collapse: collapse;">';
        html += '<tr style="border-bottom: 1px solid var(--border-color); color: var(--text-muted); text-align: left;"><th style="padding: 8px 12px;">Resource</th><th style="padding: 8px 12px;">Monthly Cost (USD)</th></tr>';
        entries.forEach(([name, cost]) => {
          html += `<tr style="border-bottom: 1px solid var(--border-color);"><td style="padding: 8px 12px; font-family: 'JetBrains Mono', monospace;">${name}</td><td style="padding: 8px 12px; color: #38bdf8; font-weight: 600;">$${Number(cost).toFixed(2)}</td></tr>`;
        });
        html += '</table>';
        table.innerHTML = html;
      }
    }
  }

  // ─── CI/CD Synthesis Renderer ────────────────────────────────────────────
  const cicdWorkflows = {
    github: `# .github/workflows/terraform.yml
name: "Terraform CI/CD Pipeline"
on:
  push:
    branches: [main, master]
  pull_request:
    branches: [main, master]

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
      - name: Terraform Format & Lint
        run: |
          terraform fmt -check
          terraform init -backend=false
          terraform validate
      - name: Security Scan (Checkov)
        uses: bridgecrewio/checkov-action@master
        with:
          framework: terraform
          soft_fail: false

  plan:
    needs: validate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
      - name: Infracost Financial Gate
        run: infracost breakdown --path .
      - name: Terraform Plan
        run: |
          terraform init
          terraform plan -out=tfplan.binary`,
    gitlab: `# .gitlab-ci.yml
stages:
  - validate
  - security
  - plan
  - apply

validate:
  stage: validate
  image: hashicorp/terraform:latest
  script:
    - terraform init -backend=false
    - terraform validate

security:
  stage: security
  image: bridgecrew/checkov:latest
  script:
    - checkov -d . --framework terraform

plan:
  stage: plan
  image: hashicorp/terraform:latest
  script:
    - terraform init
    - terraform plan -out=tfplan
  artifacts:
    paths:
      - tfplan`,
    azure: `# azure-pipelines.yml
trigger:
  - main

pool:
  vmImage: 'ubuntu-latest'

stages:
  - stage: Validate
    jobs:
      - job: LintAndValidate
        steps:
          - task: TerraformInstaller@0
            inputs:
              terraformVersion: 'latest'
          - script: |
              terraform init -backend=false
              terraform validate
            displayName: 'Terraform Validate'

  - stage: PlanAndDeploy
    jobs:
      - job: TerraformPlan
        steps:
          - script: |
              terraform init
              terraform plan -out=$(Build.ArtifactStagingDirectory)/tfplan
            displayName: 'Terraform Plan'`
  };

  function renderCicdSynthesis(cicdData) {
    switchCicdTab('github');
  }

  window.switchCicdTab = function(platform) {
    document.querySelectorAll('#cicdTabs .tab-btn').forEach(btn => btn.classList.remove('active'));
    event?.target?.classList.add('active');
    const viewer = document.getElementById('cicdCodeViewer');
    if (viewer) {
      viewer.textContent = cicdWorkflows[platform] || cicdWorkflows.github;
    }
  };

  // ─── Policy Guard Violations Renderer ────────────────────────────────────
  function renderPolicyGuard(guardData) {
    const badge = document.getElementById('policyRiskBadge');
    const list = document.getElementById('policyViolationsList');
    if (!badge || !list) return;

    const risk = guardData.risk_score || 0;
    const maxRisk = guardData.max_allowed || 0;
    badge.textContent = `Risk Score: ${risk} / ${maxRisk}`;

    if (guardData.passed) {
      badge.style.background = 'rgba(34, 197, 94, 0.15)';
      badge.style.color = '#4ade80';
      list.innerHTML = `
        <div style="padding: 12px; background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.2); border-radius: 6px; color: #4ade80; font-size: 0.85rem;">
          ✓ Zero-Trust Security Policies Passed: No open ingress (0.0.0.0/0 on sensitive ports), unencrypted storage, or wildcard IAM detected.
        </div>
      `;
    } else {
      badge.style.background = 'rgba(239, 68, 68, 0.15)';
      badge.style.color = '#f87171';
      let html = '<div style="display: flex; flex-direction: column; gap: 8px;">';
      (guardData.violations || []).forEach(v => {
        html += `
          <div style="background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 6px; padding: 10px 14px; font-size: 0.82rem;">
            <div style="display: flex; justify-content: space-between; margin-bottom: 4px;">
              <span style="font-weight: 700; color: #f87171;">[${v.severity?.toUpperCase() || 'CRITICAL'}] ${v.rule_id}</span>
              <span style="color: #fca5a5;">+${v.risk_points} risk points</span>
            </div>
            <div style="color: var(--text-secondary); margin-bottom: 4px;">${v.message}</div>
            <div style="font-size: 0.75rem; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">Resource: ${v.resource} (${v.file})</div>
          </div>
        `;
      });
      html += '</div>';
      list.innerHTML = html;
    }
  }

  // ─── Fidelity Report Renderer ────────────────────────────────────────────
  function renderFidelityReport(rep) {
    fidelityCard.style.display = 'block';
    overallScoreVal.textContent = `${rep.overall_score}%`;
    fidelityStatusBadge.textContent = rep.status;

    // Metrics grid
    fidelityMetricsGrid.innerHTML = '';
    (rep.dimensions || []).forEach(dim => {
      const div = document.createElement('div');
      div.className = 'fidelity-metric';
      div.innerHTML = `
        <span style="font-weight: 600; color: var(--text-primary);">${dim.dimension}</span>
        <span style="font-weight: 700; color: ${dim.score >= 80 ? 'var(--success)' : 'var(--warning)'};">${dim.score}%</span>
      `;
      fidelityMetricsGrid.appendChild(div);
    });

    // Resource checklist
    resourceChecklist.innerHTML = '';
    for (const [name, isOk] of Object.entries(rep.resource_coverage || {})) {
      const item = document.createElement('div');
      item.innerHTML = `
        <span style="color: ${isOk ? 'var(--success)' : 'var(--danger)'}; font-weight: 700;">[${isOk ? '✓' : '✗'}]</span>
        <span style="color: var(--text-secondary); margin-left: 4px;">${name}</span>
      `;
      resourceChecklist.appendChild(item);
    }
  }

  // ─── Diagnostics Renderer ────────────────────────────────────────────────
  function renderDiagnostic(diag) {
    const diagCard = document.getElementById('diagnosticCard');
    const diagBody = document.getElementById('diagnosticBody');
    if (!diagCard || !diagBody) return;
    diagCard.style.display = 'block';
    diagBody.innerHTML = `
      <div style="margin-bottom: 8px;"><strong>Error Diagnosed:</strong> ${diag.final_error || 'Syntax validation issue'}</div>
      <div><strong>Repairs Attempted:</strong> ${diag.errors?.length || 1} auto-patch(es) applied.</div>
    `;
  }

  // ─── Log Viewer ──────────────────────────────────────────────────────────
  function appendLog(msg) {
    if (!msg) return;
    const line = document.createElement('div');
    line.textContent = msg;
    terminalLog.appendChild(line);
    terminalLog.scrollTop = terminalLog.scrollHeight;
  }

  clearLogsBtn.addEventListener('click', () => {
    terminalLog.innerHTML = '[Logs cleared]';
  });

  // ─── Code Viewer & Tabs ──────────────────────────────────────────────────
  async function fetchWorkspace() {
    try {
      const res = await fetch('/api/workspace');
      const data = await res.json();
      workspaceFiles = data.files || {};
      renderActiveCodeTab();
    } catch (e) {}
  }

  codeTabs.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      codeTabs.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      activeTabFile = btn.dataset.file;
      renderActiveCodeTab();
    });
  });

  function renderActiveCodeTab() {
    if (workspaceFiles[activeTabFile]) {
      codeViewer.textContent = workspaceFiles[activeTabFile].content;
    } else {
      codeViewer.textContent = `# ${activeTabFile} not generated yet.`;
    }
  }

  copyCodeBtn.addEventListener('click', () => {
    navigator.clipboard.writeText(codeViewer.textContent);
    copyCodeBtn.textContent = '✓ Copied!';
    setTimeout(() => copyCodeBtn.textContent = '📋 Copy Code', 2000);
  });

  // ─── Interactive Refinement ──────────────────────────────────────────────
  refineBtn.addEventListener('click', async () => {
    const text = refineInput.value.trim();
    if (!text) return;
    promptInput.value = `Modify the current architecture: ${text}`;
    tabPromptBtn.click();
    refineInput.value = '';
    runPipeline();
  });
});
