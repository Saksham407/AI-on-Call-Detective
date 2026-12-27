'use strict';

(() => {
  const state = {
    health: null,
    signals: [],
    samples: [],
    signalsLoaded: false,
    signalsLoading: false,
    signalsError: null,
    selectedSignal: null,
    signalStartBusy: false,
    startError: null,
    jobs: [],
    jobsLoaded: false,
    jobsLoading: false,
    jobsError: null,
    selectedJobId: null,
    loadToken: 0,
    jobLoading: false,
    jobError: null,
    snapshot: null,
    package: null,
    packageError: null,
    packageLoading: false,
    liveEvents: [],
    eventSource: null,
    pollTimer: null,
    refreshTimer: null,
    exhibitOrder: [],
    exhibitNumber: new Map(),
    evidenceMap: new Map(),
    activeExhibitId: null,
    lastEvidenceTrigger: null,
    lineageFallback: null,
    lineageFallbackError: null,
    decisionBusy: false,
    decisionMessage: null,
    decisionError: null,
    pasteBusy: false,
  };

  const dom = {};

  const VERDICT_LABELS = {
    confirmed: 'Confirmed',
    probable: 'Probable',
    possible: 'Possible',
    no_incident: 'No incident',
    false_alarm: 'No incident',
    insufficient_evidence: 'Inconclusive',
    inconclusive: 'Inconclusive',
  };
  const SEVERITY_LABELS = {
    critical: 'Critical',
    high: 'High',
    medium: 'Medium',
    low: 'Low',
    info: 'Info',
  };
  const CONFIDENCE_LABELS = {
    high: 'High',
    medium: 'Medium',
    low: 'Low',
  };
  const DECISION_LABELS = {
    approve: 'Approve',
    reject: 'Reject',
    send_back: 'Send back',
  };
  const DECISION_STATUS_LABELS = {
    pending_review: 'Pending review',
    approved: 'Approved',
    rejected: 'Rejected',
    sent_back: 'Sent back',
  };
  const ICON_PATHS = {
    check: ['M3 8.5l3 2.8 7-6.8'],
    cross: ['M4 4l8 8', 'M12 4l-8 8'],
    warning: ['M8 2.2l6.2 11.4H1.8L8 2.2z', 'M8 6.2v3.2', 'M8 11.4h.01'],
    question: ['M5.7 5.8a2.4 2.4 0 1 1 3.8 2.1c-.9.6-1.5 1.1-1.5 2.1', 'M8 11.9h.01'],
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function appendChildren(parent, children) {
    if (children === null || children === undefined || children === false) return;
    if (Array.isArray(children)) {
      for (const child of children) appendChildren(parent, child);
      return;
    }
    if (children instanceof Node) {
      parent.appendChild(children);
      return;
    }
    parent.appendChild(document.createTextNode(String(children)));
  }

  function applyAttrs(node, attrs) {
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') {
        node.setAttribute('class', String(value));
      } else if (key === 'text') {
        node.textContent = String(value);
      } else if (key === 'dataset') {
        for (const [dataKey, dataValue] of Object.entries(value)) {
          node.dataset[dataKey] = String(dataValue);
        }
      } else if (key === 'aria') {
        for (const [ariaKey, ariaValue] of Object.entries(value)) {
          if (ariaValue !== null && ariaValue !== undefined && ariaValue !== false) {
            node.setAttribute(`aria-${ariaKey}`, String(ariaValue));
          }
        }
      } else if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) {
        node.setAttribute(key, '');
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }

  function h(tag, attrs, children) {
    const node = document.createElement(tag);
    applyAttrs(node, attrs);
    appendChildren(node, children);
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    applyAttrs(node, attrs);
    if (text !== null && text !== undefined) node.textContent = String(text);
    return node;
  }

  function icon(name) {
    const svg = svgEl('svg', {
      class: 'icon',
      viewBox: '0 0 16 16',
      'aria-hidden': 'true',
      focusable: 'false',
    });
    for (const d of ICON_PATHS[name] || []) {
      svg.appendChild(svgEl('path', { d }));
    }
    return svg;
  }

  function statusBadge(kind, label) {
    const iconName = {
      supported: 'check',
      refuted: 'cross',
      warning: 'warning',
      unknown: 'question',
    }[kind] || 'question';
    return h(
      'span',
      { class: `status status--${kind}` },
      [icon(iconName), h('span', {}, label)]
    );
  }

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function textOr(value, fallback = 'Not reported') {
    if (value === null || value === undefined || value === '') return fallback;
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  }

  function humanize(value, fallback = 'Not reported') {
    const raw = textOr(value, '');
    if (!raw) return fallback;
    return raw.replace(/_/g, ' ');
  }

  function verdictLabel(value) {
    if (!value) return 'Not reported';
    const key = String(value).toLowerCase();
    return VERDICT_LABELS[key] || humanize(key);
  }

  function severityLabel(value) {
    if (!value) return 'Not reported';
    const key = String(value).toLowerCase();
    return SEVERITY_LABELS[key] || humanize(key);
  }

  function confidenceLabel(value) {
    if (!value) return 'Not reported';
    const key = String(value).toLowerCase();
    return CONFIDENCE_LABELS[key] || humanize(key);
  }

  function decisionLabel(value) {
    return DECISION_LABELS[String(value)] || humanize(value);
  }

  function decisionStatusLabel(value) {
    return DECISION_STATUS_LABELS[String(value)] || humanize(value, 'Pending review');
  }

  function errorMessage(err) {
    if (!err) return 'Unknown error';
    if (typeof err === 'string') return err;
    return err.message ? String(err.message) : String(err);
  }

  function extractEvidenceIds(value) {
    if (!value) return [];
    if (Array.isArray(value)) return value.flatMap(extractEvidenceIds);
    if (typeof value === 'string') {
      return value.match(/ev:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+/g) || [];
    }
    return [];
  }

  function idList(value) {
    if (Array.isArray(value)) return value.flatMap(idList);
    if (typeof value === 'string') {
      const found = value.match(/ev:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+/g);
      if (found && found.length) return found;
      return value.trim() ? [value.trim()] : [];
    }
    return [];
  }

  function uniqueList(values) {
    return [...new Set(values.filter((item) => item !== null && item !== undefined && item !== ''))];
  }

  function prettyJson(value) {
    if (typeof value === 'string') return value;
    try {
      return JSON.stringify(value, null, 2);
    } catch (_err) {
      return String(value);
    }
  }

  function isRunning(status) {
    return ['queued', 'running', 'pending', 'started', 'in_progress'].includes(
      String(status || '').toLowerCase()
    );
  }

  function currentJobSummary() {
    return state.jobs.find((item) => item.job_id === state.selectedJobId) || null;
  }

  function currentDiagnosis() {
    return state.snapshot && state.snapshot.diagnosis ? state.snapshot.diagnosis : null;
  }

  function currentIncident() {
    return (state.snapshot && state.snapshot.incident) || {};
  }

  function currentVerdict() {
    const diagnosis = currentDiagnosis();
    if (diagnosis && diagnosis.verdict) return diagnosis.verdict;
    const job = currentJobSummary();
    return job ? job.verdict : null;
  }

  function currentSeverity() {
    const diagnosis = currentDiagnosis();
    if (diagnosis && diagnosis.severity) return diagnosis.severity;
    const job = currentJobSummary();
    return job ? job.severity : currentIncident().severity;
  }

  function currentConfidence() {
    const diagnosis = currentDiagnosis();
    if (diagnosis && diagnosis.confidence) return diagnosis.confidence;
    const job = currentJobSummary();
    return job && job.confidence ? { level: job.confidence } : null;
  }

  function jobCaseNumber() {
    if (state.snapshot) {
      const incident = currentIncident();
      return incident.incident_id || state.snapshot.job_id || 'Not reported';
    }
    const job = currentJobSummary();
    if (job) return job.incident_id || job.job_id || 'Not reported';
    return 'No case selected';
  }

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ Accept: 'application/json' }, options.headers || {});
    let body = options.body;
    if (body && typeof body !== 'string' && !(body instanceof Blob)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, Object.assign({}, options, { headers, body }));
    } catch (err) {
      throw new Error(`Network error: ${errorMessage(err)}`);
    }
    const contentType = response.headers.get('content-type') || '';
    let data = null;
    if (contentType.includes('application/json')) {
      data = await response.json().catch(() => null);
    } else {
      const raw = await response.text().catch(() => '');
      data = raw ? { raw } : null;
    }
    if (!response.ok) {
      const detail =
        data && (data.detail || data.error || data.message)
          ? String(data.detail || data.error || data.message)
          : `Request failed with ${response.status}`;
      const error = new Error(detail);
      error.status = response.status;
      error.payload = data;
      throw error;
    }
    return data;
  }

  function setUrlState(params) {
    const url = new URL(window.location.href);
    for (const [key, value] of Object.entries(params)) {
      if (value === null || value === undefined || value === '') url.searchParams.delete(key);
      else url.searchParams.set(key, String(value));
    }
    window.history.replaceState({}, '', url.toString());
  }

  function rebuildExhibits() {
    const snapshot = state.snapshot || {};
    const pkg = state.package || {};
    const diagnosis = (snapshot.diagnosis || {});
    const order = [];
    const seen = new Set();

    function addId(value) {
      for (const id of idList(value)) {
        const clean = String(id || '').trim();
        if (!clean || seen.has(clean)) continue;
        seen.add(clean);
        order.push(clean);
      }
    }

    addId(diagnosis.root_cause && diagnosis.root_cause.evidence_ids);
    for (const step of asArray(diagnosis.causal_chain)) addId(step && step.evidence_ids);
    for (const item of asArray(diagnosis.timeline)) addId(item && item.evidence_ids);
    for (const item of asArray(diagnosis.rejected_hypotheses)) {
      addId(item && item.contradicting_evidence_ids);
    }
    for (const item of asArray(snapshot.hypotheses)) {
      addId(item && item.supporting_evidence_ids);
      addId(item && item.contradicting_evidence_ids);
      addId(item && item.evidence_ids);
      addId(item && item.evidence_id);
    }
    const options = asArray(pkg.options).length ? pkg.options : asArray(diagnosis.recommendations);
    for (const option of options) {
      addId(option && option.evidence_ids);
      for (const citation of asArray(option && option.citations)) {
        addId(citation && citation.evidence_ids);
      }
    }
    const confidence = diagnosis.confidence || {};
    for (const reason of asArray(confidence.reasons)) {
      for (const id of extractEvidenceIds(reason)) addId(id);
    }
    for (const item of asArray(diagnosis.missing_evidence)) {
      for (const source of asArray(item && item.attempted_sources)) addId(source);
      for (const id of extractEvidenceIds(item && item.attempted_sources)) addId(id);
    }
    for (const event of asArray(snapshot.trace_events)) {
      addId(event && event.evidence_id);
      addId(event && event.evidence_ids);
    }
    for (const item of asArray(snapshot.evidence)) {
      if (item && item.id) addId(item.id);
    }
    const map = new Map();
    order.forEach((id, index) => map.set(id, index + 1));
    state.exhibitOrder = order;
    state.exhibitNumber = map;
    state.evidenceMap = new Map(
      asArray(snapshot.evidence)
        .filter((item) => item && item.id)
        .map((item) => [item.id, item])
    );
  }

  function exhibitNumber(id) {
    if (!state.exhibitNumber.has(id)) {
      state.exhibitOrder.push(id);
      state.exhibitNumber.set(id, state.exhibitOrder.length);
    }
    return state.exhibitNumber.get(id);
  }

  function exhibitLabel(id) {
    return `E${exhibitNumber(id)}`;
  }

  function evidenceRef(id, triggerLabel) {
    const clean = String(id || '').trim();
    if (!clean) return null;
    const label = exhibitLabel(clean);
    const evidence = state.evidenceMap.get(clean);
    const source = evidence && evidence.source ? ` from ${evidence.source}` : '';
    const button = h(
      'button',
      {
        type: 'button',
        class: 'evidence-ref',
        dataset: { evidenceId: clean },
        aria: { label: `Open exhibit ${label}${source}${triggerLabel ? `, ${triggerLabel}` : ''}` },
      },
      label
    );
    button.addEventListener('click', () => openEvidence(clean, button));
    return button;
  }

  function evidenceRefs(ids, triggerLabel) {
    const cleanIds = uniqueList(idList(ids));
    if (!cleanIds.length) {
      return h('span', { class: 'meta-text' }, 'No evidence cited.');
    }
    return h(
      'span',
      { class: 'evidence-refs' },
      cleanIds.map((id) => evidenceRef(id, triggerLabel))
    );
  }

  function evidenceRefsFromText(text, triggerLabel) {
    const ids = uniqueList(extractEvidenceIds(text));
    if (!ids.length) return null;
    return h(
      'span',
      { class: 'evidence-refs reason-refs' },
      ids.map((id) => evidenceRef(id, triggerLabel))
    );
  }

  async function loadHealth() {
    try {
      state.health = await apiFetch('/api/health');
    } catch (err) {
      state.health = { api_reachable: false, api_error: errorMessage(err) };
    }
    renderTopbar();
  }

  async function loadSignals() {
    state.signalsLoading = true;
    state.signalsError = null;
    if (!state.signalsLoaded) renderSignals();
    try {
      const data = await apiFetch('/api/signals');
      state.signals = asArray(data && data.signals);
      state.samples = asArray(data && data.samples);
      state.signalsLoaded = true;
      state.signalsError = null;
      const allSignals = [...state.signals, ...state.samples];
      if (
        state.selectedSignal &&
        !allSignals.some((item) => item === state.selectedSignal)
      ) {
        state.selectedSignal = null;
      }
    } catch (err) {
      state.signalsError = err;
      state.signalsLoaded = true;
    } finally {
      state.signalsLoading = false;
      renderSignals();
      renderSignalPreview();
    }
  }

  async function loadJobs(options = {}) {
    state.jobsLoading = true;
    state.jobsError = null;
    if (!state.jobsLoaded) renderJobs();
    try {
      const data = await apiFetch('/api/jobs');
      state.jobs = asArray(data && data.jobs);
      state.jobsLoaded = true;
      state.jobsError = null;
      if (
        state.selectedJobId &&
        !state.jobs.some((item) => item.job_id === state.selectedJobId) &&
        state.snapshot
      ) {
        state.selectedJobId = null;
        state.snapshot = null;
      }
      renderJobs();
      renderTopbar();
      if (!options.skipAutoSelect && !state.selectedJobId && state.jobs.length) {
        const urlJob = new URL(window.location.href).searchParams.get('job');
        const preferUrl = urlJob && state.jobs.some((item) => item.job_id === urlJob);
        const preferred = preferUrl ? state.jobs.find((item) => item.job_id === urlJob) : state.jobs[0];
        await selectJob(preferred.job_id, { updateUrl: !preferUrl });
      }
    } catch (err) {
      state.jobsError = err;
      state.jobsLoaded = true;
      renderJobs();
    } finally {
      state.jobsLoading = false;
      renderJobs();
    }
  }

  async function refreshInbox() {
    await Promise.all([loadHealth(), loadSignals(), loadJobs({ skipAutoSelect: true })]);
  }

  async function startFromSignal(signal) {
    if (state.signalStartBusy) return;
    state.signalStartBusy = true;
    state.startError = null;
    renderSignalPreview();
    renderSignals();
    try {
      const result = await apiFetch('/api/signals', { method: 'POST', body: signal });
      if (!result || !result.job_id) throw new Error('The API did not return a job id.');
      await loadJobs({ skipAutoSelect: true });
      await selectJob(result.job_id, { updateUrl: true });
    } catch (err) {
      state.startError = errorMessage(err);
    } finally {
      state.signalStartBusy = false;
      renderSignals();
      renderSignalPreview();
    }
  }

  async function startFromPaste() {
    if (state.pasteBusy) return;
    const textarea = dom.pasteInput;
    const raw = textarea ? textarea.value.trim() : '';
    if (!raw) {
      state.startError = 'Paste a JSON signal first.';
      renderPasteError();
      return;
    }
    state.pasteBusy = true;
    state.startError = null;
    renderPasteError();
    const button = dom.startPasteBtn;
    if (button) {
      button.disabled = true;
      button.textContent = 'Starting';
    }
    try {
      let result;
      try {
        const parsed = JSON.parse(raw);
        result = await apiFetch('/api/signals', { method: 'POST', body: parsed });
      } catch (parseErr) {
        if (parseErr instanceof SyntaxError) {
          result = await apiFetch('/api/signals', {
            method: 'POST',
            body: raw,
            headers: { 'Content-Type': 'text/plain' },
          });
        } else {
          throw parseErr;
        }
      }
      if (!result || !result.job_id) throw new Error('The API did not return a job id.');
      await loadJobs({ skipAutoSelect: true });
      await selectJob(result.job_id, { updateUrl: true });
      textarea.value = '';
    } catch (err) {
      state.startError = errorMessage(err);
    } finally {
      state.pasteBusy = false;
      if (button) {
        button.disabled = false;
        button.textContent = 'Start from JSON';
      }
      renderPasteError();
      renderSignalPreview();
    }
  }

  function renderPasteError() {
    const node = dom.pasteError;
    if (!node) return;
    node.replaceChildren();
    if (state.startError) {
      node.hidden = false;
      node.textContent = state.startError;
    } else {
      node.hidden = true;
    }
  }

  function mergeTraceEvents(events) {
    const map = new Map();
    for (const event of [...state.liveEvents, ...asArray(events)]) {
      if (!event || typeof event !== 'object') continue;
      const key =
        event.seq !== undefined && event.seq !== null
          ? `seq:${event.seq}`
          : `${event.timestamp || ''}:${event.step || ''}:${event.decision_summary || ''}`;
      map.set(key, event);
    }
    state.liveEvents = [...map.values()].sort((a, b) => {
      const aSeq = a.seq === undefined ? 0 : Number(a.seq);
      const bSeq = b.seq === undefined ? 0 : Number(b.seq);
      if (aSeq !== bSeq) return aSeq - bSeq;
      return String(a.timestamp || '').localeCompare(String(b.timestamp || ''));
    });
  }

  function closeEvents() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    if (state.pollTimer) {
      window.clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    if (state.refreshTimer) {
      window.clearTimeout(state.refreshTimer);
      state.refreshTimer = null;
    }
  }

  function scheduleSnapshotRefresh(jobId, token) {
    if (state.refreshTimer) window.clearTimeout(state.refreshTimer);
    state.refreshTimer = window.setTimeout(() => {
      state.refreshTimer = null;
      refreshSelectedJob(jobId, token, false);
    }, 900);
  }

  function attachEventSource(jobId, token) {
    if (typeof EventSource === 'undefined') {
      startPolling(jobId, token);
      return;
    }
    const source = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
    state.eventSource = source;
    source.addEventListener('trace', (event) => {
      if (token !== state.loadToken) return;
      try {
        const parsed = JSON.parse(event.data);
        mergeTraceEvents([parsed]);
        renderLiveSteps();
        scheduleSnapshotRefresh(jobId, token);
      } catch (_err) {
        // Ignore a malformed stream frame and wait for the next one.
      }
    });
    source.addEventListener('status', (event) => {
      if (token !== state.loadToken) return;
      try {
        const parsed = JSON.parse(event.data);
        if (state.snapshot && parsed) {
          if (parsed.status) state.snapshot.status = parsed.status;
          if (parsed.state) state.snapshot.state = parsed.state;
          if (parsed.replay) state.snapshot.replay = true;
        }
        renderTopbar();
        renderLiveSteps();
        if (!isRunning(parsed && parsed.status)) {
          closeEvents();
          refreshSelectedJob(jobId, token, true);
        }
      } catch (_err) {
        // Ignore malformed status frame.
      }
    });
    source.addEventListener('done', () => {
      if (token !== state.loadToken) return;
      closeEvents();
      refreshSelectedJob(jobId, token, true);
    });
    source.onerror = () => {
      if (token !== state.loadToken) return;
      closeEvents();
      startPolling(jobId, token);
    };
  }

  function startPolling(jobId, token) {
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollTimer = window.setInterval(async () => {
      if (token !== state.loadToken) {
        closeEvents();
        return;
      }
      await refreshSelectedJob(jobId, token, false);
      const status = state.snapshot && state.snapshot.status;
      if (!isRunning(status)) {
        closeEvents();
        await refreshSelectedJob(jobId, token, true);
      }
    }, 1500);
  }

  async function selectJob(jobId, options = {}) {
    const token = ++state.loadToken;
    closeEvents();
    state.selectedJobId = jobId;
    state.snapshot = null;
    state.package = null;
    state.packageError = null;
    state.packageLoading = false;
    state.jobLoading = true;
    state.jobError = null;
    state.liveEvents = [];
    state.decisionMessage = null;
    state.decisionError = null;
    state.decisionBusy = false;
    state.activeExhibitId = null;
    state.exhibitOrder = [];
    state.exhibitNumber = new Map();
    state.evidenceMap = new Map();
    state.lineageFallback = null;
    state.lineageFallbackError = null;
    if (options.updateUrl !== false) setUrlState({ job: jobId, exhibit: null });
    const dialog = byId('evidence-drawer');
    if (dialog && dialog.open) dialog.close();
    renderAll();
    try {
      const snapshot = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (token !== state.loadToken) return;
      state.snapshot = snapshot;
      state.liveEvents = asArray(snapshot.trace_events).slice();
      let pkg = null;
      let pkgError = null;
      const hasPackageVersion =
        snapshot.approval_package_version !== null &&
        snapshot.approval_package_version !== undefined;
      if (hasPackageVersion && !isRunning(snapshot.status) && snapshot.status !== 'failed') {
        try {
          pkg = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/approval-package`);
        } catch (err) {
          if (token !== state.loadToken) return;
          pkgError = err;
        }
      }
      if (token !== state.loadToken) return;
      state.package = pkg;
      state.packageError = pkgError;
      state.jobLoading = false;
      rebuildExhibits();
      renderAll();
      const requestedExhibit = new URL(window.location.href).searchParams.get('exhibit');
      if (requestedExhibit && state.snapshot && state.snapshot.evidence) {
        const exists = asArray(state.snapshot.evidence).some((item) => item.id === requestedExhibit);
        if (exists) openEvidence(requestedExhibit, null);
      }
      if (isRunning(snapshot.status)) attachEventSource(jobId, token);
    } catch (err) {
      if (token !== state.loadToken) return;
      state.jobLoading = false;
      state.jobError = err;
      renderAll();
    }
  }

  async function refreshSelectedJob(jobId, token, fetchPackage = true) {
    if (token !== state.loadToken) return;
    try {
      const snapshot = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (token !== state.loadToken) return;
      state.snapshot = snapshot;
      mergeTraceEvents(snapshot.trace_events || []);
      if (fetchPackage) {
        const hasPackageVersion =
          snapshot.approval_package_version !== null &&
          snapshot.approval_package_version !== undefined;
        if (hasPackageVersion && !isRunning(snapshot.status) && snapshot.status !== 'failed') {
          try {
            state.package = await apiFetch(
              `/api/jobs/${encodeURIComponent(jobId)}/approval-package`
            );
            state.packageError = null;
          } catch (err) {
            if (token !== state.loadToken) return;
            state.package = null;
            state.packageError = err;
          }
        } else {
          state.package = null;
          state.packageError = null;
        }
      }
      if (token !== state.loadToken) return;
      rebuildExhibits();
      renderAll();
    } catch (err) {
      if (token !== state.loadToken) return;
      if (fetchPackage) {
        state.jobError = err;
        renderAll();
      }
    }
  }

  function stateBlock(kind, title, text, actionLabel, actionFn) {
    const block = h('div', { class: `state-block${kind ? ` state-block--${kind}` : ''}` }, [
      h('div', { class: 'state-title' }, title),
      text ? h('div', { class: 'state-text' }, text) : null,
    ]);
    if (actionLabel && actionFn) {
      block.appendChild(
        h('div', { class: 'state-actions' }, [
          h('button', { type: 'button', class: 'key key--small', onclick: actionFn }, actionLabel),
        ])
      );
    }
    return block;
  }

  function skeletonBlock(lines = 3) {
    const stack = h('div', { class: 'skeleton-stack', 'aria-hidden': 'true' });
    for (let index = 0; index < lines; index += 1) {
      const cls =
        index === 0
          ? 'skeleton skeleton-block'
          : `skeleton skeleton-line${index % 2 === 0 ? ' skeleton-line--short' : ' skeleton-line--mid'}`;
      stack.appendChild(h('div', { class: cls }));
    }
    return stack;
  }

  function metaGrid(items) {
    const clean = asArray(items).filter((item) => item && item.value !== null && item.value !== undefined && item.value !== '');
    if (!clean.length) return null;
    return h(
      'dl',
      { class: 'meta-grid' },
      clean.map((item) =>
        h('div', { class: 'meta-item' }, [
          h('dt', { class: 'meta-term' }, item.label),
          h('dd', { class: `meta-value${item.mono ? ' meta-value--mono' : ''}` }, item.value),
        ])
      )
    );
  }

  function renderAll() {
    renderTopbar();
    renderSignals();
    renderSignalPreview();
    renderPasteError();
    renderJobs();
    renderLiveSteps();
    renderCase();
  }

  function renderTopbar() {
    if (!dom.topCaseNumber) return;
    dom.topCaseNumber.textContent = jobCaseNumber();
    const severity = currentSeverity();
    const verdict = currentVerdict();
    dom.topSeverity.textContent = severity
      ? `Severity: ${severityLabel(severity)}`
      : 'Severity not reported';
    dom.topVerdict.textContent = verdict
      ? `Verdict: ${verdictLabel(verdict)}`
      : 'Verdict not reported';
    const replay = state.snapshot
      ? Boolean(state.snapshot.replay)
      : Boolean(currentJobSummary() && currentJobSummary().replay);
    dom.topReplay.hidden = !replay;
    if (state.health) {
      if (state.health.api_reachable) {
        dom.apiStatus.textContent = 'API online';
        dom.apiStatus.title = '';
      } else {
        dom.apiStatus.textContent = 'Replay only';
        dom.apiStatus.title = state.health.api_error || state.health.api_response
          ? String(state.health.api_error || JSON.stringify(state.health.api_response))
          : 'Existing API is unavailable';
      }
    } else {
      dom.apiStatus.textContent = 'Checking API';
    }
  }

  function signalDisplayName(item) {
    const signal = (item && item.signal) || {};
    return textOr(signal.name || signal.metric_name || item.name, 'Unnamed signal');
  }

  function signalDisplayMeta(item) {
    const signal = (item && item.signal) || {};
    const parts = [];
    if (signal.service) parts.push(String(signal.service));
    if (signal.asset) parts.push(String(signal.asset));
    if (signal.timestamp) parts.push(String(signal.timestamp));
    return parts.join(', ') || 'No service, asset or time reported';
  }

  function signalDisplaySource(item) {
    if (!item) return '';
    if (item.source === 'sample') return `Sample${item.name ? `: ${item.name}` : ''}`;
    return `Source: ${textOr(item.source || item.name, 'signal')}`;
  }

  function signalListItem(item) {
    const selected = state.selectedSignal === item;
    const button = h('button', {
      type: 'button',
      class: 'list-button',
      'aria-pressed': selected ? 'true' : 'false',
    }, [
      h('span', { class: 'list-title' }, [
        h('span', {}, signalDisplayName(item)),
        item.source === 'sample'
          ? h('span', { class: 'replay-badge' }, 'Sample')
          : null,
      ]),
      h('span', { class: 'list-sub' }, signalDisplayMeta(item)),
      h('span', { class: 'list-meta' }, signalDisplaySource(item)),
    ]);
    button.addEventListener('click', () => {
      state.selectedSignal = item;
      state.startError = null;
      renderSignals();
      renderSignalPreview();
    });
    return h('li', {}, button);
  }

  function renderSignals() {
    if (!dom.signalsList) return;
    dom.signalsState.replaceChildren();
    if (state.signalsLoading && !state.signalsLoaded) {
      dom.signalsState.appendChild(skeletonBlock(2));
      dom.signalsList.replaceChildren();
      if (dom.samplesDetails) dom.samplesDetails.hidden = true;
      return;
    }
    if (state.signalsError && !state.signals.length) {
      dom.signalsState.appendChild(
        stateBlock(
          'error',
          'Signals unavailable',
          errorMessage(state.signalsError),
          'Retry',
          loadSignals
        )
      );
      dom.signalsList.replaceChildren();
      if (dom.samplesDetails) dom.samplesDetails.hidden = true;
      return;
    }
    if (!state.signals.length) {
      dom.signalsState.appendChild(
        stateBlock(
          'empty',
          'No live signals in the inbox',
          state.samples.length
            ? 'Saved samples are folded below, or paste a signal JSON.'
            : 'Paste a signal JSON below to start an investigation.'
        )
      );
      dom.signalsList.replaceChildren();
    } else {
      dom.signalsList.replaceChildren(...state.signals.map(signalListItem));
    }
    if (dom.samplesDetails) {
      dom.samplesDetails.hidden = !state.samples.length;
      if (dom.samplesSummary) {
        dom.samplesSummary.textContent = `Samples (${state.samples.length})`;
      }
      if (dom.samplesList) {
        dom.samplesList.replaceChildren(...state.samples.map(signalListItem));
      }
    }
    if (state.signalsError) {
      dom.signalsState.appendChild(
        stateBlock('error', 'Refresh failed', errorMessage(state.signalsError), 'Retry', loadSignals)
      );
    }
  }

  function renderSignalPreview() {
    if (!dom.signalPreview) return;
    dom.signalPreview.replaceChildren();
    const item = state.selectedSignal;
    if (!item) {
      dom.signalPreview.hidden = true;
      return;
    }
    dom.signalPreview.hidden = false;
    const signal = (item.signal && typeof item.signal === 'object') ? item.signal : item;
    const startButton = h('button', {
      type: 'button',
      class: 'key key--primary',
      disabled: state.signalStartBusy,
    }, state.signalStartBusy ? 'Starting' : 'Start investigation');
    startButton.addEventListener('click', () => startFromSignal({ ...signal }));
    dom.signalPreview.appendChild(
      h('div', { class: 'signal-preview-head' }, [
        h('div', { class: 'list-title' }, signalDisplayName(item)),
        startButton,
      ])
    );
    dom.signalPreview.appendChild(h('div', { class: 'list-sub' }, signalDisplayMeta(item)));
    if (state.startError) {
      dom.signalPreview.appendChild(
        h('div', { class: 'inline-error', role: 'alert' }, state.startError)
      );
    }
    const details = h('details', {}, [
      h('summary', {}, 'Signal JSON'),
      h('pre', { class: 'code-block' }, prettyJson(signal)),
    ]);
    dom.signalPreview.appendChild(details);
  }

  function jobStatusKind(status) {
    const value = String(status || '').toLowerCase();
    if (['completed', 'done', 'succeeded', 'success'].includes(value)) return 'supported';
    if (['failed', 'error', 'cancelled'].includes(value)) return 'refuted';
    if (['queued', 'running', 'pending', 'started', 'in_progress'].includes(value)) return 'warning';
    return 'unknown';
  }

  function renderJobs() {
    if (!dom.jobsList) return;
    dom.jobsState.replaceChildren();
    if (state.jobsLoading && !state.jobsLoaded) {
      dom.jobsState.appendChild(skeletonBlock(2));
      dom.jobsList.replaceChildren();
      return;
    }
    if (state.jobsError && !state.jobs.length) {
      dom.jobsState.appendChild(
        stateBlock('error', 'Cases unavailable', errorMessage(state.jobsError), 'Retry', loadJobs)
      );
      dom.jobsList.replaceChildren();
      return;
    }
    if (!state.jobs.length) {
      dom.jobsState.appendChild(
        stateBlock(
          'empty',
          'No cases yet',
          'Select a signal or paste signal JSON to start the first investigation.'
        )
      );
      dom.jobsList.replaceChildren();
      return;
    }
    dom.jobsState.replaceChildren();
    dom.jobsList.replaceChildren(
      ...state.jobs.map((job) => {
        const selected = job.job_id === state.selectedJobId;
        const button = h('button', {
          type: 'button',
          class: 'list-button',
          'aria-current': selected ? 'true' : 'false',
        }, [
          h('span', { class: 'list-title' }, [
            h('span', {}, textOr(job.incident_id || job.job_id, 'Case')),
            job.replay ? h('span', { class: 'replay-badge' }, 'Replay') : null,
          ]),
          h('span', { class: 'list-sub' }, textOr(job.symptom, 'No symptom text recorded.')),
          h('span', { class: 'list-meta' }, [
            `Status: ${humanize(job.status || 'unknown')}`,
            job.verdict ? `Verdict: ${verdictLabel(job.verdict)}` : null,
            job.severity ? `Severity: ${severityLabel(job.severity)}` : null,
            job.confidence ? `Confidence: ${confidenceLabel(job.confidence)}` : null,
          ].filter(Boolean).join(' | ')),
        ]);
        button.addEventListener('click', () => selectJob(job.job_id, { updateUrl: true }));
        return h('li', {}, button);
      })
    );
  }

  function stepStatusKind(status) {
    const value = String(status || '').toLowerCase();
    if (['ok', 'completed', 'success', 'succeeded'].includes(value)) return 'supported';
    if (['error', 'failed', 'failure'].includes(value)) return 'refuted';
    if (['fallback', 'warning', 'skipped', 'partial'].includes(value)) return 'warning';
    return 'unknown';
  }

  function renderLiveSteps() {
    if (!dom.liveSteps) return;
    dom.liveState.replaceChildren();
    dom.liveSteps.replaceChildren();
    dom.liveMeta.textContent = '';
    if (state.jobLoading) {
      dom.liveState.appendChild(skeletonBlock(3));
      return;
    }
    if (state.jobError) {
      dom.liveState.appendChild(
        stateBlock('error', 'Steps unavailable', errorMessage(state.jobError))
      );
      return;
    }
    if (!state.snapshot) {
      dom.liveState.appendChild(
        stateBlock('empty', 'No live run selected', 'Open a case to see its investigation steps.')
      );
      return;
    }
    const snapshot = state.snapshot;
    const metaParts = [];
    if (snapshot.status) metaParts.push(`Status: ${humanize(snapshot.status)}`);
    if (snapshot.state) metaParts.push(`State: ${humanize(snapshot.state)}`);
    if (state.liveEvents.length) metaParts.push(`Steps: ${state.liveEvents.length}`);
    if (snapshot.tool_calls !== null && snapshot.tool_calls !== undefined) {
      metaParts.push(`Tool calls: ${snapshot.tool_calls}`);
    }
    if (snapshot.tokens_used !== null && snapshot.tokens_used !== undefined) {
      metaParts.push(`Tokens: ${snapshot.tokens_used}`);
    }
    if (snapshot.replay) metaParts.push('Replay');
    dom.liveMeta.textContent = metaParts.join('; ');
    if (!state.liveEvents.length) {
      const running = isRunning(snapshot.status);
      dom.liveState.appendChild(
        stateBlock(
          'empty',
          running ? 'Waiting for the first step' : 'No steps recorded',
          running
            ? 'The event stream will add steps as the investigation runs.'
            : 'This case has no trace events to show.'
        )
      );
      return;
    }
    dom.liveSteps.replaceChildren(
      ...state.liveEvents.map((event) => {
        const status = textOr(event.status, 'recorded');
        const summary =
          event.decision_summary ||
          (event.error && (event.error.message || event.error.type)) ||
          (event.tool_call && event.tool_call.tool) ||
          'No summary recorded.';
        const head = h('div', { class: 'step-head' }, [
          h('span', { class: 'step-seq' }, event.seq !== undefined ? String(event.seq) : ''),
          h('span', { class: 'step-step' }, textOr(event.step || event.state, 'Step')),
          statusBadge(stepStatusKind(event.status), status),
          event.tool_call && event.tool_call.tool
            ? h('span', { class: 'step-meta' }, String(event.tool_call.tool))
            : null,
        ]);
        const metaParts = [];
        if (event.timestamp) metaParts.push(String(event.timestamp));
        if (event.latency_ms !== null && event.latency_ms !== undefined) {
          metaParts.push(`${event.latency_ms} ms`);
        }
        const body = h('div', {}, [
          head,
          h('div', { class: 'step-summary' }, String(summary)),
          metaParts.length
            ? h('div', { class: 'step-meta' }, metaParts.join(' | '))
            : null,
        ]);
        const ids = uniqueList([
          ...idList(event.evidence_id),
          ...idList(event.evidence_ids),
        ]);
        if (ids.length) {
          body.appendChild(h('div', { class: 'step-evidence' }, evidenceRefs(ids, 'investigation step')));
        }
        const detailPayload = {};
        if (event.tool_call) detailPayload.tool_call = event.tool_call;
        if (event.attributes && Object.keys(event.attributes).length) {
          detailPayload.attributes = event.attributes;
        }
        if (event.error) detailPayload.error = event.error;
        if (Object.keys(detailPayload).length) {
          body.appendChild(
            h('details', {}, [
              h('summary', {}, 'Step detail'),
              h('pre', { class: 'code-block' }, prettyJson(detailPayload)),
            ])
          );
        }
        return h('li', { class: 'step-item' }, body);
      })
    );
  }

  function renderCase() {
    if (!dom.caseState || !dom.caseContent) return;
    dom.caseState.replaceChildren();
    if (state.jobLoading) {
      dom.caseState.hidden = false;
      dom.caseState.appendChild(skeletonBlock(6));
      dom.caseContent.hidden = true;
      return;
    }
    if (state.jobError) {
      dom.caseState.hidden = false;
      dom.caseState.appendChild(
        stateBlock(
          'error',
          'Case could not be loaded',
          errorMessage(state.jobError),
          'Retry',
          () => selectJob(state.selectedJobId, { updateUrl: false })
        )
      );
      dom.caseContent.hidden = true;
      return;
    }
    if (!state.snapshot) {
      dom.caseState.hidden = false;
      dom.caseState.appendChild(
        stateBlock(
          'empty',
          'No case open',
          'Select a signal or case from the incident inbox to see what broke, why and what to decide. Nothing is applied in this console.',
          'Refresh inbox',
          refreshInbox
        )
      );
      dom.caseContent.hidden = true;
      return;
    }
    const snapshot = state.snapshot;
    if (snapshot.error || String(snapshot.status || '').toLowerCase() === 'failed') {
      const err = snapshot.error || {};
      const detail = [err.type, err.message].filter(Boolean).join(': ') || 'The investigation run failed.';
      dom.caseState.hidden = false;
      dom.caseState.appendChild(
        stateBlock(
          'error',
          'Run failed',
          `${detail} A failed run is still a real incident; the available evidence and steps remain below.`,
          'Retry case',
          () => selectJob(state.selectedJobId, { updateUrl: false })
        )
      );
    } else {
      dom.caseState.hidden = true;
    }
    dom.caseContent.hidden = false;
    renderCaseSummary(snapshot);
    renderCausal(snapshot);
    renderHypotheses(snapshot);
    renderLineageSection(snapshot);
    renderRemediation(snapshot);
    renderApproval(snapshot);
  }

  function confidenceScoreValue(confidence) {
    if (!confidence) return null;
    const raw = confidence.score;
    if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
    if (typeof raw === 'string' && raw.trim() !== '' && Number.isFinite(Number(raw))) {
      return Number(raw);
    }
    return null;
  }

  function confidenceRing(confidence) {
    const score = confidenceScoreValue(confidence);
    const level = confidenceLabel(confidence && confidence.level);
    const progressValue = score === null ? null : Math.max(0, Math.min(1, score));
    const pct = progressValue === null ? null : Math.round(progressValue * 100);
    const cx = 48;
    const cy = 48;
    const radius = 38;
    const circumference = 2 * Math.PI * radius;
    const svg = svgEl('svg', {
      class: 'confidence-ring__svg',
      viewBox: '0 0 96 96',
      role: 'img',
      'aria-label':
        score === null
          ? `Confidence ${level}, score not reported`
          : `Confidence ${level}, score ${score}`,
    });
    svg.appendChild(
      svgEl('circle', {
        class: 'ring-track',
        cx: String(cx),
        cy: String(cy),
        r: String(radius),
      })
    );
    if (progressValue !== null) {
      const progress = svgEl('circle', {
        class: 'ring-progress',
        cx: String(cx),
        cy: String(cy),
        r: String(radius),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      progress.setAttribute('stroke-dasharray', circumference.toFixed(2));
      progress.setAttribute(
        'stroke-dashoffset',
        (circumference * (1 - progressValue)).toFixed(2)
      );
      svg.appendChild(progress);
    }
    svg.appendChild(
      svgEl(
        'text',
        { class: 'ring-value', x: String(cx), y: String(cy + 6), 'text-anchor': 'middle' },
        pct === null ? '--' : `${pct}%`
      )
    );
    return h('div', { class: 'confidence-ring' }, svg);
  }

  function topRemediationOption() {
    const pkg = state.package || {};
    const diagnosis = currentDiagnosis() || {};
    const options = asArray(pkg.options).length
      ? asArray(pkg.options)
      : asArray(diagnosis.recommendations);
    return options[0] || null;
  }

  function scrollToRemediation(trigger) {
    const target = byId('remediation-section');
    if (!target) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    const heading = target.querySelector('h2');
    if (heading) {
      heading.setAttribute('tabindex', '-1');
      heading.focus({ preventScroll: true });
    }
    return trigger;
  }

  function renderCaseSummary(snapshot) {
    const section = byId('case-summary');
    if (!section) return;
    section.replaceChildren();
    const diagnosis = snapshot.diagnosis || {};
    const incident = snapshot.incident || {};
    const verdict = diagnosis.verdict || currentVerdict();
    const severity = diagnosis.severity || currentSeverity();
    const confidence = diagnosis.confidence || {};
    const confidenceLevel = confidence.level || (currentConfidence() && currentConfidence().level);
    const score = confidenceScoreValue(confidence);
    const verdictKey = String(verdict || '').toLowerCase();
    const inconclusive = ['inconclusive', 'insufficient_evidence'].includes(verdictKey);
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object'
      ? diagnosis.root_cause
      : {};
    const option = topRemediationOption();

    section.appendChild(h('h2', { class: 'visually-hidden' }, 'Case summary'));
    if (snapshot.replay) {
      section.appendChild(
        h('p', { class: 'replay-notice' }, [
          h('strong', {}, 'Replay from saved job.'),
          ' ',
          textOr(
            snapshot.replay_reason,
            'Live API calls did not load this case; values come from saved files.'
          ),
        ])
      );
    }

    const whyText = root.summary || root.mechanism || 'Root cause not reported.';
    const whyMeta = [];
    if (root.component) whyMeta.push(`Component: ${root.component}`);
    const brief = h('div', { class: 'hero-brief' }, [
      h('div', { class: 'brief-block' }, [
        h('p', { class: 'brief-label' }, 'What broke'),
        h('p', { class: 'brief-symptom' }, textOr(incident.symptom, 'No symptom text recorded.')),
      ]),
      h('div', { class: 'brief-block' }, [
        h('p', { class: 'brief-label' }, 'Why'),
        h('p', { class: 'brief-text brief-why' }, String(whyText)),
        whyMeta.length ? h('p', { class: 'brief-meta' }, whyMeta.join(' | ')) : null,
      ]),
      h('div', { class: 'brief-block brief-block--change' }, [
        h('p', { class: 'brief-label' }, 'What to change'),
        option
          ? h('div', {}, [
              h('div', { class: 'brief-change-row' }, [
                h(
                  'button',
                  {
                    type: 'button',
                    class: 'brief-change',
                    onclick: (event) => scrollToRemediation(event.currentTarget),
                  },
                  textOr(option.title || option.id, 'Remediation option')
                ),
                h('span', { class: 'not-applied' }, textOr(option.diff_label, 'NOT APPLIED')),
              ]),
              option.target_file || option.target_setting || option.type
                ? h(
                    'p',
                    { class: 'brief-meta' },
                    `Target: ${textOr(option.target_file || option.target_setting || option.type)}`
                  )
                : null,
            ])
          : h(
              'p',
              { class: 'brief-text' },
              inconclusive
                ? 'No change proposed while the diagnosis is inconclusive. Missing evidence and next checks are in Remediation.'
                : 'No remediation option returned.'
            ),
      ]),
    ]);

    const stats = h('div', { class: 'hero-stats' }, [
      h('div', { class: `stat stat-card${inconclusive ? ' stat--inconclusive' : ''}` }, [
        h('div', { class: 'stat-label' }, 'Verdict'),
        h('div', { class: 'stat-value' }, verdictLabel(verdict)),
      ]),
      h('div', { class: 'stat stat-card' }, [
        h('div', { class: 'stat-label' }, 'Severity'),
        h('div', { class: 'stat-value' }, severityLabel(severity)),
      ]),
    ]);
    const confidenceBlock = h('div', { class: 'confidence-block stat-card' }, [
      confidenceRing(confidence),
      h('div', { class: 'confidence-copy' }, [
        h('div', { class: 'stat-label' }, 'Confidence'),
        h('div', { class: 'confidence-level' }, confidenceLabel(confidenceLevel)),
        h(
          'div',
          { class: 'stat-detail' },
          score === null ? 'Score not reported' : `Score ${score}`
        ),
      ]),
    ]);
    const side = h('div', { class: 'hero-side' }, [stats, confidenceBlock]);
    if (state.exhibitOrder.length) {
      const action = h('button', {
        type: 'button',
        class: 'key key--small key--quiet',
      }, `Open exhibits (${state.exhibitOrder.length})`);
      action.addEventListener('click', () => openEvidence(state.exhibitOrder[0], action));
      side.appendChild(h('div', { class: 'hero-actions' }, action));
    }
    section.appendChild(h('div', { class: 'hero-grid' }, [brief, side]));

    const windowInfo = incident.window || {};
    const meta = metaGrid([
      { label: 'Job id', value: snapshot.job_id, mono: true },
      { label: 'Trace id', value: textOr(snapshot.trace_id, 'Not reported'), mono: true },
      {
        label: 'Window',
        value: `${textOr(windowInfo.start, 'start not reported')} to ${textOr(windowInfo.end, 'end not reported')}`,
        mono: true,
      },
      { label: 'Failure domain', value: humanize(diagnosis.failure_domain, 'Not reported') },
      {
        label: 'Tool calls',
        value:
          snapshot.tool_calls !== null && snapshot.tool_calls !== undefined
            ? String(snapshot.tool_calls)
            : 'Not reported',
        mono: true,
      },
      {
        label: 'Tokens used',
        value:
          snapshot.tokens_used !== null && snapshot.tokens_used !== undefined
            ? String(snapshot.tokens_used)
            : 'Not reported',
        mono: true,
      },
      { label: 'State', value: humanize(snapshot.state, 'Not reported') },
      { label: 'Status', value: humanize(snapshot.status, 'Not reported') },
      incident.services && incident.services.length
        ? { label: 'Services', value: asArray(incident.services).join(', ') }
        : null,
      incident.assets && incident.assets.length
        ? { label: 'Assets', value: asArray(incident.assets).join(', ') }
        : null,
    ]);
    section.appendChild(
      h('details', { class: 'run-details' }, [
        h('summary', {}, 'Run details'),
        meta || h('div', { class: 'state-text' }, 'No run details recorded.'),
      ])
    );

    const reasons = asArray(confidence.reasons);
    if (reasons.length) {
      section.appendChild(
        h('details', { class: 'confidence-reasons' }, [
          h('summary', {}, `Confidence reasons (${reasons.length})`),
          h(
            'ul',
            { class: 'reasons-list' },
            reasons.map((reason) => {
              const text = String(reason);
              return h('li', { class: 'reason-item' }, [
                h('div', {}, text),
                evidenceRefsFromText(text, 'confidence reason'),
              ]);
            })
          ),
        ])
      );
    }
  }

  function renderCausal(snapshot) {
    const section = byId('causal-section');
    if (!section) return;
    section.replaceChildren();
    const diagnosis = snapshot.diagnosis || {};
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object'
      ? diagnosis.root_cause
      : null;
    const chain = asArray(diagnosis.causal_chain);
    const timeline = asArray(diagnosis.timeline);
    const useTimeline = !chain.length && timeline.length > 0;
    const steps = chain.length ? chain : timeline;

    section.appendChild(
      h('div', { class: 'case-section-head' }, [
        h('div', {}, [
          h('h2', { id: 'causal-heading' }, 'Causal chain'),
          h(
            'p',
            { class: 'section-hint' },
            'Trail from root cause to symptom. Each link opens its evidence.'
          ),
        ]),
      ])
    );

    const hasRoot = Boolean(root && (root.summary || root.component || root.mechanism));
    if (!steps.length && !hasRoot) {
      section.appendChild(
        stateBlock(
          'empty',
          'No causal chain emitted',
          'This case has no traced trail. The evidence list and investigation steps remain available.',
          state.exhibitOrder.length ? 'Open exhibits' : null,
          state.exhibitOrder.length
            ? () => openEvidence(state.exhibitOrder[0], null)
            : null
        )
      );
      return;
    }

    const trail = h('ol', { class: 'causal-trail' });
    if (hasRoot) {
      const rootBlock = h('div', { class: 'causal-root' }, [
        h('div', { class: 'causal-root-kicker' }, 'Root cause'),
        h(
          'p',
          { class: 'causal-root-summary' },
          textOr(root.summary || root.mechanism, 'Root cause summary not reported.')
        ),
        metaGrid([
          root.component ? { label: 'Component', value: String(root.component), mono: true } : null,
          root.mechanism ? { label: 'Mechanism', value: String(root.mechanism) } : null,
          root.trigger ? { label: 'Trigger', value: String(root.trigger) } : null,
          root.onset_at ? { label: 'Onset', value: String(root.onset_at), mono: true } : null,
        ]),
      ]);
      rootBlock.appendChild(
        h('div', { class: 'causal-root-meta' }, evidenceRefs(root.evidence_ids, 'root cause'))
      );
      trail.appendChild(
        h('li', { class: 'causal-step causal-step--root' }, [
          h('div', { class: 'causal-marker causal-marker--root', 'aria-hidden': 'true' }, '0'),
          h('div', { class: 'causal-step-body' }, rootBlock),
        ])
      );
    }

    if (!steps.length) {
      section.appendChild(trail);
      section.appendChild(
        stateBlock(
          'empty',
          'No further causal steps',
          'The root cause is shown above, but no step-by-step trail was emitted.',
          state.exhibitOrder.length ? 'Open exhibits' : null,
          state.exhibitOrder.length
            ? () => openEvidence(state.exhibitOrder[0], null)
            : null
        )
      );
      return;
    }

    steps.forEach((step, index) => {
      const claim = useTimeline
        ? step.description || 'Timeline event'
        : step.claim || step.description || 'Step not reported.';
      const ids = idList(step.evidence_ids);
      const firstId = ids[0] || null;
      const markerText = !useTimeline && step.step !== undefined && step.step !== null
        ? String(step.step)
        : String(index + 1);
      const metaParts = [];
      const component = useTimeline ? step.asset : step.component;
      if (component) metaParts.push(String(component));
      const mechanism = useTimeline ? step.phase : step.mechanism;
      if (mechanism) metaParts.push(String(mechanism));
      if (step.at || step.timestamp) metaParts.push(String(step.at || step.timestamp));

      let claimNode;
      if (firstId) {
        claimNode = h('button', {
          type: 'button',
          class: 'causal-claim',
          aria: { label: `${claim}. Open exhibit ${exhibitLabel(firstId)}.` },
        }, claim);
        claimNode.addEventListener('click', () => openEvidence(firstId, claimNode));
      } else {
        claimNode = h('div', { class: 'causal-claim causal-claim--static' }, claim);
      }
      const isLast = index === steps.length - 1;
      const content = [
        claimNode,
        metaParts.length
          ? h('div', { class: 'causal-step-meta' }, metaParts.join(' | '))
          : null,
        step.evidence_quote
          ? h('blockquote', { class: 'causal-quote' }, String(step.evidence_quote))
          : null,
        h('div', {}, evidenceRefs(ids, 'causal step')),
      ];
      if (isLast) {
        content.push(h('div', { class: 'causal-end' }, 'Symptom at end of trail'));
      }
      trail.appendChild(
        h('li', { class: `causal-step${isLast ? ' causal-step--symptom' : ''}` }, [
          h(
            'div',
            {
              class: `causal-marker${isLast ? ' causal-marker--symptom' : ''}`,
              'aria-hidden': 'true',
            },
            markerText
          ),
          h('div', { class: 'causal-step-body' }, content),
        ])
      );
    });
    section.appendChild(trail);
  }

  function normalizedHypotheses() {
    const snapshot = state.snapshot || {};
    const diagnosis = snapshot.diagnosis || {};
    const pkg = state.package || {};
    const items = [];
    const seenIds = new Set();
    const seenStatements = new Set();

    function add(item, defaultStatus) {
      if (!item || typeof item !== 'object') return;
      const id = String(item.hypothesis_id || item.id || '').trim();
      const statement = String(item.statement || item.claim || '')
        .replace(/\s+/g, ' ')
        .trim();
      if (!id && !statement) return;
      const keyId = id.toLowerCase();
      const keyStmt = statement.toLowerCase();
      if ((keyId && seenIds.has(keyId)) || (keyStmt && seenStatements.has(keyStmt))) return;
      if (keyId) seenIds.add(keyId);
      if (keyStmt) seenStatements.add(keyStmt);
      const rawStatus = String(item.status || defaultStatus || 'active').toLowerCase();
      let kind = 'unknown';
      if (['selected', 'supported', 'confirmed'].includes(rawStatus)) kind = 'supported';
      else if (['rejected', 'refuted', 'ruled_out', 'ruled-out'].includes(rawStatus)) kind = 'refuted';
      items.push({
        id,
        statement,
        kind,
        component: item.component,
        failure_domain: item.failure_domain,
        mechanism: item.mechanism,
        trigger: item.trigger,
        supporting_evidence_ids: [
          ...idList(item.supporting_evidence_ids),
          ...idList(item.evidence_ids),
        ],
        contradicting_evidence_ids: idList(item.contradicting_evidence_ids),
        reason_rejected: item.reason_rejected || item.rejection_reason || '',
        evidence_quote: item.evidence_quote || '',
        score: item.score_at_rejection !== undefined ? item.score_at_rejection : item.score,
      });
    }

    for (const item of asArray(snapshot.hypotheses)) add(item, 'active');
    for (const item of asArray(diagnosis.rejected_hypotheses)) {
      add(Object.assign({}, item, { status: 'rejected' }), 'rejected');
    }
    for (const item of asArray(pkg.rejected_causes)) {
      add(Object.assign({}, item, { status: 'rejected' }), 'rejected');
    }
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object'
      ? diagnosis.root_cause
      : null;
    if (
      root &&
      !items.some((item) => item.kind === 'supported') &&
      (root.summary || root.component || root.mechanism)
    ) {
      add(
        {
          id: 'hyp-selected-cause',
          statement: root.summary || root.mechanism || 'Selected root cause',
          component: root.component,
          failure_domain: diagnosis.failure_domain,
          mechanism: root.mechanism,
          trigger: root.trigger,
          supporting_evidence_ids: idList(root.evidence_ids),
          status: 'selected',
        },
        'selected'
      );
    }
    return items;
  }

  function renderHypotheses(snapshot) {
    const section = byId('hypotheses-section');
    if (!section) return;
    section.replaceChildren();
    section.appendChild(
      h('div', { class: 'case-section-head' }, [
        h('div', {}, [
          h('h2', { id: 'hypotheses-heading' }, 'Hypothesis board'),
          h(
            'p',
            { class: 'section-hint' },
            'Supported, Still open and Ruled out. Each entry names the evidence that decided it.'
          ),
        ]),
      ])
    );
    const items = normalizedHypotheses();
    if (!items.length) {
      section.appendChild(
        stateBlock(
          'empty',
          'No hypotheses recorded',
          'This case has no hypothesis board entries. The evidence list and causal trail remain available.'
        )
      );
      return;
    }
    const groups = [
      { kind: 'supported', label: 'Supported' },
      { kind: 'unknown', label: 'Still open' },
      { kind: 'refuted', label: 'Ruled out' },
    ];
    for (const group of groups) {
      const members = items.filter((item) => item.kind === group.kind);
      if (!members.length) continue;
      const groupNode = h('div', { class: 'hypothesis-group' }, [
        h('div', { class: 'hypothesis-group-head' }, [
          statusBadge(group.kind, group.label),
          h('span', { class: 'hypothesis-group-count' }, String(members.length)),
        ]),
        h(
          'div',
          { class: 'hypothesis-list' },
          members.map((item) => {
            const metaParts = [];
            if (item.component) metaParts.push(String(item.component));
            if (item.failure_domain) metaParts.push(`Domain: ${humanize(item.failure_domain)}`);
            if (item.mechanism) metaParts.push(String(item.mechanism));
            if (item.trigger && item.trigger !== 'unknown') metaParts.push(`Trigger: ${item.trigger}`);
            const decidingIds =
              item.kind === 'refuted'
                ? item.contradicting_evidence_ids
                : item.supporting_evidence_ids.length
                ? item.supporting_evidence_ids
                : item.contradicting_evidence_ids;
            const decidingLabel =
              item.kind === 'refuted'
                ? 'Ruled out by'
                : item.kind === 'supported'
                ? 'Supported by'
                : 'Evidence so far';
            const body = [
              h('div', { class: 'hypothesis-head' }, [
                statusBadge(
                  item.kind,
                  { supported: 'Supported', refuted: 'Ruled out', unknown: 'Still open' }[item.kind]
                ),
                h('div', { class: 'hypothesis-statement' }, item.statement || 'Statement not reported.'),
              ]),
              metaParts.length
                ? h('div', { class: 'hypothesis-meta' }, metaParts.join(' | '))
                : null,
              h('div', { class: 'hypothesis-decided' }, [
                h('span', {}, `${decidingLabel}:`),
                evidenceRefs(decidingIds, 'hypothesis'),
              ]),
              item.reason_rejected
                ? h('div', { class: 'hypothesis-reason' }, String(item.reason_rejected))
                : null,
              item.evidence_quote
                ? h('div', { class: 'hypothesis-quote' }, `Quote: ${item.evidence_quote}`)
                : null,
              item.score !== null && item.score !== undefined
                ? h('div', { class: 'hypothesis-meta' }, `Score: ${item.score}`)
                : null,
            ];
            return h(
              'div',
              {
                class: `hypothesis${item.kind === 'refuted' ? ' hypothesis--refuted' : ''}`,
              },
              body
            );
          })
        ),
      ]);
      section.appendChild(groupNode);
    }
  }

  function inferLayer(name) {
    const value = String(name || '');
    if (value.includes('://') || value.startsWith('carrier-api')) return 'source';
    const prefix = value.split('.')[0].toLowerCase();
    if (['raw', 'staging', 'marts', 'mart', 'ops', 'config', 'warehouse'].includes(prefix)) {
      return prefix === 'marts' ? 'mart' : prefix;
    }
    return 'unknown';
  }

  function layerRank(layer, name) {
    const key = String(layer || inferLayer(name)).toLowerCase();
    const order = {
      source: 0,
      http: 0,
      config: 0,
      raw: 1,
      staging: 2,
      mart: 3,
      marts: 3,
      warehouse: 3,
      artifact: 4,
      ops: 5,
      unknown: 2,
    };
    return order[key] !== undefined ? order[key] : 2;
  }

  function lineageFromDocument(documentNode, incident) {
    const doc = documentNode || {};
    const nodes = [];
    const byName = new Map();
    function addNode(node) {
      if (!node || !node.name || byName.has(node.name)) return;
      const clean = {
        name: String(node.name),
        layer: node.layer || inferLayer(node.name),
        upstream: asArray(node.upstream).map(String),
      };
      byName.set(clean.name, clean);
      nodes.push(clean);
    }
    for (const source of asArray(doc.sources)) {
      addNode({ name: source.name, layer: source.type || 'source', upstream: [] });
    }
    for (const dataset of asArray(doc.datasets)) {
      addNode({ name: dataset.name, layer: dataset.layer, upstream: dataset.upstream });
    }
    for (const artifact of asArray(doc.artifacts)) {
      addNode({
        name: artifact.name,
        layer: artifact.layer || 'artifact',
        upstream: artifact.upstream,
      });
    }
    const edges = [];
    for (const node of nodes) {
      for (const upstream of node.upstream) {
        if (!byName.has(upstream)) {
          const source = asArray(doc.sources).find((item) => item.name === upstream);
          addNode({
            name: upstream,
            layer: source ? source.type || 'source' : inferLayer(upstream),
            upstream: [],
          });
        }
        edges.push({ from: node.name, to: upstream });
      }
    }
    const terms = []
      .concat(asArray(incident && incident.assets))
      .concat(asArray(incident && incident.services))
      .concat(incident && incident.symptom ? [incident.symptom] : [])
      .filter(Boolean)
      .map(String);
    const seeds = nodes
      .filter((node) =>
        terms.some(
          (term) =>
            node.name.includes(term) ||
            (term.length > 3 && term.includes(node.name)) ||
            (node.layer && term.toLowerCase().includes(String(node.layer).toLowerCase()))
        )
      )
      .map((node) => node.name);
    return {
      available: true,
      nodes,
      edges,
      seeds,
      upstream_order: seeds,
    };
  }

  function normalizeLineage(source, incident) {
    if (!source || typeof source !== 'object') return null;
    if (source.nodes && source.edges) {
      const nodes = [];
      const byName = new Map();
      function add(node) {
        if (!node || !node.name || byName.has(node.name)) return;
        const clean = {
          name: String(node.name),
          layer: node.layer || inferLayer(node.name),
          upstream: asArray(node.upstream).map(String),
        };
        byName.set(clean.name, clean);
        nodes.push(clean);
      }
      for (const node of asArray(source.nodes)) add(node);
      for (const edge of asArray(source.edges)) {
        if (edge && edge.from && !byName.has(edge.from)) {
          add({ name: edge.from, layer: inferLayer(edge.from), upstream: [] });
        }
        if (edge && edge.to && !byName.has(edge.to)) {
          add({ name: edge.to, layer: inferLayer(edge.to), upstream: [] });
        }
      }
      return {
        available: true,
        nodes,
        edges: asArray(source.edges)
          .filter((edge) => edge && edge.from && edge.to)
          .map((edge) => ({ from: String(edge.from), to: String(edge.to) })),
        seeds: asArray(source.seeds).map(String),
        upstream_order: asArray(source.upstream_order).map(String),
      };
    }
    if (source.document) return lineageFromDocument(source.document, incident);
    if (source.sources || source.datasets) return lineageFromDocument(source, incident);
    return null;
  }

  async function loadLineageFallback() {
    state.lineageFallback = 'loading';
    state.lineageFallbackError = null;
    if (state.snapshot) renderLineageSection(state.snapshot);
    try {
      const data = await apiFetch('/api/lineage');
      state.lineageFallback = normalizeLineage(data, currentIncident());
    } catch (err) {
      state.lineageFallback = null;
      state.lineageFallbackError = err;
    }
    if (state.snapshot) renderLineageSection(state.snapshot);
  }

  function renderLineageSvg(lineage) {
    const layerOrder = ['source', 'config', 'raw', 'staging', 'mart', 'artifact', 'ops', 'unknown'];
    const nodes = asArray(lineage.nodes);
    const edges = asArray(lineage.edges);
    const seeds = new Set(asArray(lineage.seeds));
    const rankOf = new Map();
    for (const node of nodes) rankOf.set(node.name, layerRank(node.layer, node.name));
    const columns = new Map();
    for (const node of nodes) {
      const rank = rankOf.get(node.name);
      if (!columns.has(rank)) columns.set(rank, []);
      columns.get(rank).push(node);
    }
    const ranks = [...columns.keys()].sort((a, b) => a - b);
    if (!ranks.length) return null;
    const nodeWidth = 240;
    const nodeHeight = 55;
    const gapX = 42;
    const gapY = 21;
    const pad = 5;
    const maxRows = Math.max(...ranks.map((rank) => columns.get(rank).length));
    const width = pad * 2 + ranks.length * nodeWidth + (ranks.length - 1) * gapX;
    const height = pad * 2 + maxRows * nodeHeight + (maxRows - 1) * gapY;
    const positions = new Map();
    ranks.forEach((rank, columnIndex) => {
      const column = columns.get(rank).slice().sort((a, b) => a.name.localeCompare(b.name));
      column.forEach((node, rowIndex) => {
        positions.set(node.name, {
          x: pad + columnIndex * (nodeWidth + gapX),
          y: pad + rowIndex * (nodeHeight + gapY),
        });
      });
    });
    const svg = svgEl('svg', {
      class: 'lineage-svg',
      viewBox: `0 0 ${width} ${height}`,
      role: 'img',
      'aria-label': `Lineage graph with ${nodes.length} nodes and ${edges.length} links. Upstream is on the left, downstream on the right.`,
    });
    const defs = svgEl('defs');
    const marker = svgEl('marker', {
      id: 'lineage-arrow',
      viewBox: '0 0 6 6',
      refX: '5',
      refY: '3',
      markerWidth: '6',
      markerHeight: '6',
      orient: 'auto-start-reverse',
    });
    marker.appendChild(svgEl('path', { d: 'M0,0 L6,3 L0,6 z', class: 'lineage-arrow' }));
    defs.appendChild(marker);
    svg.appendChild(defs);
    for (const edge of edges) {
      const fromPos = positions.get(edge.from);
      const toPos = positions.get(edge.to);
      if (!fromPos || !toPos) continue;
      const fromRank = rankOf.get(edge.from);
      const toRank = rankOf.get(edge.to);
      let left = fromPos;
      let right = toPos;
      if (fromRank > toRank) {
        left = toPos;
        right = fromPos;
      }
      const x1 = left.x + nodeWidth;
      const y1 = left.y + nodeHeight / 2;
      const x2 = right.x;
      const y2 = right.y + nodeHeight / 2;
      svg.appendChild(
        svgEl('line', {
          class: 'lineage-edge',
          x1: String(x1),
          y1: String(y1),
          x2: String(x2),
          y2: String(y2),
          'marker-end': 'url(#lineage-arrow)',
        })
      );
    }
    for (const node of nodes) {
      const pos = positions.get(node.name);
      if (!pos) continue;
      const group = svgEl('g', {
        class: `lineage-node${seeds.has(node.name) ? ' lineage-node--seed' : ''}`,
      });
      const title = svgEl('title', {}, `${node.name} (${node.layer})`);
      group.appendChild(title);
      group.appendChild(
        svgEl('rect', {
          x: String(pos.x),
          y: String(pos.y),
          width: String(nodeWidth),
          height: String(nodeHeight),
          rx: '13',
        })
      );
      group.appendChild(
        svgEl(
          'text',
          { x: String(pos.x + 10), y: String(pos.y + 22) },
          node.name.length > 32 ? `${node.name.slice(0, 29)}...` : node.name
        )
      );
      group.appendChild(
        svgEl(
          'text',
          { x: String(pos.x + 10), y: String(pos.y + 42), class: 'layer' },
          String(node.layer || 'unknown')
        )
      );
      svg.appendChild(group);
    }
    return svg;
  }

  function renderLineageSection(snapshot) {
    const section = byId('lineage-section');
    if (!section) return;
    section.replaceChildren();
    section.appendChild(
      h('div', { class: 'case-section-head' }, [
        h('div', {}, [
          h('h2', { id: 'lineage-heading' }, 'Lineage'),
          h(
            'p',
            { class: 'section-hint' },
            'Upstream components on the left, downstream components on the right.'
          ),
        ]),
      ])
    );
    let lineage = normalizeLineage(snapshot.lineage, snapshot.incident || {});
    if (!lineage || !lineage.nodes.length) {
      if (state.lineageFallback && state.lineageFallback !== 'loading') {
        lineage = state.lineageFallback;
      } else if (state.lineageFallback === 'loading') {
        section.appendChild(skeletonBlock(3));
        return;
      } else if (state.lineageFallbackError) {
        section.appendChild(
          stateBlock(
            'error',
            'Lineage unavailable',
            errorMessage(state.lineageFallbackError),
            'Retry',
            loadLineageFallback
          )
        );
        return;
      } else {
        section.appendChild(skeletonBlock(3));
        loadLineageFallback();
        return;
      }
    }
    if (!lineage || !lineage.nodes.length) {
      section.appendChild(
        stateBlock('empty', 'No lineage recorded', 'This case has no lineage nodes or links.')
      );
      return;
    }
    const svg = renderLineageSvg(lineage);
    if (svg) section.appendChild(h('div', { class: 'lineage-wrap' }, svg));
    section.appendChild(
      h('div', { class: 'lineage-legend' }, [
        h('span', {}, 'Accent border: incident seed'),
        h('span', {}, `${lineage.nodes.length} nodes, ${lineage.edges.length} links`),
      ])
    );
    const sorted = lineage.nodes
      .slice()
      .sort((a, b) => {
        const diff = layerRank(a.layer, a.name) - layerRank(b.layer, b.name);
        return diff !== 0 ? diff : a.name.localeCompare(b.name);
      });
    section.appendChild(
      h('details', {}, [
        h('summary', { class: 'key key--small' }, `Node list (${sorted.length})`),
        h(
          'ul',
          { class: 'lineage-list' },
          sorted.map((node) =>
            h('li', { class: 'lineage-list-item' }, [
              h('span', { class: 'lineage-node-name' }, node.name),
              h('span', {}, `Layer: ${node.layer || 'unknown'}`),
              asArray(node.upstream).length
                ? h('span', {}, `Upstream: ${node.upstream.join(', ')}`)
                : null,
              asArray(lineage.seeds).includes(node.name)
                ? statusBadge('supported', 'Seed')
                : null,
            ])
          )
        ),
      ])
    );
  }

  function renderDiff(diff) {
    const pre = h('pre', { class: 'diff', 'aria-label': 'Proposed diff, not applied' });
    const lines = String(diff || '').split('\n');
    for (const line of lines) {
      let cls = 'diff-line';
      if (line.startsWith('+++') || line.startsWith('---')) cls += ' diff-meta';
      else if (line.startsWith('@@')) cls += ' diff-hunk';
      else if (line.startsWith('+')) cls += ' diff-add';
      else if (line.startsWith('-')) cls += ' diff-del';
      pre.appendChild(h('span', { class: cls }, line || ' '));
    }
    return pre;
  }

  function optionEvidenceIds(option) {
    const ids = [...idList(option && option.evidence_ids)];
    for (const citation of asArray(option && option.citations)) {
      ids.push(...idList(citation && citation.evidence_ids));
    }
    return uniqueList(ids);
  }

  function optionListBlock(title, items, emptyText) {
    const clean = asArray(items).filter((item) => item !== null && item !== undefined && item !== '');
    const block = h('div', { class: 'option-block' }, [h('h3', {}, title)]);
    if (!clean.length) {
      block.appendChild(h('p', {}, emptyText));
      return block;
    }
    block.appendChild(
      h(
        'ul',
        {},
        clean.map((item) => h('li', {}, typeof item === 'object' ? prettyJson(item) : String(item)))
      )
    );
    return block;
  }

  function renderRemediation(snapshot) {
    const section = byId('remediation-section');
    if (!section) return;
    section.replaceChildren();
    const diagnosis = snapshot.diagnosis || {};
    const pkg = state.package || {};
    const options = asArray(pkg.options).length
      ? asArray(pkg.options)
      : asArray(diagnosis.recommendations);
    section.appendChild(
      h('div', { class: 'case-section-head' }, [
        h('div', {}, [
          h('h2', { id: 'remediation-heading' }, 'Remediation'),
          h(
            'p',
            { class: 'section-hint' },
            'Recommendation only. Every proposed change is labelled NOT APPLIED and nothing is executed here.'
          ),
        ]),
      ])
    );

    if (!options.length) {
      const verdictKey = String(diagnosis.verdict || currentVerdict() || '').toLowerCase();
      const inconclusive = ['inconclusive', 'insufficient_evidence'].includes(verdictKey);
      if (inconclusive) {
        const wrap = h('div', { class: 'state-block state-block--inconclusive' }, [
          h('div', { class: 'state-title' }, 'No fix proposed'),
          h(
            'div',
            { class: 'state-text' },
            'Diagnosis is inconclusive, so no remediation is proposed. Missing evidence and next checks are listed below.'
          ),
        ]);
        const missing = asArray(diagnosis.missing_evidence);
        if (missing.length) {
          const list = h('div', { class: 'missing-evidence' });
          for (const item of missing) {
            const sources = uniqueList(
              asArray(item && item.attempted_sources).flatMap((value) =>
                extractEvidenceIds(value).length ? extractEvidenceIds(value) : []
              )
            );
            list.appendChild(
              h('div', { class: 'missing-item' }, [
                h('div', { class: 'missing-title' }, textOr(item && item.description, 'Missing evidence item')),
                h(
                  'div',
                  { class: 'missing-meta' },
                  [
                    item && item.importance ? `Importance: ${item.importance}` : null,
                    item && item.would_change_verdict !== undefined
                      ? `Would change verdict: ${item.would_change_verdict ? 'yes' : 'no'}`
                      : null,
                  ].filter(Boolean).join(' | ')
                ),
                item && item.how_to_get
                  ? h('div', { class: 'missing-text' }, `How to get it: ${item.how_to_get}`)
                  : null,
                sources.length
                  ? h('div', { class: 'missing-text' }, [
                      h('span', {}, 'Attempted sources: '),
                      evidenceRefs(sources, 'missing evidence'),
                    ])
                  : null,
              ])
            );
          }
          wrap.appendChild(h('div', { class: 'option-block' }, [h('h3', {}, `Missing evidence (${missing.length})`), list]));
        } else {
          wrap.appendChild(h('p', { class: 'state-text' }, 'No missing evidence items were reported.'));
        }
        const checks = asArray(diagnosis.next_checks);
        if (checks.length) {
          wrap.appendChild(
            h('div', { class: 'option-block' }, [
              h('h3', {}, 'Next checks'),
              h(
                'ul',
                {},
                checks.map((check) =>
                  h('li', {}, typeof check === 'object' ? prettyJson(check) : String(check))
                )
              ),
            ])
          );
        }
        section.appendChild(wrap);
      } else {
        section.appendChild(
          stateBlock(
            'empty',
            'No remediation returned',
            'The diagnosis did not include a recommendation. No change is proposed.',
            state.exhibitOrder.length ? 'Open exhibits' : null,
            state.exhibitOrder.length
              ? () => openEvidence(state.exhibitOrder[0], null)
              : null
          )
        );
      }
      return;
    }

    options.forEach((option, index) => {
      const targetParts = [];
      if (option.type) targetParts.push(String(option.type));
      if (option.target_file) targetParts.push(String(option.target_file));
      if (option.target_setting) targetParts.push(String(option.target_setting));
      const summary = h('summary', {}, [
        h('div', {}, [
          h('div', { class: 'option-title' }, textOr(option.title || option.id, 'Remediation option')),
          targetParts.length
            ? h('div', { class: 'option-sub' }, targetParts.join(' | '))
            : null,
        ]),
        h('span', { class: 'not-applied' }, textOr(option.diff_label, 'NOT APPLIED')),
      ]);
      const details = h('details', { class: 'option', open: index === 0 }, [summary]);
      const body = h('div', { class: 'option-body' });
      if (option.why) {
        body.appendChild(
          h('div', { class: 'option-block' }, [
            h('h3', {}, 'Why'),
            h('p', {}, String(option.why)),
          ])
        );
      }
      const diffBlock = h('div', { class: 'option-block' }, [h('h3', {}, 'Proposed diff')]);
      if (option.diff_withheld) {
        diffBlock.appendChild(
          stateBlock(
            'warning',
            'Diff withheld',
            textOr(option.unsafe_reason, 'The diff was withheld because it did not pass the safety check.')
          )
        );
      } else if (option.diff) {
        diffBlock.appendChild(renderDiff(option.diff));
      } else {
        diffBlock.appendChild(h('p', {}, 'No diff text supplied.'));
      }
      if (option.temp_copy_check && option.temp_copy_check.detail) {
        diffBlock.appendChild(
          h('p', { class: 'option-sub' }, `Safety check: ${option.temp_copy_check.detail}`)
        );
      }
      body.appendChild(diffBlock);
      body.appendChild(optionListBlock('Risks', option.risks, 'No risks listed.'));
      body.appendChild(
        optionListBlock('Validation', option.validation_steps, 'No validation steps listed.')
      );
      body.appendChild(
        optionListBlock('Rollback', option.rollback_steps, 'No rollback steps listed.')
      );
      if (option.if_nothing_done) {
        body.appendChild(
          h('div', { class: 'option-block' }, [
            h('h3', {}, 'If nothing is done'),
            h('p', {}, String(option.if_nothing_done)),
          ])
        );
      }
      body.appendChild(
        optionListBlock(
          'Impacted components',
          option.impacted_components,
          'No impacted components listed.'
        )
      );
      const evidenceIds = optionEvidenceIds(option);
      body.appendChild(
        h('div', { class: 'option-block' }, [
          h('h3', {}, 'Evidence'),
          evidenceRefs(evidenceIds, 'remediation option'),
        ])
      );
      const citations = asArray(option.citations);
      if (citations.length) {
        const citationDetails = h('details', { class: 'option-block' }, [
          h('summary', { class: 'key key--small' }, `Citations (${citations.length})`),
        ]);
        const list = h('ul', {});
        for (const citation of citations) {
          const claim = textOr(citation && citation.claim, 'Citation');
          const citIds = idList(citation && citation.evidence_ids);
          list.appendChild(
            h('li', {}, [
              h('div', {}, claim),
              citIds.length ? evidenceRefs(citIds, 'citation') : null,
            ])
          );
        }
        citationDetails.appendChild(list);
        body.appendChild(citationDetails);
      }
      details.appendChild(body);
      section.appendChild(details);
    });
  }

  function decisionStatusKind(status) {
    const value = String(status || '').toLowerCase();
    if (value === 'approved') return 'supported';
    if (value === 'rejected') return 'refuted';
    if (value === 'sent_back' || value === 'send_back') return 'warning';
    return 'unknown';
  }

  function decisionRecordKind(decision) {
    const value = String(decision || '').toLowerCase();
    if (value === 'approve' || value === 'approved') return 'supported';
    if (value === 'reject' || value === 'rejected') return 'refuted';
    return 'warning';
  }

  function renderApproval(snapshot) {
    const section = byId('approval-section');
    if (!section) return;
    section.replaceChildren();
    section.appendChild(
      h('div', { class: 'case-section-head' }, [
        h('div', {}, [
          h('h2', { id: 'approval-heading' }, 'Approval gate'),
          h(
            'p',
            { class: 'section-hint' },
            'Approve, Reject and Send back record the decision only. Nothing is applied or executed here.'
          ),
        ]),
      ])
    );
    const status = String(snapshot.status || '').toLowerCase();
    const pkg = state.package;
    const pkgError = state.packageError;
    if (!pkg) {
      if (isRunning(status)) {
        section.appendChild(
          stateBlock(
            'empty',
            'Approval package pending',
            'The approval package appears after diagnosis finishes.'
          )
        );
        return;
      }
      if (
        !pkgError &&
        snapshot.replay &&
        (snapshot.approval_package_version === null ||
          snapshot.approval_package_version === undefined)
      ) {
        section.appendChild(
          stateBlock(
            'empty',
            'No approval package stored',
            'This saved job has no approval package. The remediation section still shows any diagnosis recommendations.'
          )
        );
        return;
      }
      if (pkgError) {
        if (pkgError.status === 404 && snapshot.replay) {
          section.appendChild(
            stateBlock(
              'empty',
              'No approval package stored',
              'This saved job has no approval package. The remediation section still shows any diagnosis recommendations.'
            )
          );
        } else {
          section.appendChild(
            stateBlock(
              'error',
              'Approval package unavailable',
              errorMessage(pkgError),
              'Retry approval package',
              () => refreshSelectedJob(state.selectedJobId, state.loadToken, true)
            )
          );
        }
        return;
      }
      if (status === 'failed') {
        section.appendChild(
          stateBlock(
            'error',
            'Approval gate unavailable',
            'The run failed before an approval package was created.'
          )
        );
        return;
      }
      section.appendChild(
        stateBlock(
          'empty',
          'No approval package yet',
          'The approval package is not available for this case.'
        )
      );
      return;
    }

    const replay = Boolean(pkg.replay || snapshot.replay);
    if (replay) {
      section.appendChild(
        h('p', { class: 'replay-notice' }, [
          h('strong', {}, 'Replay approval gate.'),
          ' Decisions are recorded in a local replay log. Nothing is applied or rerun.',
        ])
      );
    }
    section.appendChild(
      h('p', { class: 'approval-rule' }, [
        'Decision status: ',
      ])
    );
    const statusLine = section.lastChild;
    statusLine.appendChild(
      statusBadge(
        decisionStatusKind(pkg.decision_status),
        decisionStatusLabel(pkg.decision_status)
      )
    );
    statusLine.appendChild(document.createTextNode(' | Applied: no | Executed: no'));

    const meta = h('div', { class: 'approval-meta' }, [
      h('div', { class: 'approval-meta-item' }, [
        h('span', {}, 'Package: '),
        h('span', { class: 'mono' }, textOr(pkg.package_id, 'Not reported')),
      ]),
      h('div', { class: 'approval-meta-item' }, [
        h('span', {}, 'Version: '),
        h('span', { class: 'mono' }, textOr(pkg.package_version, 'Not reported')),
      ]),
      h('div', { class: 'approval-meta-item' }, [
        h('span', {}, 'Hash: '),
        h('span', { class: 'mono' }, textOr(pkg.package_hash || pkg.package_sha256, 'Not reported')),
      ]),
    ]);
    section.appendChild(meta);

    const decisions = asArray(pkg.package_decisions).length
      ? asArray(pkg.package_decisions)
      : pkg.latest_decision
      ? [pkg.latest_decision]
      : [];
    if (decisions.length) {
      section.appendChild(h('h3', {}, 'Recorded decisions'));
      section.appendChild(
        h(
          'div',
          { class: 'decision-list' },
          decisions.map((decision) => {
            const record = h('div', { class: 'decision-item' }, [
              h('div', { class: 'decision-item-head' }, [
                statusBadge(decisionRecordKind(decision.decision), decisionLabel(decision.decision)),
                h('span', { class: 'meta-text' }, `Reviewer: ${textOr(decision.reviewer, 'Not reported')}`),
                h('span', { class: 'meta-text' }, `Time: ${textOr(decision.time || decision.timestamp, 'Not reported')}`),
              ]),
            ]);
            if (decision.comment) {
              record.appendChild(
                h('div', { class: 'decision-comment' }, `Comment: ${decision.comment}`)
              );
            }
            return record;
          })
        )
      );
    }

    const latestDecision = pkg.latest_decision || decisions[decisions.length - 1] || null;
    const packageKey = `${pkg.package_id || ''}:${pkg.package_version || ''}:${pkg.package_hash || ''}`;
    if (!state.approvalDraft || state.approvalDraft.packageKey !== packageKey) {
      state.approvalDraft = { reviewer: '', comment: '', packageKey };
    }
    const draft = state.approvalDraft;
    const formDisabled = state.decisionBusy || Boolean(latestDecision);

    if (state.decisionMessage) {
      section.appendChild(
        h('div', { class: 'inline-success', role: 'status' }, state.decisionMessage)
      );
    }
    if (state.decisionError) {
      section.appendChild(
        h('div', { class: 'inline-error', role: 'alert' }, state.decisionError)
      );
    }
    if (latestDecision && !state.decisionMessage) {
      section.appendChild(
        h('div', { class: 'state-block' }, [
          h('div', { class: 'state-title' }, 'Decision recorded'),
          h(
            'div',
            { class: 'state-text' },
            `${decisionLabel(latestDecision.decision)} by ${textOr(latestDecision.reviewer, 'reviewer not reported')}. Nothing was applied.`
          ),
        ])
      );
    }

    const reviewer = h('input', {
      type: 'text',
      id: 'approval-reviewer',
      name: 'reviewer',
      autocomplete: 'off',
      placeholder: 'Your name',
      disabled: formDisabled,
      value: draft.reviewer,
    });
    reviewer.addEventListener('input', () => {
      draft.reviewer = reviewer.value;
    });
    const comment = h('textarea', {
      id: 'approval-comment',
      name: 'comment',
      rows: '3',
      placeholder: 'Optional for approve or reject; required for send back.',
      disabled: formDisabled,
    }, draft.comment);
    comment.addEventListener('input', () => {
      draft.comment = comment.value;
    });
    const buttons = [
      ['approve', 'Approve', 'key key--primary'],
      ['reject', 'Reject', 'key'],
      ['send_back', 'Send back', 'key'],
    ].map(([decision, label, cls]) => {
      const button = h('button', {
        type: 'button',
        class: cls,
        disabled: formDisabled,
      }, label);
      button.addEventListener('click', () => submitDecision(decision));
      return button;
    });
    const form = h('div', { class: 'approval-form', 'aria-busy': state.decisionBusy ? 'true' : 'false' }, [
      h('div', { class: 'field' }, [
        h('label', { for: 'approval-reviewer' }, 'Reviewer'),
        reviewer,
      ]),
      h('div', { class: 'field' }, [
        h('label', { for: 'approval-comment' }, 'Comment'),
        comment,
      ]),
      h('div', { class: 'form-actions' }, buttons),
    ]);
    if (latestDecision) {
      form.appendChild(
        h(
          'p',
          { class: 'approval-rule' },
          'This package version already has a recorded decision. The controls stay visible but disabled.'
        )
      );
    }
    section.appendChild(form);
  }

  async function submitDecision(decision) {
    const pkg = state.package;
    if (!pkg || state.decisionBusy || !state.snapshot) return;
    const draft = state.approvalDraft || { reviewer: '', comment: '' };
    const reviewer = (draft.reviewer || '').trim();
    const comment = (draft.comment || '').trim();
    state.decisionError = null;
    state.decisionMessage = null;
    if (!reviewer) {
      state.decisionError = 'Reviewer is required.';
      renderApproval(state.snapshot);
      return;
    }
    if (decision === 'send_back' && !comment) {
      state.decisionError = 'Send back requires a comment.';
      renderApproval(state.snapshot);
      return;
    }
    state.decisionBusy = true;
    renderApproval(state.snapshot);
    try {
      const result = await apiFetch(
        `/api/jobs/${encodeURIComponent(state.selectedJobId)}/approval-package/decisions`,
        {
          method: 'POST',
          body: {
            decision,
            reviewer,
            comment,
            package_version: pkg.package_version,
            package_hash: pkg.package_hash,
          },
        }
      );
      if (result && result.replay_note) {
        state.decisionMessage = String(result.replay_note);
      } else {
        const parts = ['Decision recorded. Nothing was applied.'];
        if (result && result.rerun) parts.push('The investigation was sent back for another round.');
        state.decisionMessage = parts.join(' ');
      }
      state.approvalDraft = { reviewer: '', comment: '', packageKey: '' };
      await refreshSelectedJob(state.selectedJobId, state.loadToken, true);
      await loadJobs({ skipAutoSelect: true });
      renderAll();
    } catch (err) {
      state.decisionError = errorMessage(err);
    } finally {
      state.decisionBusy = false;
      if (state.snapshot) renderApproval(state.snapshot);
    }
  }

  function updateEvidenceNav() {
    if (!dom.evidencePrev || !dom.evidenceNext) return;
    const order = state.exhibitOrder;
    const index = order.indexOf(state.activeExhibitId);
    dom.evidencePrev.disabled = index <= 0;
    dom.evidenceNext.disabled = index < 0 || index >= order.length - 1;
    if (index > 0) {
      dom.evidencePrev.setAttribute('aria-label', `Previous exhibit ${exhibitLabel(order[index - 1])}`);
    } else {
      dom.evidencePrev.setAttribute('aria-label', 'Previous exhibit');
    }
    if (index >= 0 && index < order.length - 1) {
      dom.evidenceNext.setAttribute('aria-label', `Next exhibit ${exhibitLabel(order[index + 1])}`);
    } else {
      dom.evidenceNext.setAttribute('aria-label', 'Next exhibit');
    }
  }

  function renderEvidenceContent(id) {
    if (!dom.evidenceDrawer) return;
    const label = exhibitLabel(id);
    const evidence = state.evidenceMap.get(id);
    dom.evidenceExhibitNumber.textContent = label;
    dom.evidenceTitle.textContent = evidence
      ? humanize(evidence.source, 'Evidence record')
      : 'Evidence not loaded';
    const body = dom.evidenceBody;
    body.replaceChildren();
    if (!evidence) {
      body.appendChild(
        stateBlock(
          'empty',
          'Evidence not loaded',
          `No record content is loaded for ${id}. The reference is still kept so the claim stays traceable.`
        )
      );
      body.appendChild(
        h('div', { class: 'exhibit-meta' }, [
          h('div', { class: 'exhibit-meta-row' }, [
            h('div', { class: 'exhibit-meta-term' }, 'Exhibit id'),
            h('div', { class: 'exhibit-meta-value' }, id),
          ]),
        ])
      );
      return;
    }
    const meta = h('div', { class: 'exhibit-meta' });
    const rows = [
      ['Exhibit', label],
      ['Evidence id', textOr(evidence.id, id)],
      ['Source', textOr(evidence.source, 'Not reported')],
      ['Timestamp', textOr(evidence.timestamp, 'Not reported')],
      ['SHA-256', textOr(evidence.sha256, 'Not reported')],
    ];
    for (const [term, value] of rows) {
      meta.appendChild(
        h('div', { class: 'exhibit-meta-row' }, [
          h('div', { class: 'exhibit-meta-term' }, term),
          h('div', { class: 'exhibit-meta-value' }, value),
        ])
      );
    }
    const flags = asArray(evidence.injection_flags);
    const flagRow = h('div', { class: 'exhibit-meta-row' }, [
      h('div', { class: 'exhibit-meta-term' }, 'Injection flags'),
      h('div', { class: 'exhibit-meta-value' }, flags.length ? statusBadge('warning', `${flags.length} flagged`) : 'None reported'),
    ]);
    meta.appendChild(flagRow);
    body.appendChild(meta);
    if (flags.length) {
      const flagList = h('ul', { class: 'option-list exhibit-flag' });
      for (const flag of flags) {
        flagList.appendChild(
          h('li', {}, typeof flag === 'object' ? prettyJson(flag) : String(flag))
        );
      }
      body.appendChild(flagList);
    }
    body.appendChild(
      h('div', { class: 'exhibit-section' }, [
        h('h3', {}, 'Arguments'),
        h('pre', { class: 'code-block' }, prettyJson(evidence.arguments || {})),
      ])
    );
    body.appendChild(
      h('div', { class: 'exhibit-section' }, [
        h('h3', {}, 'Masked content'),
        h(
          'pre',
          { class: 'code-block' },
          prettyJson(
            evidence.masked_content !== undefined && evidence.masked_content !== null
              ? evidence.masked_content
              : null
          )
        ),
      ])
    );
  }

  function openEvidence(id, trigger, options = {}) {
    if (!id || !dom.evidenceDrawer) return;
    if (!options.keepTrigger) {
      state.lastEvidenceTrigger = trigger || document.activeElement;
    }
    state.activeExhibitId = id;
    setUrlState({ exhibit: id });
    renderEvidenceContent(id);
    updateEvidenceNav();
    if (!dom.evidenceDrawer.open) {
      if (typeof dom.evidenceDrawer.showModal === 'function') {
        dom.evidenceDrawer.showModal();
      } else {
        dom.evidenceDrawer.setAttribute('open', '');
      }
    }
    if (dom.evidenceTitle) dom.evidenceTitle.focus();
  }

  function closeEvidence() {
    if (!dom.evidenceDrawer) return;
    if (typeof dom.evidenceDrawer.close === 'function') dom.evidenceDrawer.close();
    else dom.evidenceDrawer.removeAttribute('open');
  }

  function cacheDom() {
    const map = {
      topCaseNumber: 'top-case-number',
      topSeverity: 'top-severity',
      topVerdict: 'top-verdict',
      topReplay: 'top-replay',
      apiStatus: 'api-status',
      refreshBtn: 'refresh-btn',
      signalsState: 'signals-state',
      signalsList: 'signals-list',
      samplesDetails: 'samples-details',
      samplesSummary: 'samples-summary',
      samplesList: 'samples-list',
      signalPreview: 'signal-preview',
      pasteDetails: 'paste-details',
      pasteInput: 'paste-input',
      startPasteBtn: 'start-paste-btn',
      pasteError: 'paste-error',
      jobsState: 'jobs-state',
      jobsList: 'jobs-list',
      liveMeta: 'live-meta',
      liveState: 'live-state',
      liveSteps: 'live-steps',
      caseState: 'case-state',
      caseContent: 'case-content',
      evidenceDrawer: 'evidence-drawer',
      evidenceExhibitNumber: 'evidence-exhibit-number',
      evidenceTitle: 'evidence-title',
      evidencePrev: 'evidence-prev',
      evidenceNext: 'evidence-next',
      evidenceClose: 'evidence-close',
      evidenceBody: 'evidence-body',
    };
    for (const [key, id] of Object.entries(map)) dom[key] = byId(id);
  }

  function init() {
    cacheDom();
    state.approvalDraft = { reviewer: '', comment: '', packageKey: '' };
    if (dom.refreshBtn) dom.refreshBtn.addEventListener('click', refreshInbox);
    if (dom.startPasteBtn) dom.startPasteBtn.addEventListener('click', startFromPaste);
    if (dom.evidenceClose) dom.evidenceClose.addEventListener('click', closeEvidence);
    if (dom.evidencePrev) {
      dom.evidencePrev.addEventListener('click', () => {
        const index = state.exhibitOrder.indexOf(state.activeExhibitId);
        if (index > 0) {
          openEvidence(state.exhibitOrder[index - 1], null, { keepTrigger: true });
        }
      });
    }
    if (dom.evidenceNext) {
      dom.evidenceNext.addEventListener('click', () => {
        const index = state.exhibitOrder.indexOf(state.activeExhibitId);
        if (index >= 0 && index < state.exhibitOrder.length - 1) {
          openEvidence(state.exhibitOrder[index + 1], null, { keepTrigger: true });
        }
      });
    }
    if (dom.evidenceDrawer) {
      dom.evidenceDrawer.addEventListener('close', () => {
        state.activeExhibitId = null;
        setUrlState({ exhibit: null });
        const trigger = state.lastEvidenceTrigger;
        state.lastEvidenceTrigger = null;
        if (trigger && trigger.isConnected && typeof trigger.focus === 'function') {
          trigger.focus();
        }
      });
      dom.evidenceDrawer.addEventListener('click', (event) => {
        if (event.target === dom.evidenceDrawer) closeEvidence();
      });
    }
    window.addEventListener('beforeunload', closeEvents);
    renderAll();
    loadHealth();
    loadSignals();
    const initialJob = new URL(window.location.href).searchParams.get('job');
    if (initialJob) {
      loadJobs({ skipAutoSelect: true });
      selectJob(initialJob, { updateUrl: false });
    } else {
      loadJobs();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
