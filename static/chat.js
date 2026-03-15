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
    if (!e.target.closest('.source-link')) hideTooltip();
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

  const msgBody = document.createElement('div');
  msgBody.className = 'message-body';

  // Steps container (only used for assistant messages)
  if (role === 'assistant') {
    const stepsContainer = document.createElement('div');
    stepsContainer.className = 'steps-container';
    msgBody.appendChild(stepsContainer);
  }

  const content = document.createElement('div');
  content.className = 'message-content';

  msgBody.appendChild(content);
  wrapper.appendChild(avatar);
  wrapper.appendChild(msgBody);
  return wrapper;
}

function appendAssistantMessage() {
  const el = createMessageEl('assistant');
  document.getElementById('messages').appendChild(el);
  scrollToBottom();
  return {
    contentEl: el.querySelector('.message-content'),
    stepsEl: el.querySelector('.steps-container'),
    bodyEl: el.querySelector('.message-body'),
  };
}

function scrollToBottom() {
  const cw = document.getElementById('chat-window');
  cw.scrollTop = cw.scrollHeight;
}


// ── Step indicator helpers ─────────────────────────────────────────────────────
const STEP_ICONS = {
  thinking: '🧠',
  querying: '🔍',
  analyzing: '📊',
  writing: '✍️',
};

function renderStep(stepsEl, step, label) {
  // Mark the previous active step as done
  const prev = stepsEl.querySelector('.step-item.active');
  if (prev) {
    prev.classList.remove('active');
    prev.classList.add('done');
    prev.querySelector('.step-icon').textContent = '✓';
  }

  // Create new step
  const el = document.createElement('div');
  el.className = 'step-item active';
  el.dataset.step = step;
  el.innerHTML = `<span class="step-icon">${STEP_ICONS[step] || '⏳'}</span><span class="step-label">${label}</span>`;
  stepsEl.appendChild(el);
}

function finalizeSteps(stepsEl) {
  const active = stepsEl.querySelector('.step-item.active');
  if (active) {
    active.classList.remove('active');
    active.classList.add('done');
    active.querySelector('.step-icon').textContent = '✓';
  }
}

// ── SQL toggle helper ─────────────────────────────────────────────────────────
function renderSqlToggle(bodyEl, sqlEvents) {
  if (!sqlEvents.length) return;

  const details = document.createElement('details');
  details.className = 'sql-toggle';

  const summary = document.createElement('summary');
  summary.innerHTML = `🔍 SQL Queries (${sqlEvents.length})`;
  details.appendChild(summary);

  for (const sql of sqlEvents) {
    const queryDiv = document.createElement('div');
    queryDiv.className = 'sql-query';
    queryDiv.textContent = sql.query;
    details.appendChild(queryDiv);

    if (sql.result) {
      const resultDiv = document.createElement('div');
      resultDiv.className = 'sql-result';
      const resultText = typeof sql.result === 'string'
        ? sql.result
        : JSON.stringify(sql.result, null, 2);
      resultDiv.textContent = resultText;
      details.appendChild(resultDiv);
    }
  }

  bodyEl.appendChild(details);
}

// ── Streaming ─────────────────────────────────────────────────────────────────
async function streamAnswer(question) {
  isStreaming = true;
  document.getElementById('send-btn').disabled = true;

  const { contentEl, stepsEl, bodyEl } = appendAssistantMessage();

  const cursorEl = document.createElement('span');
  cursorEl.className = 'cursor';
  contentEl.appendChild(cursorEl);

  let rawText = '';
  let sources = [];
  let sqlEvents = [];
  let sourceMap = {};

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

        if (chunk.type === 'step') {
          renderStep(stepsEl, chunk.step, chunk.label);
          scrollToBottom();

        } else if (chunk.type === 'text') {
          rawText += chunk.text;
          // Batch markdown re-renders to avoid O(n²) on every token
          if (!contentEl._renderPending) {
            contentEl._renderPending = true;
            requestAnimationFrame(() => {
              contentEl._renderPending = false;
              contentEl.innerHTML = '';
              renderMarkdown(contentEl, rawText, [], sourceMap);
              contentEl.appendChild(cursorEl);
              scrollToBottom();
            });
          }

        } else if (chunk.type === 'sql') {
          sqlEvents.push(chunk);

        } else if (chunk.type === 'sources') {
          sources = chunk.sources || [];
          // Build source map for URL lookup
          for (const s of sources) {
            sourceMap[`${s.rsid}:${s.type}`] = s;
          }

        } else if (chunk.type === 'error') {
          rawText += `\n\n⚠️ Error: ${chunk.message}`;
          contentEl.innerHTML = '';
          renderMarkdown(contentEl, rawText, [], sourceMap);
        }
      }
    }

  } catch (err) {
    rawText += `\n\n⚠️ Connection error: ${err.message}`;
  }

  // Final render
  finalizeSteps(stepsEl);
  contentEl.innerHTML = '';
  renderMarkdown(contentEl, rawText, sources, sourceMap);
  renderSqlToggle(bodyEl, sqlEvents);
  scrollToBottom();

  isStreaming = false;
  document.getElementById('send-btn').disabled = false;
  document.getElementById('question-input').focus();
}


// ── Markdown → HTML ───────────────────────────────────────────────────────────
function renderMarkdown(el, text, sources = [], sourceMap = {}) {
  // 1. Extract explicit [src:rsid:type] markers → placeholders
  const chips = [];
  let processed = text.replace(
    /\[src:([^:\]]+):([^\]]+)\]/g,
    (_, rsid, type) => {
      const idx = chips.length;
      const key = `${rsid.toLowerCase()}:${type.toLowerCase()}`;
      const srcInfo = sourceMap[key] || {};
      chips.push({
        rsid: rsid.toLowerCase(),
        type: type.toLowerCase(),
        url: srcInfo.url || '#',
        label: chipTypeLabel(type),
      });
      return `XCHIP${idx}X`;
    }
  );

  // 2. Auto-inject chips for bare rsXXXXX mentions that exist in sourceMap
  const seenRsids = new Set(chips.map(c => c.rsid));
  processed = processed.replace(/\b(rs\d+)\b/gi, (match, rsid) => {
    const lcRsid = rsid.toLowerCase();
    if (seenRsids.has(lcRsid)) return match; // already cited
    for (const type of ['clinpgx', 'clinvar', 'snpedia']) {
      if (sourceMap[`${lcRsid}:${type}`]) {
        const idx = chips.length;
        chips.push({
          rsid: lcRsid,
          type,
          url: sourceMap[`${lcRsid}:${type}`].url || '#',
          label: chipTypeLabel(type),
        });
        seenRsids.add(lcRsid);
        return match + `XCHIP${idx}X`;
      }
    }
    return match;
  });

  // 3. Escape HTML then render with marked.js
  const escaped = escapeHtml(processed);
  marked.use({ gfm: true, breaks: false });
  let html = marked.parse(escaped);

  // 4. Inject SVG chip links LAST — after all parsing is done
  const linkSvg = `<svg class="source-link-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6.5 8.5a3 3 0 0 0 4.2.4l2-2a3 3 0 0 0-4.2-4.2L7.2 4"/><path d="M9.5 7.5a3 3 0 0 0-4.2-.4l-2 2a3 3 0 0 0 4.2 4.2L8.8 12"/></svg>`;
  chips.forEach((chip, i) => {
    const tooltipTitle = `${chip.label} — ${chip.rsid}`;
    html = html.replace(`XCHIP${i}X`,
      `<a class="source-link chip-${chip.type}" href="${chip.url}" target="_blank" rel="noopener" title="${tooltipTitle}" data-rsid="${chip.rsid}" data-type="${chip.type}" onmouseenter="showTooltip(event,this)" onmouseleave="scheduleHideTooltip()" onclick="event.stopPropagation()">${linkSvg}</a>`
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

function chipTypeLabel(type) {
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
    const drug = r.drugs || '—';
    if (!byDrug[drug]) byDrug[drug] = [];
    byDrug[drug].push(r);
  }

  for (const [drug, entries] of Object.entries(byDrug)) {
    html += `<div style="margin-top:8px;border-top:1px solid var(--border);padding-top:6px">`;
    html += tooltipRow('Drug', drug);
    html += tooltipRow('Gene', entries[0].gene || '—');
    html += tooltipRow('Category', entries[0].phenotype_category || '—');
    const lvl = entries[0].evidence_level || '—';
    html += tooltipRow('Evidence', `<span class="evidence-${lvl}">${lvl}</span>`);
    if (entries[0].annotation_text) html += tooltipRow('Annotation', truncate(entries[0].annotation_text, 120));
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
  const stars = d.review_stars != null ? `${'★'.repeat(d.review_stars)}${'☆'.repeat(4 - d.review_stars)} (${d.review_stars}/4)` : '—';
  html += tooltipRow('Review', stars);
  if (d.phenotypes) html += tooltipRow('Disease', truncate(d.phenotypes, 120));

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
  if (d.llm_content) html += tooltipRow('Summary', truncate(d.llm_content, 200));

  const url = d.snpedia_url || `https://snpedia.com/index.php/${rsid}`;
  html += `<div style="margin-top:8px;font-size:11px;color:var(--text-muted)">
    <a href="${url}" target="_blank">SNPedia ↗</a>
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
