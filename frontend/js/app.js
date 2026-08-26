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
    infraSpecCard.style.display = 'none';
    preGenCard.style.display = 'none';
    fidelityCard.style.display = 'none';
    diagnosticCard.style.display = 'none';
  }

  function renderInfraSpec(specData) {
    infraSpecCard.style.display = 'block';
    const confPct = Math.round((specData.confidence || 1.0) * 100);
    infraSpecConfidenceBadge.textContent = `Confidence: ${confPct}% · ${specData.resource_count || 0} Resources`;
    if (confPct < 80) {
      infraSpecConfidenceBadge.style.background = 'rgba(245, 158, 11, 0.15)';
      infraSpecConfidenceBadge.style.color = '#f59e0b';
    } else {
      infraSpecConfidenceBadge.style.background = 'rgba(99, 102, 241, 0.15)';
      infraSpecConfidenceBadge.style.color = '#818cf8';
    }
    infraSpecBody.textContent = specData.summary || 'Specification validated successfully.';
  }

  function renderPreGenReview(revData) {
    preGenCard.style.display = 'block';
    preGenBody.textContent = revData.card || 'Pre-generation review passed.';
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
    diagnosticCard.style.display = 'block';
    diagnosticBody.innerHTML = `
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
    setTimeout(() => copyCodeBtn.textContent = '📋 Copy', 2000);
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
