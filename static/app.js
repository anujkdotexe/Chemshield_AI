/* ChemShield AI: browser code */

document.addEventListener('DOMContentLoaded', () => {
  const $ = id => document.getElementById(id);

  // The mix behind the results on screen. Chat and PDF download use it.
  const session = { run: null, chatContext: null, auditSummary: null, lastResult: null };

  const formulationInput = $('formulation-input');
  const cardRunBtn       = $('card-run-btn');
  const cardRunLabel     = $('card-run-label');
  const globalRunBtn     = $('global-run-btn');
  const generateSdsBtn   = $('generate-sds-btn');
  const runStatusChip    = $('run-status-chip');
  const charCount        = $('char-count');
  const verdictBanner    = $('verdict-banner');
  const summaryText      = $('summary-text');
  const flagsContainer   = $('flags-container');
  const sdsWrapper       = $('sds-html-wrapper');
  const printSdsBtn      = $('print-sds-btn');
  const traceList        = $('trace-list');
  const chatBox          = $('chat-box');
  const chatInput        = $('chat-input');
  const sendChatBtn      = $('send-chat-btn');
  const contextBanner    = $('context-banner');
  const sdsModal         = $('sds-modal-overlay');
  const modalSdsBody     = $('modal-sds-body');
  const modalPrintBtn    = $('modal-print-btn');
  const missingModal     = $('incomplete-modal-overlay');

  let chatHistory = [];
  let running = false;
  let pendingSheet = null;

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
  }

  function flashInput(colour) {
    formulationInput.focus();
    formulationInput.style.borderColor = colour;
    setTimeout(() => { formulationInput.style.borderColor = ''; }, 2000);
  }

  // ── Tabs ──────────────────────────────────────────────────────────────────
  const tabs = document.querySelectorAll('.nav-link[data-section]');
  const sections = document.querySelectorAll('main section[id^="section-"]');

  function showHome(show) {
    $('home-view').classList.toggle('hidden', !show);
    document.querySelector('.app-layout').classList.toggle('hidden', show);
  }

  function markTabs(id) {
    tabs.forEach(btn => {
      const active = btn.dataset.section === id;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active);
    });
  }

  function activateSection(id) {
    markTabs(id);
    sections.forEach(sec => sec.classList.toggle('hidden', sec.id !== `section-${id}`));
    showHome(false);
    history.replaceState(null, '', `#${id}`);
    // On phones the form fills the screen, so bring the chosen tab into view.
    if (window.matchMedia('(max-width: 900px)').matches) {
      if (id === 'audit') window.scrollTo({ top: 0, behavior: 'instant' });
      else $(`section-${id}`).scrollIntoView({ behavior: 'instant' });
    }
  }

  tabs.forEach(btn => btn.addEventListener('click', () => activateSection(btn.dataset.section)));

  $('nav-home').addEventListener('click', e => {
    e.preventDefault();
    markTabs(null);
    history.replaceState(null, '', '/');
    showHome(true);
    window.scrollTo(0, 0);
  });

  // ── Examples and character count ─────────────────────────────────────────
  let examples = {};
  fetch('/api/v1/examples')
    .then(r => r.ok ? r.json() : Promise.reject(r.status))
    .then(data => { examples = data; })
    .catch(() => {});

  document.querySelectorAll('.scenario-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const example = examples[chip.dataset.key];
      if (!example) return;
      document.querySelectorAll('.scenario-chip').forEach(c => c.classList.toggle('active', c === chip));
      formulationInput.value = example.input;
      updateCharCount();
    });
  });

  const MAX_CHARS = 2000;
  formulationInput.maxLength = MAX_CHARS;
  function updateCharCount() {
    const len = formulationInput.value.length;
    charCount.textContent = `${len} / ${MAX_CHARS}`;
    charCount.style.color = len > MAX_CHARS * 0.9 ? 'var(--rejected)' : 'var(--text-muted)';
  }
  formulationInput.addEventListener('input', updateCharCount);

  // ── Missing details warning before a data sheet ──────────────────────────
  const COMMON_CHEMICALS = [
    'benzene', 'toluene', 'acetone', 'methanol', 'ethanol', 'isopropanol',
    'chloroform', 'formaldehyde', 'sulfuric acid', 'hydrochloric acid', 'nitric acid',
    'sodium hydroxide', 'phenol', 'dichloromethane', 'methylene chloride', 'hexane',
    'diethyl ether', 'tetrahydrofuran', 'acetonitrile', 'xylene', 'ammonia',
  ];

  function missingDetails(text) {
    const issues = [];
    const last = session.lastResult;
    if (last && session.run && session.run.text === text) {
      last.compliance_report.chemical_flags.forEach(f => {
        if (!f.detected_concentration || ['Not specified', 'null'].includes(f.detected_concentration)) {
          issues.push(`No amount is given for ${f.chemical_name}.`);
        }
      });
    }
    const hasAmount = /[0-9]+(?:\.[0-9]+)?\s*(%|ppm|mg\/l|g\/l|wt%|vol%|mm|mol|m|mg|g|ml|l)/i.test(text);
    if (!issues.length && !hasAmount) {
      const found = COMMON_CHEMICALS.filter(c => text.toLowerCase().includes(c));
      found.forEach(c => issues.push(`No amount is given for ${c}.`));
      if (!found.length) issues.push('No amounts were found, such as 6% or 500 ppm.');
    }
    return issues;
  }

  function closeMissing() {
    missingModal.classList.add('hidden');
    pendingSheet = null;
  }

  $('incomplete-modal-ok-btn').addEventListener('click', () => {
    closeMissing();
    flashInput('var(--partial)');
  });
  $('incomplete-modal-risk-btn').addEventListener('click', () => {
    const action = pendingSheet;
    closeMissing();
    if (action) action();
  });
  missingModal.addEventListener('click', e => { if (e.target === missingModal) closeMissing(); });

  // ── Starting a check ─────────────────────────────────────────────────────
  function start(wantSheet) {
    if (running) return;
    const text = formulationInput.value.trim();
    if (!text) {
      if (!$('home-view').classList.contains('hidden')) activateSection('audit');
      flashInput('var(--rejected)');
      return;
    }
    const intent = wantSheet || /\bsds\b|safety data sheet/i.test(text) ? 'full' : 'audit';
    const go = () => {
      activateSection(wantSheet ? 'sds' : 'audit');
      runCheck(text, intent);
    };
    const issues = intent === 'full' ? missingDetails(text) : [];
    if (!issues.length) return go();
    $('incomplete-issues-list').innerHTML = issues.map(issue => `
      <div class="incomplete-issue-item">
        <span class="incomplete-issue-dot">&#9888;</span><span>${esc(issue)}</span>
      </div>`).join('');
    pendingSheet = go;
    missingModal.classList.remove('hidden');
  }

  cardRunBtn.addEventListener('click', () => start(false));
  globalRunBtn.addEventListener('click', () => start(false));
  generateSdsBtn.addEventListener('click', () => start(true));

  // ── Progress list ────────────────────────────────────────────────────────
  const STEPS = ['extract', 'audit', 'verdict', 'sds'];
  const BADGES = { running: 'Active', complete: 'Done', failed: 'Failed' };

  function setStep(name, state, label) {
    $(`step-${name}`).className = `tracker-step ${state}`;
    $(`badge-${name}`).textContent = label || BADGES[state] || '--';
  }

  // Everything before `name` is done, `name` is in progress.
  function advanceTo(name) {
    STEPS.slice(0, STEPS.indexOf(name)).forEach(step => setStep(step, 'complete'));
    setStep(name, 'running');
  }

  // A step is only marked done when the server says the next one has begun.
  function followLog(message) {
    if (message.includes('[Supervisor] Extracted')) advanceTo('audit');
    else if (message.includes('Safety Verdict calculated')) advanceTo('verdict');
    else if (message.includes('Dispatching SDSAuthorAgent') || message.includes('to generate SDS')) advanceTo('sds');
  }

  function setRunning(on, intent) {
    running = on;
    [cardRunBtn, globalRunBtn, generateSdsBtn, $('select-region'), $('select-language')]
      .forEach(el => { el.disabled = on; });
    cardRunLabel.textContent = !on ? 'Check safety' : intent === 'full' ? 'Writing the data sheet...' : 'Checking...';
    $('sidebar-live-dot').classList.toggle('active', on);
    if (on) {
      runStatusChip.textContent = 'Running';
      runStatusChip.className = 'status-chip chip-PARTIAL loading-pulse';
    }
  }

  // ── Run a check and read the event stream ────────────────────────────────
  async function errorText(res) {
    const body = await res.json().catch(() => ({}));
    return typeof body.detail === 'string' ? body.detail : 'The request could not be completed. Please try again.';
  }

  async function runCheck(text, intent) {
    const run = { text, region: $('select-region').value, language: $('select-language').value };
    setRunning(true, intent);
    clearResults(intent);
    STEPS.forEach(step => setStep(step, ''));
    if (intent !== 'full') setStep('sds', '', 'Not asked');
    setStep('extract', 'running');

    try {
      const res = await fetch('/api/v1/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_input: text, intent, region: run.region, language: run.language }),
      });
      if (!res.ok) throw new Error(await errorText(res));

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let result = null;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split('\n\n');
        buffer = frames.pop();
        for (const frame of frames) {
          const event = frame.match(/^event: (.*)$/m)?.[1];
          const data = frame.match(/^data: (.*)$/m)?.[1];
          if (!data) continue;
          const payload = JSON.parse(data);
          if (event === 'log') followLog(payload.message);
          if (event === 'error') throw new Error(payload.error);
          if (event === 'result') result = payload;
        }
      }
      if (!result) throw new Error('The connection closed before the result arrived. Please try again.');
      renderResults(result, run);
    } catch (err) {
      showFailure(err instanceof TypeError ? 'Could not reach the server. Check your connection and try again.' : err.message);
    } finally {
      setRunning(false);
    }
  }

  function clearResults(intent) {
    session.lastResult = null;
    printSdsBtn.hidden = true;
    verdictBanner.classList.add('hidden');
    summaryText.textContent = 'Checking...';
    flagsContainer.innerHTML = '<div class="empty-state">Checking each item...</div>';
    sdsWrapper.innerHTML = `<p class="empty-state">${intent === 'full' ? 'Writing the data sheet...' : 'Checking the mix...'}</p>`;
    modalSdsBody.innerHTML = '';
    traceList.innerHTML = '<div class="empty-state">Working...</div>';
  }

  function showFailure(message) {
    STEPS.forEach(step => {
      if ($(`step-${step}`).classList.contains('running')) setStep(step, 'failed');
    });
    summaryText.textContent = message;
    flagsContainer.innerHTML = '<div class="empty-state">Nothing yet.</div>';
    sdsWrapper.innerHTML = `<p class="empty-state">${esc(message)}</p>`;
    traceList.innerHTML = '<div class="empty-state">The check did not finish.</div>';
    runStatusChip.className = 'status-chip chip-REJECTED';
    runStatusChip.textContent = 'Failed';
  }

  // ── Show the result ──────────────────────────────────────────────────────
  const VERDICTS = {
    APPROVED:        ['APPROVED', 'Approved'],
    REJECTED:        ['REJECTED', 'Rejected'],
    REVIEW_REQUIRED: ['PARTIAL', 'Needs expert review'],
  };

  function addList(parent, title, items) {
    if (!items || !items.length) return;
    const heading = document.createElement('strong');
    heading.className = 'summary-heading';
    heading.textContent = title;
    const list = document.createElement('ul');
    list.className = 'summary-list';
    items.forEach(item => {
      const li = document.createElement('li');
      li.textContent = item;
      list.appendChild(li);
    });
    parent.append(heading, list);
  }

  function renderResults(result, run) {
    const report = result.compliance_report;
    const [kind, label] = VERDICTS[report.overall_approval_status] || VERDICTS.REVIEW_REQUIRED;

    session.run = run;
    session.lastResult = result;
    session.chatContext = run.text;
    session.auditSummary = report.summary.slice(0, 1000);
    updateContextBanner();

    STEPS.slice(0, 3).forEach(step => setStep(step, 'complete'));
    if (result.sds_html) setStep('sds', 'complete');
    else setStep('sds', '', 'Not asked');

    verdictBanner.className = `verdict-banner ${kind} fade-in`;
    verdictBanner.textContent = label;
    runStatusChip.className = `status-chip chip-${kind}`;
    runStatusChip.textContent = label;

    // textContent only from here: this is model output
    summaryText.textContent = report.summary;
    addList(summaryText, 'Please check', [...(report.correction_notes || []), ...(report.boundary_warnings || [])]);
    addList(summaryText, 'Changes that would pass', report.verified_alternatives);
    addList(summaryText, 'Suggestions', report.agent_recommendations);

    flagsContainer.innerHTML = '';
    report.chemical_flags.forEach(c => {
      const state = c.is_compliant ? ['APPROVED', 'Within limit']
        : c.status === 'NON_COMPLIANT' ? ['REJECTED', 'Over limit'] : ['PARTIAL', 'Needs review'];
      flagsContainer.appendChild(flagRow('Chemical', c.chemical_name, `Limit: ${c.regulatory_limit}`,
        c.detected_concentration || 'No amount', state, c.source_citation));
    });
    report.hardware_flags.forEach(h => {
      const state = h.is_safe ? ['APPROVED', 'Safe']
        : h.status === 'UNSAFE' ? ['REJECTED', 'Too hot'] : ['PARTIAL', 'Needs review'];
      flagsContainer.appendChild(flagRow('Equipment', h.equipment_name,
        `Maximum temperature: ${h.max_safe_temperature_celsius ? h.max_safe_temperature_celsius + '°C' : 'unknown'}`,
        h.target_temperature_celsius != null ? `${h.target_temperature_celsius}°C` : 'No temperature', state, ''));
    });
    if (!flagsContainer.children.length) flagsContainer.innerHTML = '<div class="empty-state">Nothing to list.</div>';

    renderSheet(result.sds_html);
    renderSteps(result.trace || []);
  }

  function flagRow(tag, name, limit, amount, [chip, chipLabel], citation) {
    const row = document.createElement('div');
    row.className = 'flag-row';
    let source = '';
    if (citation) {
      const url = citation.match(/https?:\/\/\S+/)?.[0];
      source = url
        ? `<div class="flag-citation"><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Source: ${esc(new URL(url).hostname)}</a></div>`
        : `<div class="flag-citation">${esc(citation)}</div>`;
    }
    row.innerHTML = `
      <div class="flag-row-left">
        <span class="flag-type-tag">${esc(tag)}</span>
        <div>
          <div class="flag-name">${esc(name)}</div>
          <div class="flag-limit">${esc(limit)}</div>
          ${source}
        </div>
      </div>
      <div class="flag-row-right">
        <span class="flag-conc">${esc(amount)}</span>
        <span class="status-chip chip-${chip}">${esc(chipLabel)}</span>
      </div>`;
    return row;
  }

  function sheetFrame(container, html) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-same-origin');
    frame.title = 'Safety data sheet';
    frame.className = 'sds-frame';
    frame.srcdoc = html;
    container.innerHTML = '';
    container.appendChild(frame);
  }

  function renderSheet(html) {
    if (html) {
      printSdsBtn.hidden = false;
      sheetFrame(sdsWrapper, html);
      sheetFrame(modalSdsBody, html);
      sdsModal.classList.remove('hidden');
      return;
    }
    sdsWrapper.innerHTML = `
      <div class="sds-offer">
        <p>The check is done. You can also make a 16 section safety data sheet for this mix.</p>
        <button class="btn-pill-primary" id="make-sheet-now">Make data sheet <span class="arrow-icon">&#8594;</span></button>
      </div>`;
    $('make-sheet-now').addEventListener('click', () => start(true));
  }

  const AGENT_NAMES = {
    Supervisor: 'Coordinator', Agent: 'Agent',
    ChemicalComplianceAgent: 'Chemical check', HardwareComplianceAgent: 'Equipment check',
    IntelligenceAgent: 'PubChem lookup', SDSAuthoringAgent: 'Data sheet writer', ReflectionAgent: 'Proofreader',
  };
  const STEP_STATES = { success: ['APPROVED', 'Done'], warning: ['PARTIAL', 'Check'], error: ['REJECTED', 'Failed'] };

  function renderSteps(trace) {
    traceList.innerHTML = trace.length ? '' : '<div class="empty-state">No steps recorded.</div>';
    trace.forEach(step => {
      const [chip, label] = STEP_STATES[step.status] || STEP_STATES.error;
      const row = document.createElement('div');
      row.className = 'trace-row fade-in';
      row.innerHTML = `
        <span class="trace-dot ${esc(step.status)}"></span>
        <span class="trace-agent">${esc(AGENT_NAMES[step.agent] || step.agent)}</span>
        <span class="trace-action">${esc(step.action)}</span>
        <span class="status-chip chip-${chip}">${label}</span>
        <span class="trace-obs">${esc(step.observation)}</span>`;
      traceList.appendChild(row);
    });
  }

  // ── Data sheet download and popup ────────────────────────────────────────
  async function downloadPdf() {
    const run = session.run;
    if (!run) return;
    const buttons = [printSdsBtn, modalPrintBtn];
    buttons.forEach(b => { b.disabled = true; b.textContent = 'Making the PDF...'; });
    try {
      const res = await fetch('/api/v1/sds/pdf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_input: run.text, intent: 'full', region: run.region, language: run.language }),
      });
      if (!res.ok) throw new Error(await errorText(res));
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = res.headers.get('Content-Disposition')?.match(/filename="(.+?)"/)?.[1] || 'safety_data_sheet.pdf';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      alert('The PDF could not be made. ' + err.message);
    } finally {
      buttons.forEach(b => { b.disabled = false; b.textContent = 'Download PDF'; });
    }
  }
  printSdsBtn.addEventListener('click', downloadPdf);
  modalPrintBtn.addEventListener('click', downloadPdf);
  $('modal-close-btn').addEventListener('click', () => sdsModal.classList.add('hidden'));
  sdsModal.addEventListener('click', e => { if (e.target === sdsModal) sdsModal.classList.add('hidden'); });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    sdsModal.classList.add('hidden');
    closeMissing();
  });

  // ── Chat ─────────────────────────────────────────────────────────────────
  function updateContextBanner() {
    $('context-banner-text').textContent = session.chatContext || '';
    contextBanner.classList.toggle('hidden', !session.chatContext);
  }

  $('context-clear-btn').addEventListener('click', () => {
    session.chatContext = null;
    session.auditSummary = null;
    updateContextBanner();
  });

  function appendChatMsg(text, sender) {
    const wrapper = document.createElement('div');
    wrapper.className = `chat-msg ${sender} fade-in`;
    const bubble = document.createElement('div');
    bubble.className = 'chat-bubble';
    bubble.textContent = text;
    const meta = document.createElement('div');
    meta.className = 'chat-meta';
    meta.textContent = sender === 'user' ? 'You' : 'ChemShield AI';
    wrapper.append(bubble, meta);
    chatBox.appendChild(wrapper);
    chatBox.scrollTop = chatBox.scrollHeight;
    return wrapper;
  }

  async function sendChat() {
    const message = chatInput.value.trim();
    if (!message || sendChatBtn.disabled) return;
    appendChatMsg(message, 'user');
    chatInput.value = '';
    sendChatBtn.disabled = true;
    const waiting = appendChatMsg('Thinking...', 'bot');
    try {
      const res = await fetch('/api/v1/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message,
          history: chatHistory.slice(-20),
          formulation_context: session.chatContext,
          audit_summary: session.auditSummary,
        }),
      });
      if (!res.ok) throw new Error(await errorText(res));
      const data = await res.json();
      waiting.remove();
      appendChatMsg(data.response, 'bot');
      chatHistory.push({ role: 'user', content: message }, { role: 'assistant', content: data.response });
    } catch (err) {
      waiting.remove();
      appendChatMsg(`Your message was not sent. ${err.message}`, 'bot');
      chatInput.value = message;
    } finally {
      sendChatBtn.disabled = false;
      chatInput.focus();
    }
  }

  chatInput.maxLength = 2000;
  sendChatBtn.addEventListener('click', sendChat);
  chatInput.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat(); }
  });
  document.querySelectorAll('.suggestion-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      chatInput.value = chip.dataset.q;
      sendChat();
    });
  });

  // Links from the other pages land on a tab, for example /#copilot.
  const openHashTab = () => {
    const wanted = location.hash.slice(1);
    if ($(`section-${wanted}`)) activateSection(wanted);
  };
  window.addEventListener('hashchange', openHashTab);
  openHashTab();
});
