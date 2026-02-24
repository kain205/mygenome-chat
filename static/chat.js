/* chat.js — Upload, build progress, SSE chat, tooltips */

// ── State ─────────────────────────────────────────────────────────────────────
let sessionId = null;
let isStreaming = false;
const tooltipEl = document.getElementById('tooltip');
let tooltipCache = {};
let activeTooltipTimer = null;

// ── Init ──────────────────────────────────────────────────────────────────────
(async function init() {
  // Check DB status first
  try {
    const res = await fetch('/db/status');
    const data = await res.json();
    const statusEl = document.getElementById('db-status');

    if (data.ready) {
      // DB exists → show chat
      const mv = data.stats?.my_variants?.toLocaleString() || '?';
      statusEl.textContent = `✓ ${mv} annotated variants`;
      statusEl.className = 'db-status ready';
      showChatScreen();
    } else if (data.building) {
      // Build in progress (page refreshed during build)
      statusEl.textContent = '⏳ Building…';
      statusEl.className = 'db-status loading';
      showSetupScreen();
      activateBuildStep();
      startBuild();
    } else {
      // No DB → show upload
      statusEl.textContent = 'Setup required';
      statusEl.className = 'db-status error';
      showSetupScreen();
    }
  } catch (e) {
    document.getElementById('db-status').textContent = '⚠ Server error';
    document.getElementById('db-status').className = 'db-status error';
  }

  // Tooltip dismiss
  document.addEventListener('click', e => {
    if (!e.target.classList.contains('source-chip')) hideTooltip();
  });
  document.addEventListener('scroll', hideTooltip, { capture: true });
})();


// ── Screen switching ──────────────────────────────────────────────────────────
function showSetupScreen() {
  document.getElementById('setup-screen').style.display = '';
  document.getElementById('chat-window').style.display = 'none';
  document.getElementById('input-area').style.display = 'none';
  initDropZone();
}

function showChatScreen() {
  document.getElementById('setup-screen').style.display = 'none';
  document.getElementById('chat-window').style.display = '';
  document.getElementById('input-area').style.display = '';
  initSession();
}

async function initSession() {
  if (sessionId) return;
  try {
    const res = await fetch('/session/new');
    const data = await res.json();
    sessionId = data.session_id;
  } catch (e) {
    sessionId = 'default';
  }
}


// ═══ UPLOAD LOGIC ═════════════════════════════════════════════════════════════

function initDropZone() {
  const zone = document.getElementById('drop-zone');
  const fileInput = document.getElementById('file-input');
  if (!zone) return;

  // Click to browse
  zone.addEventListener('click', (e) => {
    if (e.target.tagName !== 'INPUT') fileInput.click();
  });

  // Drag events
  zone.addEventListener('dragover', (e) => {
    e.preventDefault();
    zone.classList.add('drag-over');
  });
  zone.addEventListener('dragleave', () => {
    zone.classList.remove('drag-over');
  });
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    const file = e.dataTransfer.files[0];
    if (file) handleFileUpload(file);
  });

  // File input change
  fileInput.addEventListener('change', () => {
    if (fileInput.files[0]) handleFileUpload(fileInput.files[0]);
  });
}

async function handleFileUpload(file) {
  const dropZone = document.getElementById('drop-zone');
  const progressEl = document.getElementById('upload-progress');
  const filenameEl = document.getElementById('upload-filename');
  const sizeEl = document.getElementById('upload-size');
  const barEl = document.getElementById('upload-bar');
  const statusEl = document.getElementById('upload-status');

  // Show progress, hide drop zone
  dropZone.style.display = 'none';
  progressEl.style.display = '';
  filenameEl.textContent = file.name;
  sizeEl.textContent = (file.size / 1_048_576).toFixed(1) + ' MB';
  barEl.style.width = '0%';
  statusEl.textContent = 'Uploading…';

  const formData = new FormData();
  formData.append('file', file);

  try {
    // Use XMLHttpRequest for upload progress
    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/upload');

      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          const pct = (e.loaded / e.total * 100).toFixed(0);
          barEl.style.width = pct + '%';
          statusEl.textContent = `Uploading… ${pct}%`;
        }
      };

      xhr.onload = () => {
        if (xhr.status === 200) {
          const data = JSON.parse(xhr.responseText);
          barEl.style.width = '100%';
          barEl.classList.add('complete');
          statusEl.textContent = `✓ Uploaded ${data.filename} (${data.size_mb} MB)`;
          resolve();
        } else {
          const err = JSON.parse(xhr.responseText);
          reject(new Error(err.error || 'Upload failed'));
        }
      };

      xhr.onerror = () => reject(new Error('Network error'));
      xhr.send(formData);
    });

    // Mark upload step done, activate build step
    document.getElementById('upload-step').classList.remove('active');
    document.getElementById('upload-step').classList.add('done');
    document.getElementById('upload-step').querySelector('.step-number').textContent = '✓';

    // Short delay then start build
    await new Promise(r => setTimeout(r, 800));
    activateBuildStep();
    startBuild();

  } catch (err) {
    barEl.style.width = '100%';
    barEl.style.background = 'var(--error)';
    statusEl.textContent = `⚠ ${err.message}`;
    statusEl.style.color = 'var(--error)';
  }
}


// ═══ BUILD LOGIC ══════════════════════════════════════════════════════════════

function activateBuildStep() {
  const buildStep = document.getElementById('build-step');
  buildStep.classList.add('active');
}

function startBuild() {
  const logEl = document.getElementById('build-log');
  const statusEl = document.getElementById('db-status');
  statusEl.textContent = '⏳ Building…';
  statusEl.className = 'db-status loading';

  let currentStep = 0;

  const eventSource = new EventSource('/build');

  eventSource.onmessage = (event) => {
    const data = JSON.parse(event.data);

    if (data.type === 'log') {
      const msg = data.message;

      // Append to log
      logEl.textContent += msg + '\n';
      logEl.scrollTop = logEl.scrollHeight;

      // Detect step transitions from log messages like "[1/6]", "[2/6]", etc.
      const stepMatch = msg.match(/\[(\d)\/6\]/);
      if (stepMatch) {
        const step = parseInt(stepMatch[1]);
        updateBuildStep(step, currentStep);
        currentStep = step;
      }

      // Detect completion
      if (msg.includes('BUILD_COMPLETE')) {
        eventSource.close();
        onBuildComplete();
      }

      // Detect error
      if (msg.includes('BUILD_ERROR')) {
        eventSource.close();
        onBuildError(msg.replace('BUILD_ERROR: ', ''));
      }

    } else if (data.type === 'done') {
      eventSource.close();
      // Check if we already handled completion via BUILD_COMPLETE message
    }
  };

  eventSource.onerror = () => {
    eventSource.close();
    // Could be a normal close after done, check DB status
    checkBuildResult();
  };
}

function updateBuildStep(newStep, oldStep) {
  // Mark previous step as done
  if (oldStep > 0) {
    const prevEl = document.querySelector(`.build-step-item[data-step="${oldStep}"]`);
    if (prevEl) {
      prevEl.classList.remove('active');
      prevEl.classList.add('done');
      prevEl.querySelector('.build-step-icon').textContent = '✓';
    }
  }

  // Mark new step as active
  const el = document.querySelector(`.build-step-item[data-step="${newStep}"]`);
  if (el) {
    el.classList.add('active');
    el.querySelector('.build-step-icon').textContent = '⚙️';
  }
}

async function onBuildComplete() {
  // Mark all steps done
  document.querySelectorAll('.build-step-item').forEach(el => {
    el.classList.remove('active');
    el.classList.add('done');
    el.querySelector('.build-step-icon').textContent = '✓';
  });

  const statusEl = document.getElementById('db-status');

  // Fetch DB stats
  try {
    const res = await fetch('/db/status');
    const data = await res.json();
    if (data.ready) {
      const mv = data.stats?.my_variants?.toLocaleString() || '?';
      statusEl.textContent = `✓ ${mv} annotated variants`;
      statusEl.className = 'db-status ready';
    }
  } catch (e) {
    statusEl.textContent = '✓ Built';
    statusEl.className = 'db-status ready';
  }

  // Transition to chat after a brief pause
  await new Promise(r => setTimeout(r, 1500));
  showChatScreen();
}

function onBuildError(errorMsg) {
  const errorEl = document.getElementById('build-error');
  const errorMsgEl = document.getElementById('build-error-msg');
  errorEl.style.display = '';
  errorMsgEl.textContent = `⚠ ${errorMsg}`;

  document.getElementById('db-status').textContent = '⚠ Build failed';
  document.getElementById('db-status').className = 'db-status error';

  // Mark current active step as error
  document.querySelectorAll('.build-step-item.active').forEach(el => {
    el.classList.remove('active');
    el.classList.add('error');
    el.querySelector('.build-step-icon').textContent = '✗';
  });
}

async function checkBuildResult() {
  try {
    const res = await fetch('/db/status');
    const data = await res.json();
    if (data.ready) {
      onBuildComplete();
    }
  } catch (e) {
    // ignore
  }
}


// ═══ CHAT INPUT ═══════════════════════════════════════════════════════════════

function handleKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendQuestion();
  }
}

function autoResize(el) {
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 150) + 'px';
}

function sendSuggestion(btn) {
  const input = document.getElementById('question-input');
  input.value = btn.textContent.trim();
  sendQuestion();
}

async function sendQuestion() {
  if (isStreaming) return;
  const input = document.getElementById('question-input');
  const question = input.value.trim();
  if (!question) return;

  input.value = '';
  input.style.height = 'auto';

  appendUserMessage(question);
  await streamAnswer(question);
}


// ── Message rendering ─────────────────────────────────────────────────────────
function appendUserMessage(text) {
  const el = createMessageEl('user');
  el.querySelector('.message-content').textContent = text;
  document.getElementById('messages').appendChild(el);
  scrollToBottom();
}

function createMessageEl(role) {
  const wrapper = document.createElement('div');
  wrapper.className = `message ${role}-message`;

  const avatar = document.createElement('div');
  avatar.className = `avatar ${role === 'user' ? 'user-avatar' : 'ai-avatar'}`;
  avatar.textContent = role === 'user' ? '👤' : '🧬';

  const content = document.createElement('div');
  content.className = 'message-content';

  wrapper.appendChild(avatar);
  wrapper.appendChild(content);
  return wrapper;
}

function appendAssistantMessage() {
  const el = createMessageEl('assistant');
  document.getElementById('messages').appendChild(el);
  scrollToBottom();
  return el.querySelector('.message-content');
}

function scrollToBottom() {
  const cw = document.getElementById('chat-window');
  cw.scrollTop = cw.scrollHeight;
}


// ── Streaming ─────────────────────────────────────────────────────────────────
async function streamAnswer(question) {
  isStreaming = true;
  document.getElementById('send-btn').disabled = true;

  const contentEl = appendAssistantMessage();

  const cursorEl = document.createElement('span');
  cursorEl.className = 'cursor';
  contentEl.appendChild(cursorEl);

  let rawText = '';
  let sources = [];
  let sqlShown = false;

  try {
    const response = await fetch('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, session_id: sessionId })
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const raw = line.slice(6).trim();
        if (raw === '[DONE]') break;

        let chunk;
        try { chunk = JSON.parse(raw); } catch { continue; }

        if (chunk.type === 'text') {
          rawText += chunk.text;
          contentEl.innerHTML = '';
          renderMarkdown(contentEl, rawText);
          contentEl.appendChild(cursorEl);
          scrollToBottom();

        } else if (chunk.type === 'sql') {
          if (!sqlShown) {
            const sqlContainer = document.createElement('div');
            sqlContainer.innerHTML = `<div class="sql-label">Running SQL query…</div>`;
            contentEl.before(sqlContainer);
            sqlShown = true;
          }

        } else if (chunk.type === 'sources') {
          sources = chunk.sources || [];

        } else if (chunk.type === 'error') {
          rawText += `\n\n⚠️ Error: ${chunk.message}`;
          contentEl.innerHTML = '';
          renderMarkdown(contentEl, rawText);
        }
      }
    }

  } catch (err) {
    rawText += `\n\n⚠️ Connection error: ${err.message}`;
  }

  contentEl.innerHTML = '';
  renderMarkdown(contentEl, rawText, sources);
  scrollToBottom();

  isStreaming = false;
  document.getElementById('send-btn').disabled = false;
  document.getElementById('question-input').focus();
}


// ── Markdown → HTML ───────────────────────────────────────────────────────────
function renderMarkdown(el, text, sources = []) {
  // 1. Extract [src:rsid:type] markers into safe placeholders
  const chips = [];
  const withPlaceholders = text.replace(
    /\[src:([^:\]]+):([^\]]+)\]/g,
    (_, rsid, type) => {
      const idx = chips.length;
      const label = chipLabel(type);
      chips.push({ rsid: rsid.toLowerCase(), type: type.toLowerCase(), label });
      return `XCHIP${idx}X`;
    }
  );

  // 2. Escape HTML, then apply all markdown transforms
  let html = escapeHtml(withPlaceholders)
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, '<em>$1</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/^### (.+)$/gm, '<h4>$1</h4>')
    .replace(/^## (.+)$/gm, '<h3>$1</h3>')
    .replace(/^\s*[•\-\*] (.+)$/gm, '<li>$1</li>')
    .replace(/^\d+\. (.+)$/gm, '<li>$1</li>')
    .replace(/\n{2,}/g, '</p><p>')
    .replace(/\n/g, '<br>');

  html = html.replace(/(<li>.*?<\/li>)(\s*<li>)/gs, '$1$2');
  html = '<p>' + html + '</p>';
  html = html.replace(/(<li>(?:.*?<\/li>)+)/gs, '<ul>$1</ul>');
  html = html.replace(/<p>\s*<\/p>/g, '');

  // 3. Inject chip HTML LAST — after all regex processing is done
  chips.forEach((chip, i) => {
    html = html.replace(`XCHIP${i}X`,
      `<span class="source-chip chip-${chip.type}" data-rsid="${chip.rsid}" data-type="${chip.type}" onmouseenter="showTooltip(event,this)" onmouseleave="scheduleHideTooltip()">${chip.label}</span>`
    );
  });

  el.innerHTML = html;
}

function escapeHtml(str) {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function chipLabel(type) {
  const labels = {
    clinpgx: '💊 ClinPGx',
    clinvar: '🔬 ClinVar',
    snpedia: '📖 SNPedia'
  };
  return labels[type.toLowerCase()] || type.toUpperCase();
}


// ── Tooltip ───────────────────────────────────────────────────────────────────
async function showTooltip(event, chipEl) {
  clearTimeout(activeTooltipTimer);
  const rsid = chipEl.dataset.rsid;
  const type = chipEl.dataset.type;
  const cacheKey = `${rsid}:${type}`;

  tooltipEl.style.display = 'block';
  tooltipEl.innerHTML = `<div class="tooltip-loading">Loading…</div>`;
  positionTooltip(event);

  if (!tooltipCache[cacheKey]) {
    try {
      const res = await fetch(`/source/${rsid}/${type}`);
      tooltipCache[cacheKey] = await res.json();
    } catch (e) {
      tooltipCache[cacheKey] = { error: 'Could not load data' };
    }
  }

  tooltipEl.innerHTML = renderTooltip(rsid, type, tooltipCache[cacheKey]);
  positionTooltip(event);
}

function scheduleHideTooltip() {
  activeTooltipTimer = setTimeout(hideTooltip, 300);
}

function hideTooltip() {
  tooltipEl.style.display = 'none';
}

function positionTooltip(event) {
  const x = event.clientX;
  const y = event.clientY;
  const tw = tooltipEl.offsetWidth || 300;
  const th = tooltipEl.offsetHeight || 150;
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  let left = x + 14;
  let top = y - 10;

  if (left + tw > vw - 10) left = x - tw - 14;
  if (top + th > vh - 10) top = vh - th - 10;
  if (top < 10) top = 10;

  tooltipEl.style.left = left + 'px';
  tooltipEl.style.top = top + 'px';
}

function renderTooltip(rsid, type, data) {
  if (data.error) return `<div class="tooltip-loading">⚠ ${data.error}</div>`;

  if (type === 'clinpgx') return renderClinPGxTooltip(rsid, data);
  if (type === 'clinvar') return renderClinVarTooltip(rsid, data);
  if (type === 'snpedia') return renderSNPediaTooltip(rsid, data);
  return `<div class="tooltip-loading">Unknown type: ${type}</div>`;
}

function renderClinPGxTooltip(rsid, data) {
  const rows = data.rows || [];
  if (!rows.length) return `<h4>💊 ClinPGx — ${rsid}</h4><div class="tooltip-loading">No data found</div>`;

  const genotype = rows[0].genotype || '—';
  let html = `<h4>💊 ClinPGx — ${rsid}</h4>`;
  html += tooltipRow('Genotype', genotype);

  const byDrug = {};
  for (const r of rows) {
    const drug = r.chemicals || '—';
    if (!byDrug[drug]) byDrug[drug] = [];
    byDrug[drug].push(r);
  }

  for (const [drug, entries] of Object.entries(byDrug)) {
    html += `<div style="margin-top:8px;border-top:1px solid var(--border);padding-top:6px">`;
    html += tooltipRow('Drug', drug);
    html += tooltipRow('Gene', entries[0].gene || '—');
    html += tooltipRow('Effect', entries[0].interaction_type || '—');
    const lvl = entries[0].evidence_level || '—';
    html += tooltipRow('Evidence', `<span class="evidence-${lvl}">${lvl}</span>`);
    if (entries[0].phenotypes) html += tooltipRow('Phenotype', entries[0].phenotypes);
    html += '</div>';
  }

  html += `<div style="margin-top:8px;font-size:11px;color:var(--text-muted)">
    <a href="https://cpicpgx.org/" target="_blank">ClinPGx ↗</a>
  </div>`;
  return html;
}

function renderClinVarTooltip(rsid, data) {
  const d = data.data;
  if (!d) return `<h4>🔬 ClinVar — ${rsid}</h4><div class="tooltip-loading">No data found</div>`;

  let html = `<h4>🔬 ClinVar — ${rsid}</h4>`;
  html += tooltipRow('Genotype', d.genotype || '—');
  html += tooltipRow('Gene', d.gene || '—');
  html += tooltipRow('Significance', d.clnsig || '—');
  if (d.disease) html += tooltipRow('Disease', truncate(d.disease, 80));

  if (d.pmids) {
    const pmids = d.pmids.split(',').slice(0, 3);
    const links = pmids.map(p => `<a href="https://pubmed.ncbi.nlm.nih.gov/${p.trim()}" target="_blank">PMID:${p.trim()} ↗</a>`).join(' ');
    html += tooltipRow('Papers', links);
  }

  html += `<div style="margin-top:8px;font-size:11px;color:var(--text-muted)">
    <a href="https://www.ncbi.nlm.nih.gov/snp/${rsid}" target="_blank">dbSNP ↗</a> &nbsp;
    <a href="https://www.ncbi.nlm.nih.gov/clinvar/?term=${rsid}" target="_blank">ClinVar ↗</a>
  </div>`;
  return html;
}

function renderSNPediaTooltip(rsid, data) {
  const d = data.data;
  if (!d) return `<h4>📖 SNPedia — ${rsid}</h4><div class="tooltip-loading">No data found</div>`;

  let html = `<h4>📖 SNPedia — ${rsid}</h4>`;
  html += tooltipRow('Genotype', d.genotype || '—');
  if (d.gene) html += tooltipRow('Gene', d.gene);
  if (d.magnitude !== null && d.magnitude !== undefined)
    html += tooltipRow('Magnitude', `${d.magnitude}/10`);
  if (d.repute) html += tooltipRow('Repute', d.repute);
  if (d.summary) html += tooltipRow('Summary', truncate(d.summary, 120));

  if (d.pmids) {
    const pmids = d.pmids.split(',').slice(0, 2);
    const links = pmids.map(p => `<a href="https://pubmed.ncbi.nlm.nih.gov/${p.trim()}" target="_blank">PMID:${p.trim()} ↗</a>`).join(' ');
    html += tooltipRow('Papers', links);
  }

  html += `<div style="margin-top:8px;font-size:11px;color:var(--text-muted)">
    <a href="https://snpedia.com/index.php/${rsid}" target="_blank">SNPedia ↗</a>
  </div>`;
  return html;
}

function tooltipRow(label, value) {
  return `<div class="tooltip-row">
    <span class="tooltip-label">${label}</span>
    <span class="tooltip-value">${value}</span>
  </div>`;
}

function truncate(str, n) {
  return str && str.length > n ? str.slice(0, n) + '…' : (str || '');
}
