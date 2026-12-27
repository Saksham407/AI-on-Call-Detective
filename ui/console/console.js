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
    investigatingId: null,
    signalsTimer: null,
    startError: null,
    calm: false,
    lastDecisionKind: null,
    magnetEl: null,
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
    liveEvents: [],
    eventSource: null,
    pollTimer: null,
    refreshTimer: null,
    map: null,
    mapModel: null,
    traceEvents: [],
    currentTraceIndex: 0,
    verdictIndex: 0,
    evalIndex: 0,
    verdictLanded: true,
    explore: false,
    currentStep: 0,
    sheetMode: null,
    sheetNodeId: null,
    sheetTrigger: null,
    railCollapsed: false,
    playback: { playing: false, timer: null },
    evidenceMap: new Map(),
    exhibitOrder: [],
    exhibitNumber: new Map(),
    lineageFallback: null,
    lineageFallbackError: null,
    decisionBusy: false,
    decisionMessage: null,
    decisionError: null,
    approvalDraft: { reviewer: '', comment: '', packageKey: '' },
    pasteBusy: false,
    ringProgressEl: null,
    ringCircumference: 0,
    ringActual: 0,
    ringValueEl: null,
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
  const SEVERITY_LABELS = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low', info: 'Info' };
  const CONFIDENCE_LABELS = { high: 'High', medium: 'Medium', low: 'Low' };
  const DECISION_LABELS = { approve: 'Approve', reject: 'Reject', send_back: 'Send back' };
  const DECISION_STATUS_LABELS = {
    pending_review: 'Pending review',
    approved: 'Approved',
    rejected: 'Rejected',
    sent_back: 'Sent back',
  };
  const ICON_PATHS = {
    check: ['M3 8.5l3 2.8 7-6.8'],
    cross: ['M4 4l8 8', 'M12 4l-8 8'],
    return: ['M6 4L3 7l3 3', 'M3 7h6a3 3 0 0 1 0 6H7'],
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
      if (key === 'class') node.setAttribute('class', String(value));
      else if (key === 'text') node.textContent = String(value);
      else if (key === 'dataset') {
        for (const [dk, dv] of Object.entries(value)) node.dataset[dk] = String(dv);
      } else if (key === 'aria') {
        for (const [ak, av] of Object.entries(value)) {
          if (av !== null && av !== undefined && av !== false) node.setAttribute(`aria-${ak}`, String(av));
        }
      } else if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) node.setAttribute(key, '');
      else node.setAttribute(key, String(value));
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
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function icon(name) {
    const svg = svgEl('svg', { class: 'icon', viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
    for (const d of ICON_PATHS[name] || []) svg.appendChild(svgEl('path', { d }));
    return svg;
  }

  function statusBadge(kind, label) {
    const iconName = { supported: 'check', refuted: 'cross', warning: 'warning', unknown: 'question' }[kind] || 'question';
    return h('span', { class: `status status--${kind}` }, [icon(iconName), h('span', {}, label)]);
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
    if (typeof value === 'string') return value.match(/ev:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+/g) || [];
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
    return [...new Set(values.filter((v) => v !== null && v !== undefined && v !== ''))];
  }

  function prettyJson(value) {
    if (typeof value === 'string') return value;
    try { return JSON.stringify(value, null, 2); } catch (_err) { return String(value); }
  }

  function truncate(text, max = 28) {
    const raw = String(text || '').trim();
    if (raw.length <= max) return raw;
    return `${raw.slice(0, max - 1)}…`;
  }

  function stripLongIds(text) {
    return String(text || '')
      .replace(/\bin\s+commit\s+[0-9a-f]{7,40}\b/gi, '')
      .replace(/\bcommit\s+[0-9a-f]{7,40}\b/gi, '')
      .replace(/\b[0-9a-f]{40}\b/gi, '')
      .replace(/\b(?:mon-)?ing-[A-Za-z0-9-]{8,}\b/gi, '')
      .replace(/\bjob-[A-Za-z0-9-]{8,}\b/gi, '')
      .replace(/\binc-[A-Za-z0-9-]{8,}\b/gi, '')
      .replace(/\s+([.,;:])/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function firstSentence(text) {
    const clean = stripLongIds(text);
    if (!clean) return '';
    const match = clean.match(/^([\s\S]*?[.!?])(?:\s|$)/);
    return (match ? match[1] : clean).trim();
  }

  function cleanSentence(text) {
    const first = firstSentence(text);
    if (!first) return '';
    return /[.!?]$/.test(first) ? first : `${first}.`;
  }

  function shortSymptomHeadline(symptom) {
    const clean = stripLongIds(symptom);
    if (!clean) return '';
    const metric = clean.match(/^([A-Za-z0-9_.]+).*?\bwas\s+([^\s,;]+)/i);
    if (metric) return `${metric[1]} was ${metric[2]}`;
    return firstSentence(clean);
  }

  function shortHeadline(text, maxChars = 64) {
    const clean = firstSentence(text);
    if (!clean) return '';
    if (clean.length <= maxChars) return clean;
    const clause = clean.split(/[,;:]/)[0].trim();
    if (clause.length >= 12 && clause.length <= maxChars) return clause;
    const words = clean.split(/\s+/);
    let output = '';
    for (const word of words) {
      const next = output ? `${output} ${word}` : word;
      if (next.length > maxChars && output) break;
      output = next;
    }
    return output || clean.slice(0, maxChars);
  }

  function formatJobTime(job) {
    const raw = job && (job.updated_at || job.created_at);
    if (!raw) return 'Time not reported';
    const text = String(raw);
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) return text;
    return `${date.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
  }

  function plainJobTitle(job) {
    if (!job) return 'Untitled case';
    return shortSymptomHeadline(job.symptom) || textOr(job.incident_id || job.job_id, 'Untitled case');
  }

  function findCheckRecord(value, depth = 0) {
    if (depth > 6 || value === null || value === undefined) return null;
    if (Array.isArray(value)) {
      for (const item of value) {
        const found = findCheckRecord(item, depth + 1);
        if (found) return found;
      }
      return null;
    }
    if (typeof value !== 'object') return null;
    const name = value.metric_name ?? value.check_name ?? value.rule_name;
    const observed = value.metric_value ?? value.observed ?? value.observed_value ?? value.actual;
    const expected = value.threshold ?? value.expected ?? value.expected_value ?? value.limit;
    if (name !== undefined && observed !== undefined && expected !== undefined) {
      const details = value.details && typeof value.details === 'object' ? value.details : {};
      const comparison = details.comparison || details.operator || value.comparison || value.operator || '';
      return {
        name: String(name),
        observed: String(observed),
        expected: String(expected),
        comparison: String(comparison),
      };
    }
    for (const child of Object.values(value)) {
      const found = findCheckRecord(child, depth + 1);
      if (found) return found;
    }
    return null;
  }

  function extractCheckInfo(snapshot) {
    const diagnosis = (snapshot && snapshot.diagnosis) || {};
    const evidenceItems = asArray(diagnosis.evidence);
    for (const evidence of evidenceItems) {
      const found = findCheckRecord(evidence && evidence.masked_content);
      if (found) return found;
    }
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object' ? diagnosis.root_cause : {};
    const texts = [
      root.evidence_quote,
      root.summary,
      root.mechanism,
      ...asArray(diagnosis.causal_chain).map((step) => step && step.claim),
      ...asArray(diagnosis.timeline).map((item) => item && item.description),
    ].filter(Boolean).map(String);
    for (const text of texts) {
      const match = text.match(/([A-Za-z][A-Za-z0-9_.]*)\s*=\s*([^\s,;]+)[^.]*?threshold\s*=\s*([^\s,;]+)/i);
      if (match) {
        return { name: match[1], observed: match[2], expected: match[3], comparison: '' };
      }
    }
    return null;
  }

  function extractChangeInfo(snapshot) {
    const diagnosis = (snapshot && snapshot.diagnosis) || {};
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object' ? diagnosis.root_cause : {};
    const option = topRemediationOption();
    let setting = option && option.target_setting ? String(option.target_setting) : '';
    const texts = [
      root.summary,
      root.mechanism,
      ...asArray(diagnosis.causal_chain).map((step) => step && step.claim),
      ...asArray(diagnosis.timeline).map((item) => item && item.description),
      option && option.why,
    ].filter(Boolean).map(String);
    const combined = texts.join(' ');
    let oldValue = null;
    let newValue = null;
    const fromTo = combined.match(/\bfrom\s+([^\s,.;]+)\s+to\s+([^\s,.;]+)/i);
    if (fromTo) {
      oldValue = fromTo[1];
      newValue = fromTo[2];
    } else {
      const toOnly = combined.match(/\b(?:raised|lowered|increased|decreased|changed|set|updated)\b[^.]*?\bto\s+([^\s,.;]+)/i);
      if (toOnly) newValue = toOnly[1];
    }
    if (!setting) {
      const dottedMatches = [...combined.matchAll(/(?<![\/\w.])([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\b/g)]
        .map((match) => match[1])
        .filter((token) => !/\.(yaml|yml|json|py|sql|md|csv|txt)$/i.test(token));
      if (dottedMatches.length) {
        setting = dottedMatches.find((token) => /(threshold|limit|rows|setting|rate|min|max)/i.test(token)) || dottedMatches[0];
      }
    }
    if (!setting) {
      const thresholdName = combined.match(/\b([A-Za-z0-9_.]+)\s+(?:threshold|setting|limit|rule)\b/i);
      const candidate = thresholdName ? thresholdName[1] : '';
      if (candidate && !/^(quality|gate|check|rule|data|the|a|an)$/i.test(candidate)) setting = candidate;
    }
    if (!setting) {
      const dotted = combined.match(/\b([A-Za-z0-9_]+\.[A-Za-z0-9_.]+)\s+(?:was\s+)?(?:raised|lowered|increased|decreased|changed|set|updated)\b/i);
      if (dotted) setting = dotted[1];
    }
    if (setting && setting.includes('/')) {
      const last = setting.split('/').pop();
      if (last && last.includes('.')) setting = last;
    }
    return { setting: setting || '', oldValue, newValue };
  }

  function extractDiagnosisFacts(snapshot) {
    const diagnosis = (snapshot && snapshot.diagnosis) || {};
    const incident = (snapshot && snapshot.incident) || {};
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object' ? diagnosis.root_cause : {};
    const check = extractCheckInfo(snapshot);
    const change = extractChangeInfo(snapshot);
    const rootSummary = cleanSentence(root.summary || '');
    const mechanism = cleanSentence(root.mechanism || '');
    const symptomSentence = cleanSentence(incident.symptom || '');
    const symptomHeadline = shortSymptomHeadline(incident.symptom || '');
    const running = Boolean(snapshot && isRunning(snapshot.status));
    const runStep = currentRunStep(snapshot);
    const runningHeadline = `Investigating: ${runStep}`;
    const whatFailedHeadline = running
      ? (symptomHeadline || runningHeadline)
      : (symptomHeadline || (check ? `${check.name} failed.` : 'What failed is not recorded in this diagnosis.'));
    const comparison = check && check.comparison ? `${check.comparison} ` : '';
    const checkHeadline = running
      ? runningHeadline
      : (check
        ? `${check.name} observed ${check.observed}, expected ${comparison}${check.expected}`
        : 'Deciding check not recorded in this diagnosis.');
    let changeHeadline = running ? runningHeadline : 'Change values not recorded in this diagnosis.';
    if (!running) {
      if (change.setting && change.oldValue && change.newValue) {
        changeHeadline = `${change.setting} changed from ${change.oldValue} to ${change.newValue}`;
      } else if (change.setting && change.newValue) {
        changeHeadline = `${change.setting} changed to ${change.newValue}; old value not recorded in this diagnosis.`;
      } else if (change.oldValue && change.newValue) {
        changeHeadline = `Value changed from ${change.oldValue} to ${change.newValue}`;
      }
    }
    let whatBroke = running
      ? (symptomSentence || runningHeadline)
      : 'What broke is not recorded in this diagnosis.';
    if (!running) {
      if (check && change.setting && change.oldValue && change.newValue) {
        whatBroke = `${check.name} failed after ${change.setting} changed from ${change.oldValue} to ${change.newValue}.`;
      } else if (check && change.setting) {
        whatBroke = `${check.name} failed after ${change.setting} changed; old and new values not recorded in this diagnosis.`;
      } else if (rootSummary) {
        whatBroke = rootSummary;
      } else if (symptomSentence) {
        whatBroke = symptomSentence;
      }
    }
    let why = running ? runningHeadline : 'Why is not recorded in this diagnosis.';
    if (!running) {
      if (check && change.oldValue && change.newValue) {
        why = `${check.name} observed ${check.observed} against expected ${comparison}${check.expected} after the change from ${change.oldValue} to ${change.newValue}.`;
      } else if (check) {
        why = `${check.name} observed ${check.observed} against expected ${comparison}${check.expected}.`;
      } else if (mechanism) {
        why = mechanism;
      } else if (rootSummary) {
        why = rootSummary;
      }
    }
    return { check, change, running, runStep, whatFailedHeadline, checkHeadline, changeHeadline, whatBroke, why, rootSummary, mechanism };
  }

  function isRunning(status) {
    return ['queued', 'running', 'pending', 'started', 'in_progress'].includes(String(status || '').toLowerCase());
  }

  function prefersReduced() {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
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

  function confidenceScoreValue(confidence) {
    if (!confidence) return null;
    const raw = confidence.score;
    if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
    if (typeof raw === 'string' && raw.trim() !== '' && Number.isFinite(Number(raw))) return Number(raw);
    return null;
  }

  function currentRunStep(snapshot) {
    const events = state.liveEvents && state.liveEvents.length
      ? state.liveEvents
      : asArray(snapshot && snapshot.trace_events);
    const last = events.length ? events[events.length - 1] : null;
    const raw = (snapshot && snapshot.state) || (last && (last.state || last.step)) || '';
    return humanize(raw, 'starting');
  }

  function setUrlState(params) {
    const url = new URL(window.location.href);
    for (const [key, value] of Object.entries(params)) {
      if (value === null || value === undefined || value === '') url.searchParams.delete(key);
      else url.searchParams.set(key, String(value));
    }
    window.history.replaceState({}, '', url.toString());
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
    if (contentType.includes('application/json')) data = await response.json().catch(() => null);
    else {
      const raw = await response.text().catch(() => '');
      data = raw ? { raw } : null;
    }
    if (!response.ok) {
      const detail = data && (data.detail || data.error || data.message)
        ? String(data.detail || data.error || data.message)
        : `Request failed with ${response.status}`;
      const error = new Error(detail);
      error.status = response.status;
      error.payload = data;
      throw error;
    }
    return data;
  }

  function rebuildExhibits() {
    const snapshot = state.snapshot || {};
    const pkg = state.package || {};
    const diagnosis = snapshot.diagnosis || {};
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
    for (const item of asArray(diagnosis.rejected_hypotheses)) addId(item && item.contradicting_evidence_ids);
    for (const item of asArray(snapshot.hypotheses)) {
      addId(item && item.supporting_evidence_ids);
      addId(item && item.contradicting_evidence_ids);
      addId(item && item.evidence_ids);
    }
    const options = asArray(pkg.options).length ? pkg.options : asArray(diagnosis.recommendations);
    for (const option of options) {
      addId(option && option.evidence_ids);
      for (const citation of asArray(option && option.citations)) addId(citation && citation.evidence_ids);
    }
    for (const reason of asArray(diagnosis.confidence && diagnosis.confidence.reasons)) {
      for (const id of extractEvidenceIds(reason)) addId(id);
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
      asArray(snapshot.evidence).filter((item) => item && item.id).map((item) => [item.id, item])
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
      const statement = String(item.statement || item.claim || '').replace(/\s+/g, ' ').trim();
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
        supporting_evidence_ids: [...idList(item.supporting_evidence_ids), ...idList(item.evidence_ids)],
        contradicting_evidence_ids: idList(item.contradicting_evidence_ids),
        reason_rejected: item.reason_rejected || item.rejection_reason || '',
        evidence_quote: item.evidence_quote || '',
        score: item.score_at_rejection !== undefined ? item.score_at_rejection : item.score,
      });
    }
    for (const item of asArray(snapshot.hypotheses)) add(item, 'active');
    for (const item of asArray(diagnosis.rejected_hypotheses)) add(Object.assign({}, item, { status: 'rejected' }), 'rejected');
    for (const item of asArray(pkg.rejected_causes)) add(Object.assign({}, item, { status: 'rejected' }), 'rejected');
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object' ? diagnosis.root_cause : null;
    if (root && !items.some((item) => item.kind === 'supported') && (root.summary || root.component || root.mechanism)) {
      add({
        id: 'hyp-selected-cause',
        statement: root.summary || root.mechanism || 'Selected root cause',
        component: root.component,
        failure_domain: diagnosis.failure_domain,
        mechanism: root.mechanism,
        trigger: root.trigger,
        supporting_evidence_ids: idList(root.evidence_ids),
        status: 'selected',
      }, 'selected');
    }
    return items;
  }

  function topRemediationOption() {
    const pkg = state.package || {};
    const diagnosis = currentDiagnosis() || {};
    const options = asArray(pkg.options).length ? asArray(pkg.options) : asArray(diagnosis.recommendations);
    return options[0] || null;
  }

  async function loadHealth() {
    try {
      state.health = await apiFetch('/api/health');
    } catch (err) {
      state.health = { api_reachable: false, api_error: errorMessage(err) };
    }
    renderTopbar();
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

  async function loadSignals() {
    state.signalsLoading = true;
    state.signalsError = null;
    if (!state.signalsLoaded) renderSignals();
    try {
      const data = await apiFetch('/api/signals');
      state.signals = asArray(data && data.signals).slice().sort((a, b) => signalSortValue(b) - signalSortValue(a));
      state.samples = asArray(data && data.samples).slice().sort((a, b) => signalSortValue(b) - signalSortValue(a));
      state.signalsLoaded = true;
      state.signalsError = null;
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
      renderJobs();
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

  async function startFromSignal(signal, signalId) {
    if (state.signalStartBusy) return;
    state.signalStartBusy = true;
    state.investigatingId = signalId || signal.name || 'signal';
    state.startError = null;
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
      state.investigatingId = null;
      renderSignals();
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
    if (button) { button.disabled = true; button.textContent = 'Starting'; }
    try {
      let result;
      try {
        const parsed = JSON.parse(raw);
        result = await apiFetch('/api/signals', { method: 'POST', body: parsed });
      } catch (parseErr) {
        if (parseErr instanceof SyntaxError) {
          result = await apiFetch('/api/signals', { method: 'POST', body: raw, headers: { 'Content-Type': 'text/plain' } });
        } else throw parseErr;
      }
      if (!result || !result.job_id) throw new Error('The API did not return a job id.');
      await loadJobs({ skipAutoSelect: true });
      await selectJob(result.job_id, { updateUrl: true });
      textarea.value = '';
    } catch (err) {
      state.startError = errorMessage(err);
    } finally {
      state.pasteBusy = false;
      if (button) { button.disabled = false; button.textContent = 'Start from JSON'; }
      renderPasteError();
      renderSignalPreview();
    }
  }

  function renderPasteError() {
    const node = dom.pasteError;
    if (!node) return;
    node.replaceChildren();
    if (state.startError) { node.hidden = false; node.textContent = state.startError; }
    else node.hidden = true;
  }

  function mergeTraceEvents(events) {
    const map = new Map();
    for (const event of [...state.liveEvents, ...asArray(events)]) {
      if (!event || typeof event !== 'object') continue;
      const key = event.seq !== undefined && event.seq !== null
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
    if (state.eventSource) { state.eventSource.close(); state.eventSource = null; }
    if (state.pollTimer) { window.clearInterval(state.pollTimer); state.pollTimer = null; }
    if (state.refreshTimer) { window.clearTimeout(state.refreshTimer); state.refreshTimer = null; }
  }

  function scheduleSnapshotRefresh(jobId, token) {
    if (state.refreshTimer) window.clearTimeout(state.refreshTimer);
    state.refreshTimer = window.setTimeout(() => {
      state.refreshTimer = null;
      refreshSelectedJob(jobId, token, false);
    }, 900);
  }

  function attachEventSource(jobId, token) {
    if (typeof EventSource === 'undefined') { startPolling(jobId, token); return; }
    const source = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
    state.eventSource = source;
    source.addEventListener('trace', (event) => {
      if (token !== state.loadToken) return;
      try {
        const parsed = JSON.parse(event.data);
        mergeTraceEvents([parsed]);
        if (state.snapshot && parsed && (parsed.state || parsed.step)) {
          state.snapshot.state = parsed.state || parsed.step;
        }
        state.traceEvents = state.liveEvents.slice();
        state.currentTraceIndex = state.traceEvents.length ? state.traceEvents.length - 1 : 0;
        setupTimeline();
        if (state.map) {
          state.map.setTraceIndex(state.currentTraceIndex, { animate: true });
          if (state.snapshot && isRunning(state.snapshot.status)) {
            const step = currentRunStep(state.snapshot);
            state.map.updateHeadline('root', `Investigating: ${step}`);
            const supported = state.mapModel && state.mapModel.nodes.find((node) => node.type === 'cause' && node.kind === 'supported');
            if (supported) state.map.updateHeadline(supported.id, `Investigating: ${step}`);
            state.map.thinkingWave();
          }
        }
        renderVerdictCard();
        renderJobs();
        scheduleSnapshotRefresh(jobId, token);
      } catch (_err) { /* ignore malformed frame */ }
    });
    source.addEventListener('status', (event) => {
      if (token !== state.loadToken) return;
      try {
        const parsed = JSON.parse(event.data);
        if (state.snapshot && parsed) {
          if (parsed.status) state.snapshot.status = parsed.status;
          if (parsed.state) state.snapshot.state = parsed.state;
        }
        renderTopbar();
        renderStageState();
        if (!isRunning(parsed && parsed.status)) {
          closeEvents();
          refreshSelectedJob(jobId, token, true);
        }
      } catch (_err) { /* ignore */ }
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
      if (token !== state.loadToken) { closeEvents(); return; }
      await refreshSelectedJob(jobId, token, false);
      const status = state.snapshot && state.snapshot.status;
      if (!isRunning(status)) { closeEvents(); await refreshSelectedJob(jobId, token, true); }
    }, 1500);
  }

  function buildMapModel(snapshot) {
    const diagnosis = snapshot.diagnosis || {};
    const incident = snapshot.incident || {};
    const traceEvents = asArray(snapshot.trace_events);
    const hypotheses = normalizedHypotheses();
    const root = diagnosis.root_cause && typeof diagnosis.root_cause === 'object' ? diagnosis.root_cause : {};
    const timeline = asArray(diagnosis.timeline);
    const chain = asArray(diagnosis.causal_chain);
    const facts = extractDiagnosisFacts(snapshot);
    state.diagnosisFacts = facts;
    const symptomIds = uniqueList(
      timeline
        .filter((item) => ['detection', 'failure'].includes(String(item && item.phase)))
        .flatMap((item) => idList(item && item.evidence_ids))
        .concat(
          chain.length ? idList(chain[chain.length - 1] && chain[chain.length - 1].evidence_ids) : []
        )
    );
    const rootIds = uniqueList(idList(root.evidence_ids));
    const symptomNode = {
      id: 'symptom',
      type: 'symptom',
      kind: 'symptom',
      label: 'Symptom',
      caption: 'Symptom',
      headline: facts.whatFailedHeadline,
      summary: textOr(incident.symptom, 'No symptom text recorded.'),
      evidenceIds: symptomIds,
      evidenceCount: symptomIds.length,
      ariaLabel: `Symptom: ${facts.whatFailedHeadline}. ${symptomIds.length} evidence items. Press Enter to open.`,
    };
    const causeNodes = hypotheses.map((item, index) => {
      const ids = uniqueList([...item.supporting_evidence_ids, ...item.contradicting_evidence_ids]);
      const kindLabel = { supported: 'Supported cause', refuted: 'Ruled out cause', unknown: 'Still open cause' }[item.kind];
      const headline = item.kind === 'supported'
        ? facts.checkHeadline
        : shortHeadline(item.component || item.statement || 'Cause detail not recorded in this diagnosis.');
      return {
        id: `cause:${item.id || index}`,
        type: 'cause',
        kind: item.kind,
        order: index,
        hypothesisId: item.id,
        label: kindLabel,
        caption: kindLabel,
        headline,
        statement: item.statement,
        component: item.component,
        failureDomain: item.failure_domain,
        mechanism: item.mechanism,
        trigger: item.trigger,
        reasonRejected: item.reason_rejected,
        evidenceQuote: item.evidence_quote,
        score: item.score,
        supporting: item.supporting_evidence_ids,
        contradicting: item.contradicting_evidence_ids,
        evidenceIds: ids,
        evidenceCount: ids.length,
        ariaLabel: `${kindLabel}: ${headline}. ${ids.length} evidence items. Press Enter to open.`,
      };
    });
    const rootNode = {
      id: 'root',
      type: 'root',
      kind: 'root',
      label: 'Root cause',
      caption: 'Root cause',
      headline: facts.changeHeadline,
      summary: textOr(root.summary || root.mechanism, 'Root cause not reported.'),
      component: root.component,
      mechanism: root.mechanism,
      trigger: root.trigger,
      onsetAt: root.onset_at,
      evidenceIds: rootIds,
      evidenceCount: rootIds.length,
      ariaLabel: `Root cause: ${facts.changeHeadline}. ${rootIds.length} evidence items. Press Enter to open.`,
    };
    const evidenceIdsOrdered = state.exhibitOrder.filter((id) => state.evidenceMap.has(id));
    const evidenceNodes = evidenceIdsOrdered.map((evidenceId) => {
      const evidence = state.evidenceMap.get(evidenceId);
      const owner =
        causeNodes.find((node) => node.evidenceIds.includes(evidenceId)) ||
        (rootIds.includes(evidenceId) ? rootNode : null) ||
        (symptomIds.includes(evidenceId) ? symptomNode : null) ||
        rootNode;
      const label = exhibitLabel(evidenceId);
      const source = humanize(evidence && evidence.source, 'Evidence');
      return {
        id: `evidence:${evidenceId}`,
        type: 'evidence',
        kind: 'evidence',
        evidenceId,
        ownerId: owner.id,
        label,
        caption: 'Exhibit',
        headline: `${label} ${source}`,
        summary: `${source} for ${label}`,
        evidenceIds: [evidenceId],
        evidenceCount: 1,
        ariaLabel: `Exhibit ${label} from ${source}. Press Enter to open.`,
      };
    });
    const nodes = [symptomNode, ...causeNodes, ...evidenceNodes, rootNode];
    const edges = [];
    const supportedCauses = causeNodes.filter((node) => node.kind === 'supported');
    for (const cause of causeNodes) {
      edges.push({ id: `edge:symptom:${cause.id}`, from: 'symptom', to: cause.id, kind: 'trail', status: cause.kind });
    }
    for (const cause of supportedCauses) {
      edges.push({ id: `edge:${cause.id}:root`, from: cause.id, to: 'root', kind: 'trail', status: 'supported' });
    }
    if (!supportedCauses.length) {
      edges.push({ id: 'edge:symptom:root', from: 'symptom', to: 'root', kind: 'trail', status: 'neutral' });
    }
    for (const evidenceNode of evidenceNodes) {
      edges.push({
        id: `edge:${evidenceNode.ownerId}:${evidenceNode.id}`,
        from: evidenceNode.ownerId,
        to: evidenceNode.id,
        kind: 'evidence',
        status: 'evidence',
      });
    }

    const evidenceArrival = new Map();
    traceEvents.forEach((event, index) => {
      const ids = uniqueList([...idList(event && event.evidence_id), ...idList(event && event.evidence_ids)]);
      for (const id of ids) {
        if (!evidenceArrival.has(id)) evidenceArrival.set(id, index);
      }
    });
    let evalIndex = -1;
    let verdictIndex = -1;
    traceEvents.forEach((event, index) => {
      const step = String((event && (event.step || event.state)) || '').toUpperCase();
      const attrs = event && event.attributes && typeof event.attributes === 'object' ? event.attributes : {};
      const attrsText = JSON.stringify(attrs);
      if (
        evalIndex < 0 &&
        (/EVALUATE|VERIFY|SKEPTIC|CONFIDENCE|DIAGNOSE/.test(step) ||
          attrs.statuses ||
          attrs.selected_hypothesis_id)
      ) {
        evalIndex = index;
      }
      if (
        verdictIndex < 0 &&
        (step === 'DIAGNOSE' || step === 'CONFIDENCE' || attrs.confidence_level)
      ) {
        verdictIndex = index;
      }
    });
    if (evalIndex < 0) evalIndex = traceEvents.length ? traceEvents.length - 1 : 0;
    if (verdictIndex < 0) verdictIndex = traceEvents.length ? traceEvents.length - 1 : 0;

    for (const node of nodes) {
      if (node.type === 'symptom') node.arrivalIndex = 0;
      else if (node.type === 'evidence') {
        const arrivals = node.evidenceIds
          .map((id) => evidenceArrival.get(id))
          .filter((value) => value !== undefined);
        node.arrivalIndex = arrivals.length ? Math.min(...arrivals) : 0;
      }
      else if (node.type === 'root') node.arrivalIndex = verdictIndex;
      else {
        let arrival = -1;
        if (node.hypothesisId) {
          for (let index = 0; index < traceEvents.length; index += 1) {
            const event = traceEvents[index];
            const attrs = event && event.attributes && typeof event.attributes === 'object' ? event.attributes : {};
            const text = JSON.stringify(attrs) + ' ' + String((event && event.decision_summary) || '');
            if (text.includes(node.hypothesisId)) { arrival = index; break; }
          }
        }
        if (arrival < 0) {
          const arrivals = node.evidenceIds
            .map((id) => evidenceArrival.get(id))
            .filter((value) => value !== undefined);
          arrival = arrivals.length ? Math.min(...arrivals) : 0;
        }
        node.arrivalIndex = arrival;
      }
    }
    return { nodes, edges, evalIndex, verdictIndex };
  }

  function applyMapData() {
    if (!state.map || !state.mapModel) return;
    state.map.setData(state.mapModel, {
      traceIndex: state.traceEvents.length ? state.currentTraceIndex : Infinity,
      explore: state.explore,
    });
  }

  function mapModelSignature(model) {
    if (!model) return '';
    return JSON.stringify(
      (model.nodes || []).map((node) => [node.id, node.arrivalIndex, node.evidenceCount, node.kind])
    );
  }

  async function selectJob(jobId, options = {}) {
    const token = ++state.loadToken;
    closeEvents();
    stopPlayback();
    closeSheet({ restoreFocus: false, silent: true });
    state.selectedJobId = jobId;
    state.snapshot = null;
    state.package = null;
    state.packageError = null;
    state.jobLoading = true;
    state.jobError = null;
    state.liveEvents = [];
    state.traceEvents = [];
    state.currentTraceIndex = 0;
    state.verdictIndex = 0;
    state.evalIndex = 0;
    state.verdictLanded = true;
    state.explore = false;
    state.currentStep = 0;
    state.sheetMode = null;
    state.sheetNodeId = null;
    state.decisionMessage = null;
    state.decisionError = null;
    state.decisionBusy = false;
    state.lastDecisionKind = null;
    state.approvalDraft = { reviewer: '', comment: '', packageKey: '' };
    state.lineageFallback = null;
    state.lineageFallbackError = null;
    state.mapModel = null;
    state.mapSignature = '';
    if (state.map) {
      state.map.setData({ nodes: [], edges: [], evalIndex: 0, verdictIndex: 0 }, { traceIndex: Infinity });
    }
    state.ringProgressEl = null;
    state.ringActual = 0;
    updateExploreToggle();
    updateStepBar();
    if (options.updateUrl !== false) setUrlState({ job: jobId, node: null });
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
      state.mapModel = buildMapModel(snapshot);
      state.mapSignature = mapModelSignature(state.mapModel);
      state.traceEvents = asArray(snapshot.trace_events);
      state.currentTraceIndex = state.traceEvents.length ? state.traceEvents.length - 1 : 0;
      state.verdictIndex = state.mapModel.verdictIndex;
      state.evalIndex = state.mapModel.evalIndex;
      state.verdictLanded = true;
      applyMapData();
      setupTimeline();
      renderAll();
      if (state.map) {
        state.map.resizeCanvas();
        state.map.fitVisible({ animate: false });
        state.map.playOpening();
      }
      const urlNode = new URL(window.location.href).searchParams.get('node');
      if (urlNode && state.mapModel.nodes.some((node) => node.id === urlNode)) {
        handleNodeSelectById(urlNode);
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
      const wasRunning = state.snapshot ? isRunning(state.snapshot.status) : false;
      state.snapshot = snapshot;
      mergeTraceEvents(snapshot.trace_events || []);
      if (fetchPackage) {
        const hasPackageVersion =
          snapshot.approval_package_version !== null &&
          snapshot.approval_package_version !== undefined;
        if (hasPackageVersion && !isRunning(snapshot.status) && snapshot.status !== 'failed') {
          try {
            state.package = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/approval-package`);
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
      const nextModel = buildMapModel(snapshot);
      const nextSignature = mapModelSignature(nextModel);
      if (nextSignature !== state.mapSignature) {
        state.mapModel = nextModel;
        state.mapSignature = nextSignature;
        state.traceEvents = asArray(snapshot.trace_events);
        state.currentTraceIndex = state.traceEvents.length ? state.traceEvents.length - 1 : 0;
        state.verdictIndex = state.mapModel.verdictIndex;
        state.evalIndex = state.mapModel.evalIndex;
        state.verdictLanded = true;
        applyMapData();
        setupTimeline();
      } else if (isRunning(snapshot.status)) {
        state.traceEvents = asArray(snapshot.trace_events);
        state.currentTraceIndex = state.traceEvents.length ? state.traceEvents.length - 1 : 0;
        setupTimeline();
        if (state.map) state.map.setTraceIndex(Infinity, { animate: true });
      }
      if (wasRunning && !isRunning(snapshot.status)) {
        state.verdictLanded = false;
        if (state.map) state.map.setTraceIndex(Infinity, { animate: false });
        triggerVerdictLanding();
      }
      renderAll();
      if (state.sheetMode === 'fix') renderFixSheetContent();
    } catch (err) {
      if (token !== state.loadToken) return;
      if (fetchPackage) {
        state.jobError = err;
        renderAll();
      }
    }
  }

  function tickKind(status) {
    const value = String(status || '').toLowerCase();
    if (['ok', 'completed', 'success', 'succeeded'].includes(value)) return 'ok';
    if (['error', 'failed', 'failure'].includes(value)) return 'error';
    if (['fallback', 'warning', 'skipped', 'partial'].includes(value)) return 'fallback';
    return 'neutral';
  }

  function setupTimeline() {
    const events = state.traceEvents;
    const range = dom.timelineRange;
    if (!range) return;
    const max = Math.max(0, events.length - 1);
    range.min = '0';
    range.max = String(max);
    range.value = String(state.currentTraceIndex);
    range.disabled = events.length === 0;
    if (dom.replayBtn) dom.replayBtn.disabled = events.length === 0;
    renderTimelineTicks();
    updateTimelineLabel();
    updateReplayButton();
  }

  function renderTimelineTicks() {
    if (!dom.timelineTicks) return;
    dom.timelineTicks.replaceChildren();
    const events = state.traceEvents;
    if (!events.length) return;
    events.forEach((event, index) => {
      const pct = events.length <= 1 ? 0 : (index / (events.length - 1)) * 100;
      const tick = h('span', {
        class: `timeline-tick timeline-tick--${tickKind(event.status)}${index === state.currentTraceIndex ? ' timeline-tick--active' : ''}`,
      });
      tick.style.left = `${pct}%`;
      dom.timelineTicks.appendChild(tick);
    });
  }

  function updateTimelineLabel() {
    if (!dom.timelineLabel) return;
    const events = state.traceEvents;
    if (!events.length) {
      dom.timelineLabel.textContent = 'No trace steps';
      return;
    }
    const event = events[Math.max(0, Math.min(events.length - 1, state.currentTraceIndex))] || {};
    const seq = event.seq !== undefined && event.seq !== null ? `#${event.seq} ` : '';
    const step = event.step || event.state || 'Step';
    const summary = event.decision_summary || (event.error && (event.error.message || event.error.type)) || '';
    dom.timelineLabel.textContent = `${seq}${step}${summary ? `: ${truncate(summary, 80)}` : ''}`;
  }

  function updateReplayButton() {
    if (!dom.replayBtn) return;
    const label = dom.replayBtn.querySelector('span') || dom.replayBtn;
    label.textContent = state.playback.playing ? 'Pause replay' : 'Replay investigation';
    dom.replayBtn.setAttribute('aria-pressed', state.playback.playing ? 'true' : 'false');
    dom.replayBtn.disabled = state.traceEvents.length === 0;
  }

  function updateTicksActive() {
    if (!dom.timelineTicks) return;
    const ticks = dom.timelineTicks.querySelectorAll('.timeline-tick');
    ticks.forEach((tick, index) => {
      tick.classList.toggle('timeline-tick--active', index === state.currentTraceIndex);
    });
  }

  function triggerVerdictLanding() {
    state.verdictLanded = true;
    if (state.map) state.map.pulseVerdict();
    setRingProgress(state.ringActual, { animate: true });
  }

  function setTraceIndex(index, { animate = true } = {}) {
    const events = state.traceEvents;
    const max = Math.max(0, events.length - 1);
    const next = Math.max(0, Math.min(max, Number(index) || 0));
    const previous = state.currentTraceIndex;
    state.currentTraceIndex = next;
    if (state.map) state.map.setTraceIndex(next, { animate });
    if (dom.timelineRange) dom.timelineRange.value = String(next);
    updateTicksActive();
    updateTimelineLabel();
    if (next < state.verdictIndex) {
      state.verdictLanded = false;
      setRingProgress(0, { animate: false });
    } else if (previous < state.verdictIndex && next >= state.verdictIndex && animate) {
      triggerVerdictLanding();
    } else if (next >= state.verdictIndex && !state.verdictLanded) {
      triggerVerdictLanding();
    }
  }

  function stopPlayback() {
    if (state.playback.timer) window.clearInterval(state.playback.timer);
    state.playback.timer = null;
    state.playback.playing = false;
    updateReplayButton();
  }

  function startPlayback() {
    if (!state.traceEvents.length) return;
    stopPlayback();
    if (prefersReduced()) {
      setTraceIndex(state.traceEvents.length - 1, { animate: false });
      setRingProgress(state.ringActual, { animate: false });
      state.verdictLanded = true;
      updateReplayButton();
      return;
    }
    if (state.currentTraceIndex >= state.traceEvents.length - 1) {
      state.verdictLanded = false;
      setTraceIndex(0, { animate: false });
      setRingProgress(0, { animate: false });
    }
    state.playback.playing = true;
    updateReplayButton();
    const duration = Math.max(180, Math.min(650, Math.round(7000 / Math.max(1, state.traceEvents.length))));
    state.playback.timer = window.setInterval(() => {
      if (state.currentTraceIndex >= state.traceEvents.length - 1) {
        stopPlayback();
        return;
      }
      setTraceIndex(state.currentTraceIndex + 1, { animate: true });
      if (state.currentTraceIndex >= state.traceEvents.length - 1) stopPlayback();
    }, duration);
  }

  function togglePlayback() {
    if (state.playback.playing) stopPlayback();
    else startPlayback();
  }

  function setRingProgress(progress, { animate = false } = {}) {
    if (!state.ringProgressEl) return;
    const clamped = Math.max(0, Math.min(1, Number(progress) || 0));
    const target = state.ringCircumference * (1 - clamped);
    const current = Number.parseFloat(state.ringProgressEl.style.strokeDashoffset || String(state.ringCircumference));
    if (state.ringProgressEl._anim) {
      try { state.ringProgressEl._anim.cancel(); } catch (_err) { /* ignore */ }
      state.ringProgressEl._anim = null;
    }
    if (!animate || prefersReduced()) {
      state.ringProgressEl.style.strokeDashoffset = String(target);
      return;
    }
    state.ringProgressEl.style.strokeDashoffset = String(target);
    state.ringProgressEl._anim = state.ringProgressEl.animate(
      [{ strokeDashoffset: String(current) }, { strokeDashoffset: String(target) }],
      { duration: 700, easing: 'cubic-bezier(0.16, 1, 0.3, 1)', fill: 'both' }
    );
  }

  function updateExploreToggle() {
    if (!dom.exploreToggle) return;
    dom.exploreToggle.setAttribute('aria-pressed', state.explore ? 'true' : 'false');
  }

  function handleExploreToggle() {
    state.explore = !state.explore;
    updateExploreToggle();
    if (state.map) state.map.setExplore(state.explore, { animate: true });
    if (!state.explore && state.sheetMode === 'node' && state.map) {
      const node = state.mapModel && state.mapModel.nodes.find((item) => item.id === state.sheetNodeId);
      if (node && !state.map.isNodeVisible(state.map.getLayout().byId.get(node.id))) {
        closeSheet({ restoreFocus: true });
      }
    }
  }

  function updateStepBar() {
    if (dom.stepButtons) {
      dom.stepButtons.forEach((button) => {
        const step = Number(button.dataset.step);
        button.setAttribute('aria-current', step === state.currentStep ? 'step' : 'false');
      });
    }
    if (dom.stepBack) dom.stepBack.disabled = state.currentStep <= 0;
    if (dom.stepNext) dom.stepNext.disabled = state.currentStep >= 3;
  }

  function goToStep(step) {
    if (!state.snapshot || !state.mapModel) return;
    const next = Math.max(0, Math.min(3, Number(step) || 0));
    state.currentStep = next;
    updateStepBar();
    if (next === 0) {
      closeSheet({ restoreFocus: false });
      if (state.map) state.map.fitVisible({ animate: true });
      return;
    }
    if (next === 1) {
      const symptom = state.mapModel.nodes.find((node) => node.type === 'symptom');
      if (symptom) openNodeSheet(symptom.id, { kicker: 'What happened' });
      return;
    }
    if (next === 2) {
      const supported =
        state.mapModel.nodes.find((node) => node.type === 'cause' && node.kind === 'supported') ||
        state.mapModel.nodes.find((node) => node.type === 'root');
      if (supported) openNodeSheet(supported.id, { kicker: 'Why we think so' });
      return;
    }
    openFixSheet(null, { kicker: 'What to do' });
    const root = state.mapModel.nodes.find((node) => node.type === 'root');
    if (root && state.map) state.map.focusNode(root.id, { animate: true });
  }

  function stateBlock(kind, title, text, actionLabel, actionFn) {
    const block = h('div', { class: `state-block${kind ? ` state-block--${kind}` : ''}` }, [
      h('div', { class: 'state-title' }, title),
      text ? h('div', { class: 'state-text' }, text) : null,
    ]);
    if (actionLabel && actionFn) {
      block.appendChild(h('div', { class: 'state-actions' }, [
        h('button', { type: 'button', class: 'key key--small', onclick: actionFn }, actionLabel),
      ]));
    }
    return block;
  }

  function skeletonBlock(lines = 3) {
    const stack = h('div', { class: 'skeleton-stack', 'aria-hidden': 'true' });
    for (let index = 0; index < lines; index += 1) {
      const cls = index === 0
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

  function signalTimestamp(item) {
    const signal = (item && item.signal) || {};
    return signal.timestamp || item.timestamp || '';
  }

  function signalSortValue(item) {
    const raw = signalTimestamp(item);
    const time = raw ? new Date(raw).getTime() : NaN;
    return Number.isNaN(time) ? -Infinity : time;
  }

  function signalCard(item) {
    const signal = (item && item.signal) || item;
    const id = item.id || signal.id || signal.name || signalDisplayName(item);
    const busy = state.investigatingId === id;
    const metaParts = [textOr(signalTimestamp(item), 'Time not reported')];
    if (item.source === 'sample') metaParts.push('Sample');
    const button = h('button', {
      type: 'button',
      class: 'key key--small key--primary investigate-btn',
      disabled: busy || state.signalStartBusy,
    }, busy ? 'Starting' : 'Investigate');
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      startFromSignal({ ...signal }, id);
    });
    return h('li', { class: 'signal-card' }, [
      h('div', { class: 'signal-card-copy' }, [
        h('div', { class: 'signal-card-title' }, signalDisplayName(item)),
        h('div', { class: 'signal-card-meta' }, metaParts.join(' | ')),
      ]),
      button,
    ]);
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
      dom.signalsState.appendChild(stateBlock('error', 'New signals unavailable', errorMessage(state.signalsError), 'Refresh', loadSignals));
      dom.signalsList.replaceChildren();
      if (dom.samplesDetails) dom.samplesDetails.hidden = true;
      return;
    }
    if (!state.signals.length) {
      dom.signalsState.appendChild(
        stateBlock(
          'empty',
          'No live signals',
          'Auto-refreshes every 10 seconds, or use Refresh.'
        )
      );
      dom.signalsList.replaceChildren();
    } else {
      dom.signalsList.replaceChildren(...state.signals.map(signalCard));
    }
    if (state.startError) {
      dom.signalsState.appendChild(h('div', { class: 'inline-error', role: 'alert' }, state.startError));
    }
    if (dom.samplesDetails) {
      dom.samplesDetails.hidden = !state.samples.length;
      if (dom.samplesSummary) dom.samplesSummary.textContent = `Samples (${state.samples.length})`;
      if (dom.samplesList) dom.samplesList.replaceChildren(...state.samples.map(signalCard));
    }
    if (state.signalsError) {
      dom.signalsState.appendChild(stateBlock('error', 'Refresh failed', errorMessage(state.signalsError), 'Refresh', loadSignals));
    }
  }

  function renderSignalPreview() {
    if (!dom.signalPreview) return;
    dom.signalPreview.replaceChildren();
    dom.signalPreview.hidden = true;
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
      dom.jobsState.appendChild(stateBlock('error', 'Cases unavailable', errorMessage(state.jobsError), 'Retry', loadJobs));
      dom.jobsList.replaceChildren();
      return;
    }
    if (!state.jobs.length) {
      dom.jobsState.appendChild(
        stateBlock('empty', 'No cases yet', 'Select a signal or paste signal JSON to start the first investigation.')
      );
      dom.jobsList.replaceChildren();
      return;
    }
    dom.jobsState.replaceChildren();
    dom.jobsList.replaceChildren(
      ...state.jobs.map((job) => {
        const selected = job.job_id === state.selectedJobId;
        const jobRunning = isRunning(job.status);
        const selectedSnapshot = job.job_id === state.selectedJobId ? state.snapshot : null;
        const cardVerdict = jobRunning
          ? (selectedSnapshot ? `Investigating: ${currentRunStep(selectedSnapshot)}` : 'Investigating')
          : verdictLabel(job.verdict);
        const button = h('button', {
          type: 'button',
          class: 'list-button',
          'aria-current': selected ? 'true' : 'false',
        }, [
          h('span', { class: 'list-title' }, plainJobTitle(job)),
          h('span', { class: 'list-meta' }, [
            cardVerdict,
            job.replay ? 'Replay' : null,
            formatJobTime(job),
          ].filter(Boolean).join(' | ')),
        ]);
        button.addEventListener('click', () => selectJob(job.job_id, { updateUrl: true }));
        return h('li', {}, button);
      })
    );
  }

  function renderTopbar() {
    if (!dom.topCaseNumber) return;
    dom.topCaseNumber.textContent = jobCaseNumber();
    const replay = state.snapshot ? Boolean(state.snapshot.replay) : Boolean(currentJobSummary() && currentJobSummary().replay);
    if (dom.topReplay) dom.topReplay.hidden = !replay;
    if (state.health) {
      if (state.health.api_reachable) {
        dom.apiStatus.textContent = 'API online';
        dom.apiStatus.title = '';
      } else {
        dom.apiStatus.textContent = 'Replay only';
        dom.apiStatus.title = state.health.api_error || (state.health.api_response ? JSON.stringify(state.health.api_response) : 'Existing API is unavailable');
      }
    } else {
      dom.apiStatus.textContent = 'Checking API';
    }
    updateStepBar();
    updateExploreToggle();
    updateReplayButton();
  }

  function renderStageState() {
    if (!dom.stageState) return;
    dom.stageState.replaceChildren();
    if (state.jobLoading) {
      dom.stageState.appendChild(skeletonBlock(4));
      if (dom.verdictCard) dom.verdictCard.hidden = true;
      return;
    }
    if (state.jobError) {
      dom.stageState.appendChild(
        stateBlock('error', 'Case could not be loaded', errorMessage(state.jobError), 'Retry', () => selectJob(state.selectedJobId, { updateUrl: false }))
      );
      if (dom.verdictCard) dom.verdictCard.hidden = true;
      return;
    }
    if (!state.snapshot) {
      dom.stageState.appendChild(
        stateBlock('empty', 'No case open', 'Select a case from the incident rail to open the map.', 'Refresh inbox', refreshInbox)
      );
      if (dom.verdictCard) dom.verdictCard.hidden = true;
      return;
    }
    const failed = String(state.snapshot.status || '').toLowerCase() === 'failed';
    if (failed && !state.snapshot.diagnosis) {
      const err = state.snapshot.error || {};
      const detail = [err.type, err.message].filter(Boolean).join(': ') || 'The investigation run failed.';
      dom.stageState.appendChild(
        stateBlock('error', 'Run failed', `${detail} A failed run is still a real incident.`, 'Retry case', () => selectJob(state.selectedJobId, { updateUrl: false }))
      );
      if (dom.verdictCard) dom.verdictCard.hidden = true;
      return;
    }
    if (!state.mapModel || !state.mapModel.nodes.length) {
      dom.stageState.appendChild(stateBlock('empty', 'No map nodes', 'This case has no symptom, cause or evidence nodes to show.'));
      if (dom.verdictCard) dom.verdictCard.hidden = true;
      return;
    }
    dom.stageState.replaceChildren();
  }

  function confidenceRing() {
    const confidence = currentConfidence() || {};
    const score = confidenceScoreValue(confidence);
    const actual = score === null ? 0 : Math.max(0, Math.min(1, score));
    const pct = score === null ? null : Math.round(actual * 100);
    const radius = 38;
    const circumference = 2 * Math.PI * radius;
    const svg = svgEl('svg', {
      class: 'confidence-ring__svg',
      viewBox: '0 0 96 96',
      role: 'img',
      'aria-label': score === null
        ? `Confidence ${confidenceLabel(confidence.level)}, score not reported`
        : `Confidence ${confidenceLabel(confidence.level)}, score ${score}`,
    });
    svg.appendChild(svgEl('circle', { class: 'ring-track', cx: '48', cy: '48', r: String(radius) }));
    const progress = svgEl('circle', {
      class: 'ring-progress',
      cx: '48',
      cy: '48',
      r: String(radius),
      transform: 'rotate(-90 48 48)',
    });
    progress.style.strokeDasharray = String(circumference);
    progress.style.strokeDashoffset = String(circumference * (1 - actual));
    svg.appendChild(progress);
    state.ringProgressEl = progress;
    state.ringCircumference = circumference;
    state.ringActual = actual;
    state.ringValueEl = null;
    return h('div', { class: 'confidence-ring' }, svg);
  }

  function renderVerdictCard() {
    if (!dom.verdictCard || !dom.verdictBody) return;
    if (state.jobLoading || state.jobError || !state.snapshot) {
      dom.verdictCard.hidden = true;
      return;
    }
    dom.verdictCard.hidden = false;
    dom.verdictBody.replaceChildren();
    const diagnosis = state.snapshot.diagnosis || {};
    const running = isRunning(state.snapshot.status);
    const runStep = currentRunStep(state.snapshot);
    const verdict = diagnosis.verdict || currentVerdict();
    const severity = diagnosis.severity || currentSeverity();
    const confidence = diagnosis.confidence || {};
    const verdictKey = String(verdict || '').toLowerCase();
    const inconclusive = ['inconclusive', 'insufficient_evidence'].includes(verdictKey);
    const option = topRemediationOption();
    const facts = extractDiagnosisFacts(state.snapshot);
    const confidenceText = running && !confidence.level
      ? 'Pending'
      : confidenceLabel(confidence.level);

    const ring = confidenceRing();
    const confidenceCopy = h('div', { class: 'verdict-confidence-copy' }, [
      h('div', { class: 'verdict-label' }, 'Confidence'),
      h('div', { class: 'verdict-level' }, confidenceText),
    ]);
    dom.verdictBody.appendChild(
      h('div', { class: 'verdict-head' }, [
        h('div', {}, [
          h('div', { class: 'verdict-badges' }, [
            h('div', { class: `verdict-verdict${running ? ' verdict-verdict--investigating' : ''}${inconclusive ? ' verdict-verdict--inconclusive' : ''}` }, running ? 'Investigating' : verdictLabel(verdict)),
            h('div', { class: 'verdict-severity' }, running ? `Step: ${runStep}` : `Severity: ${severityLabel(severity)}`),
          ]),
        ]),
        h('div', { class: 'verdict-confidence' }, [ring, confidenceCopy]),
      ])
    );
    dom.verdictBody.appendChild(
      h('div', { class: 'verdict-block' }, [
        h('div', { class: 'verdict-label' }, 'What broke'),
        h('div', { class: 'verdict-symptom' }, facts.whatBroke),
      ])
    );
    dom.verdictBody.appendChild(
      h('div', { class: 'verdict-block' }, [
        h('div', { class: 'verdict-label' }, 'Why'),
        h('div', { class: 'verdict-text' }, facts.why),
      ])
    );
    const changeNode = option
      ? h('div', {}, [
          h('div', { class: 'verdict-change-row' }, [
            h('button', {
              type: 'button',
              class: 'verdict-change',
              onclick: (event) => openFixSheet(event.currentTarget, { kicker: 'What to do' }),
            }, textOr(option.title || option.id, 'Remediation option')),
            h('span', { class: 'not-applied' }, textOr(option.diff_label, 'NOT APPLIED')),
          ]),
        ])
      : h('div', { class: 'verdict-text' }, running
        ? 'The recommendation appears when the investigation finishes.'
        : inconclusive ? 'No change proposed while inconclusive.' : 'No remediation option returned.');
    dom.verdictBody.appendChild(
      h('div', { class: 'verdict-block' }, [
        h('div', { class: 'verdict-label' }, 'What to change'),
        changeNode,
      ])
    );
    const fixButton = h('button', {
      type: 'button',
      class: 'key key--small key--primary',
      onclick: (event) => openFixSheet(event.currentTarget, { kicker: 'What to do' }),
    }, 'Fix and decide');
    dom.verdictBody.appendChild(h('div', { class: 'verdict-actions' }, [fixButton]));

    const progressValue = state.verdictLanded ? state.ringActual : 0;
    setRingProgress(progressValue, { animate: false });
  }

  function openSheet({ kicker, title, body, trigger }) {
    if (!dom.sideSheet) return;
    state.sheetTrigger = trigger || document.activeElement;
    dom.sheetKicker.textContent = kicker || '';
    dom.sheetTitle.textContent = title || '';
    dom.sheetBody.replaceChildren();
    appendChildren(dom.sheetBody, body);
    dom.sheetBody.scrollTop = 0;
    dom.sideSheet.hidden = false;
    dom.sideSheet.inert = false;
    dom.sideSheet.removeAttribute('aria-hidden');
    dom.appShell.classList.add('sheet-open');
    if (!prefersReduced()) {
      dom.sideSheet.animate(
        [
          { opacity: 0, transform: 'translateX(21px)' },
          { opacity: 1, transform: 'translateX(0)' },
        ],
        { duration: 250, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' }
      );
    }
    if (dom.sheetTitle) dom.sheetTitle.focus();
  }

  function closeSheet({ restoreFocus = true, silent = false } = {}) {
    if (!dom.sideSheet || dom.sideSheet.hidden) return;
    dom.sideSheet.hidden = true;
    dom.sideSheet.inert = true;
    dom.appShell.classList.remove('sheet-open');
    state.sheetMode = null;
    state.sheetNodeId = null;
    if (state.map) state.map.clearSelection();
    const trigger = state.sheetTrigger;
    state.sheetTrigger = null;
    if (restoreFocus && trigger && trigger.isConnected && typeof trigger.focus === 'function') {
      trigger.focus();
    }
    if (!silent && state.map) {
      requestAnimationFrame(() => state.map.fitVisible({ animate: true }));
    }
  }

  function nodeKicker(node) {
    if (!node) return '';
    if (node.type === 'symptom') return 'What happened';
    if (node.type === 'root') return 'Root cause';
    if (node.type === 'evidence') return node.isGroup ? 'Evidence' : 'Exhibit';
    if (node.kind === 'supported') return 'Supported cause';
    if (node.kind === 'refuted') return 'Ruled out cause';
    return 'Still open cause';
  }

  function handleNodeSelect(node) {
    if (!node) return;
    if (node.type === 'symptom') state.currentStep = 1;
    else if (node.type === 'cause' || node.type === 'root' || node.type === 'evidence') {
      if (state.currentStep === 0) state.currentStep = 2;
    }
    updateStepBar();
    if (node.type === 'evidence' && !node.isGroup) {
      openEvidenceSheet(node.evidenceId, document.activeElement, { nodeId: node.id });
    } else {
      openNodeSheet(node.id, { focusNode: true });
    }
  }

  function handleNodeSelectById(nodeId) {
    if (!state.mapModel) return;
    const node = state.mapModel.nodes.find((item) => item.id === nodeId);
    if (node) handleNodeSelect(node);
  }

  function evidenceRef(id, triggerLabel) {
    const clean = String(id || '').trim();
    if (!clean) return null;
    const label = exhibitLabel(clean);
    const evidence = state.evidenceMap.get(clean);
    const source = evidence && evidence.source ? ` from ${evidence.source}` : '';
    const button = h('button', {
      type: 'button',
      class: 'evidence-ref',
      dataset: { evidenceId: clean },
      aria: { label: `Open exhibit ${label}${source}${triggerLabel ? `, ${triggerLabel}` : ''}` },
    }, label);
    button.addEventListener('click', () => openEvidenceSheet(clean, button));
    return button;
  }

  function evidenceRefs(ids, triggerLabel) {
    const cleanIds = uniqueList(idList(ids));
    if (!cleanIds.length) return h('span', { class: 'meta-text' }, 'No evidence cited.');
    return h('span', { class: 'evidence-refs' }, cleanIds.map((id) => evidenceRef(id, triggerLabel)));
  }

  function evidenceListSection(ids, title = 'Evidence') {
    const cleanIds = uniqueList(idList(ids));
    const section = h('div', { class: 'sheet-section' }, [
      h('h3', {}, `${title} (${cleanIds.length})`),
    ]);
    if (!cleanIds.length) {
      section.appendChild(h('p', { class: 'sheet-empty' }, 'No evidence recorded for this node.'));
      return section;
    }
    const list = h('div', { class: 'evidence-list' });
    for (const id of cleanIds) {
      const evidence = state.evidenceMap.get(id);
      const label = exhibitLabel(id);
      const details = h('details', { class: 'evidence-item' }, [
        h('summary', {}, [
          h('span', { class: 'evidence-id' }, label),
          h('span', { class: 'evidence-source' }, evidence ? humanize(evidence.source, 'Evidence') : 'Evidence not loaded'),
          evidence && evidence.timestamp
            ? h('span', { class: 'evidence-meta' }, String(evidence.timestamp))
            : null,
        ]),
      ]);
      const body = h('div', { class: 'evidence-item-body' });
      if (!evidence) {
        body.appendChild(h('p', { class: 'sheet-empty' }, `No record content is loaded for ${id}.`));
      } else {
        const meta = metaGrid([
          { label: 'Evidence id', value: textOr(evidence.id, id), mono: true },
          { label: 'Source', value: textOr(evidence.source, 'Not reported') },
          { label: 'Timestamp', value: textOr(evidence.timestamp, 'Not reported'), mono: true },
          { label: 'SHA-256', value: textOr(evidence.sha256, 'Not reported'), mono: true },
        ]);
        if (meta) body.appendChild(meta);
        const flags = asArray(evidence.injection_flags);
        if (flags.length) {
          body.appendChild(
            h('div', { class: 'evidence-flags' }, [
              statusBadge('warning', `${flags.length} injection flag(s)`),
              ...flags.map((flag) => h('span', { class: 'evidence-meta' }, typeof flag === 'object' ? prettyJson(flag) : String(flag))),
            ])
          );
        }
        body.appendChild(h('pre', { class: 'code-block' }, prettyJson(evidence.arguments || {})));
        body.appendChild(
          h('pre', { class: 'code-block' }, prettyJson(evidence.masked_content !== undefined ? evidence.masked_content : null))
        );
      }
      details.appendChild(body);
      list.appendChild(details);
    }
    section.appendChild(list);
    return section;
  }

  function buildNodeSheetBody(node) {
    const body = h('div', { class: 'sheet-section' });
    if (node.type === 'evidence') {
      const owner = state.mapModel && state.mapModel.nodes.find((item) => item.id === node.ownerId);
      body.appendChild(
        h('p', {}, `Evidence grouped under ${owner ? owner.caption || owner.label : 'this case'}. Click an exhibit to expand it.`)
      );
      body.appendChild(evidenceListSection(node.evidenceIds, 'Exhibits'));
      return body;
    }
    if (node.type === 'symptom') {
      body.appendChild(h('p', {}, node.summary));
      const incident = currentIncident();
      const windowInfo = incident.window || {};
      const meta = metaGrid([
        state.snapshot ? { label: 'Job id', value: state.snapshot.job_id, mono: true } : null,
        state.snapshot && state.snapshot.trace_id ? { label: 'Trace id', value: state.snapshot.trace_id, mono: true } : null,
        incident.services && incident.services.length ? { label: 'Services', value: asArray(incident.services).join(', ') } : null,
        incident.assets && incident.assets.length ? { label: 'Assets', value: asArray(incident.assets).join(', ') } : null,
        windowInfo.start || windowInfo.end
          ? { label: 'Window', value: `${textOr(windowInfo.start, 'start not reported')} to ${textOr(windowInfo.end, 'end not reported')}`, mono: true }
          : null,
      ]);
      if (meta) body.appendChild(meta);
      const next = h('button', { type: 'button', class: 'key key--small key--primary' }, 'Next: Why we think so');
      next.addEventListener('click', () => goToStep(2));
      body.appendChild(h('div', { class: 'sheet-actions' }, next));
      body.appendChild(evidenceListSection(node.evidenceIds, 'Evidence'));
      return body;
    }
    if (node.type === 'root') {
      body.appendChild(
        h('div', { class: 'sheet-actions' }, [
          statusBadge('supported', node.caption === 'Unresolved root cause' ? 'Unresolved' : 'Root cause'),
        ])
      );
      body.appendChild(h('p', {}, node.summary));
      const meta = metaGrid([
        state.snapshot ? { label: 'Job id', value: state.snapshot.job_id, mono: true } : null,
        state.snapshot && state.snapshot.trace_id ? { label: 'Trace id', value: state.snapshot.trace_id, mono: true } : null,
        node.component ? { label: 'Component', value: String(node.component), mono: true } : null,
        node.mechanism ? { label: 'Mechanism', value: String(node.mechanism) } : null,
        node.trigger ? { label: 'Trigger', value: String(node.trigger) } : null,
        node.onsetAt ? { label: 'Onset', value: String(node.onsetAt), mono: true } : null,
      ]);
      if (meta) body.appendChild(meta);
      const fix = h('button', { type: 'button', class: 'key key--small key--primary' }, 'Fix and decide');
      fix.addEventListener('click', (event) => openFixSheet(event.currentTarget, { kicker: 'What to do' }));
      body.appendChild(h('div', { class: 'sheet-actions' }, fix));
      body.appendChild(evidenceListSection(node.evidenceIds, 'Evidence'));
      const diagnosis = currentDiagnosis() || {};
      const reasons = asArray(diagnosis.confidence && diagnosis.confidence.reasons);
      if (reasons.length) {
        const details = h('details', { class: 'sheet-section' }, [
          h('summary', {}, `Confidence reasons (${reasons.length})`),
          h('ul', { class: 'reasons-list' }, reasons.map((reason) => h('li', { class: 'evidence-note' }, String(reason)))),
        ]);
        body.appendChild(details);
      }
      const lineage = h('details', { class: 'sheet-section' }, [h('summary', {}, 'Lineage')]);
      const lineageBody = h('div', { class: 'lineage-wrap' }, skeletonBlock(2));
      lineage.appendChild(lineageBody);
      lineage.addEventListener('toggle', () => {
        if (lineage.open) renderLineageInto(lineageBody);
      });
      body.appendChild(lineage);
      return body;
    }
    if (node.type === 'cause') {
      body.appendChild(
        h('div', { class: 'sheet-actions' }, [
          statusBadge(node.kind, { supported: 'Supported', refuted: 'Ruled out', unknown: 'Still open' }[node.kind]),
          node.score !== null && node.score !== undefined
            ? h('span', { class: 'meta-text' }, `Score: ${node.score}`)
            : null,
        ])
      );
      body.appendChild(h('p', { class: node.kind === 'refuted' ? 'ruled-out-text' : '' }, node.statement || 'Statement not reported.'));
      const meta = metaGrid([
        node.component ? { label: 'Component', value: String(node.component), mono: true } : null,
        node.failureDomain ? { label: 'Domain', value: humanize(node.failureDomain) } : null,
        node.mechanism ? { label: 'Mechanism', value: String(node.mechanism) } : null,
        node.trigger && node.trigger !== 'unknown' ? { label: 'Trigger', value: String(node.trigger) } : null,
      ]);
      if (meta) body.appendChild(meta);
      if (node.reasonRejected) {
        body.appendChild(h('p', { class: `evidence-note${node.kind === 'refuted' ? ' ruled-out-text' : ''}` }, node.reasonRejected));
      }
      if (node.evidenceQuote) {
        body.appendChild(h('pre', { class: 'code-block' }, String(node.evidenceQuote)));
      }
      if (node.kind === 'supported') {
        const fix = h('button', { type: 'button', class: 'key key--small key--primary' }, 'Fix and decide');
        fix.addEventListener('click', (event) => openFixSheet(event.currentTarget, { kicker: 'What to do' }));
        body.appendChild(h('div', { class: 'sheet-actions' }, fix));
      }
      body.appendChild(evidenceListSection(node.evidenceIds, 'Evidence'));
      return body;
    }
    body.appendChild(h('p', {}, node.summary || 'Node detail'));
    return body;
  }

  function openNodeSheet(nodeId, options = {}) {
    if (!state.mapModel) return;
    const node = state.mapModel.nodes.find((item) => item.id === nodeId);
    if (!node) return;
    if (node.type === 'evidence' && !node.isGroup) {
      openEvidenceSheet(node.evidenceId, options.trigger, { nodeId: node.id });
      return;
    }
    state.sheetMode = 'node';
    state.sheetNodeId = nodeId;
    const kicker = options.kicker || nodeKicker(node);
    const title = node.type === 'symptom'
      ? 'Symptom'
      : node.type === 'root'
      ? (node.caption === 'Unresolved root cause' ? 'Unresolved root cause' : 'Root cause')
      : node.label;
    openSheet({ kicker, title, body: buildNodeSheetBody(node), trigger: options.trigger || state.sheetTrigger });
    if (state.map) {
      state.map.selectNode(nodeId);
      if (options.focusNode !== false) {
        requestAnimationFrame(() => {
          if (state.map && state.sheetNodeId === nodeId) state.map.focusNode(nodeId, { animate: true });
        });
      }
    }
    setUrlState({ node: nodeId });
  }

  function openEvidenceSheet(evidenceId, trigger, options = {}) {
    const id = String(evidenceId || '');
    if (!id) return;
    state.sheetMode = 'evidence';
    state.sheetNodeId = `evidence:${id}`;
    const evidence = state.evidenceMap.get(id);
    const body = h('div', { class: 'sheet-section' });
    if (!evidence) {
      body.appendChild(stateBlock('empty', 'Evidence not loaded', `No record content is loaded for ${id}.`));
      body.appendChild(metaGrid([{ label: 'Evidence id', value: id, mono: true }]));
    } else {
      const meta = metaGrid([
        { label: 'Exhibit', value: exhibitLabel(id) },
        { label: 'Evidence id', value: textOr(evidence.id, id), mono: true },
        { label: 'Source', value: textOr(evidence.source, 'Not reported') },
        { label: 'Timestamp', value: textOr(evidence.timestamp, 'Not reported'), mono: true },
        { label: 'SHA-256', value: textOr(evidence.sha256, 'Not reported'), mono: true },
      ]);
      if (meta) body.appendChild(meta);
      const flags = asArray(evidence.injection_flags);
      body.appendChild(
        h('div', { class: 'evidence-flags' }, [
          flags.length ? statusBadge('warning', `${flags.length} injection flag(s)`) : statusBadge('supported', 'No injection flags'),
          ...flags.map((flag) => h('span', { class: 'evidence-meta' }, typeof flag === 'object' ? prettyJson(flag) : String(flag))),
        ])
      );
      body.appendChild(h('h3', {}, 'Arguments'));
      body.appendChild(h('pre', { class: 'code-block' }, prettyJson(evidence.arguments || {})));
      body.appendChild(h('h3', {}, 'Masked content'));
      body.appendChild(
        h('pre', { class: 'code-block' }, prettyJson(evidence.masked_content !== undefined ? evidence.masked_content : null))
      );
    }
    openSheet({
      kicker: 'Exhibit',
      title: `${exhibitLabel(id)} ${evidence ? humanize(evidence.source, 'Evidence') : 'Evidence'}`,
      body,
      trigger: trigger || state.sheetTrigger,
    });
    if (state.map) {
      const nodeId = options.nodeId || `evidence:${id}`;
      if (state.map.getLayout().byId.has(nodeId) && state.map.isNodeVisible(state.map.getLayout().byId.get(nodeId))) {
        state.map.selectNode(nodeId);
      }
    }
    setUrlState({ node: options.nodeId || `evidence:${id}` });
  }

  function inferLayer(name) {
    const value = String(name || '');
    if (value.includes('://')) return 'source';
    return 'unknown';
  }

  function layerRank(layer, name) {
    const key = String(layer || inferLayer(name)).toLowerCase();
    const order = { source: 0, http: 0, config: 0, artifact: 4 };
    return order[key] !== undefined ? order[key] : 2;
  }

  function computeLayerRanks(nodes, edges) {
    const byName = new Map(nodes.map((node) => [node.name, node]));
    const upstreamOf = new Map(nodes.map((node) => [node.name, new Set()]));
    for (const node of nodes) {
      for (const upstream of asArray(node.upstream)) {
        if (byName.has(upstream)) upstreamOf.get(node.name).add(upstream);
      }
    }
    for (const edge of edges) {
      if (!edge || !edge.from || !edge.to) continue;
      if (!upstreamOf.has(edge.from)) upstreamOf.set(edge.from, new Set());
      if (byName.has(edge.to)) upstreamOf.get(edge.from).add(edge.to);
    }
    const memo = new Map();
    const visiting = new Set();
    function rank(name) {
      if (memo.has(name)) return memo.get(name);
      if (visiting.has(name)) return layerRank((byName.get(name) || {}).layer, name);
      visiting.add(name);
      const upstream = [...(upstreamOf.get(name) || [])].filter((item) => byName.has(item));
      let value;
      if (!upstream.length) {
        const node = byName.get(name) || {};
        value = layerRank(node.layer, node.name);
      } else {
        value = 1 + Math.max(...upstream.map(rank));
      }
      visiting.delete(name);
      memo.set(name, value);
      return value;
    }
    const ranks = new Map();
    for (const node of nodes) ranks.set(node.name, rank(node.name));
    return ranks;
  }

  function lineageFromDocument(documentNode, incident) {
    const doc = documentNode || {};
    const nodes = [];
    const byName = new Map();
    function addNode(node) {
      if (!node || !node.name || byName.has(node.name)) return;
      const clean = { name: String(node.name), layer: node.layer || inferLayer(node.name), upstream: asArray(node.upstream).map(String) };
      byName.set(clean.name, clean);
      nodes.push(clean);
    }
    for (const source of asArray(doc.sources)) addNode({ name: source.name, layer: source.type || 'source', upstream: [] });
    for (const dataset of asArray(doc.datasets)) addNode({ name: dataset.name, layer: dataset.layer, upstream: dataset.upstream });
    for (const artifact of asArray(doc.artifacts)) addNode({ name: artifact.name, layer: artifact.layer || 'artifact', upstream: artifact.upstream });
    const edges = [];
    for (const node of nodes) {
      for (const upstream of node.upstream) {
        if (!byName.has(upstream)) {
          const source = asArray(doc.sources).find((item) => item.name === upstream);
          addNode({ name: upstream, layer: source ? source.type || 'source' : inferLayer(upstream), upstream: [] });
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
    const seeds = nodes.filter((node) =>
      terms.some((term) => node.name.includes(term) || (term.length > 3 && term.includes(node.name)) || (node.layer && term.toLowerCase().includes(String(node.layer).toLowerCase())))
    ).map((node) => node.name);
    return { available: true, nodes, edges, seeds, upstream_order: seeds };
  }

  function normalizeLineage(source, incident) {
    if (!source || typeof source !== 'object') return null;
    if (source.nodes && source.edges) {
      const nodes = [];
      const byName = new Map();
      function add(node) {
        if (!node || !node.name || byName.has(node.name)) return;
        const clean = { name: String(node.name), layer: node.layer || inferLayer(node.name), upstream: asArray(node.upstream).map(String) };
        byName.set(clean.name, clean);
        nodes.push(clean);
      }
      for (const node of asArray(source.nodes)) add(node);
      for (const edge of asArray(source.edges)) {
        if (edge && edge.from && !byName.has(edge.from)) add({ name: edge.from, layer: inferLayer(edge.from), upstream: [] });
        if (edge && edge.to && !byName.has(edge.to)) add({ name: edge.to, layer: inferLayer(edge.to), upstream: [] });
      }
      return {
        available: true,
        nodes,
        edges: asArray(source.edges).filter((edge) => edge && edge.from && edge.to).map((edge) => ({ from: String(edge.from), to: String(edge.to) })),
        seeds: asArray(source.seeds).map(String),
      };
    }
    if (source.document) return lineageFromDocument(source.document, incident);
    if (source.sources || source.datasets) return lineageFromDocument(source, incident);
    return null;
  }

  function renderLineageSvg(lineage) {
    const nodes = asArray(lineage.nodes);
    const edges = asArray(lineage.edges);
    if (!nodes.length) return null;
    const seeds = new Set(asArray(lineage.seeds));
    const rankOf = computeLayerRanks(nodes, edges);
    const columns = new Map();
    for (const node of nodes) {
      const rank = rankOf.get(node.name);
      if (!columns.has(rank)) columns.set(rank, []);
      columns.get(rank).push(node);
    }
    const ranks = [...columns.keys()].sort((a, b) => a - b);
    const nodeWidth = 240;
    const nodeHeight = 55;
    const gapX = 34;
    const gapY = 21;
    const pad = 5;
    const maxRows = Math.max(...ranks.map((rank) => columns.get(rank).length));
    const width = pad * 2 + ranks.length * nodeWidth + (ranks.length - 1) * gapX;
    const height = pad * 2 + maxRows * nodeHeight + (maxRows - 1) * gapY;
    const positions = new Map();
    ranks.forEach((rank, columnIndex) => {
      const column = columns.get(rank).slice().sort((a, b) => a.name.localeCompare(b.name));
      column.forEach((node, rowIndex) => {
        positions.set(node.name, { x: pad + columnIndex * (nodeWidth + gapX), y: pad + rowIndex * (nodeHeight + gapY) });
      });
    });
    const svg = svgEl('svg', {
      class: 'lineage-svg',
      viewBox: `0 0 ${width} ${height}`,
      role: 'img',
      'aria-label': `Lineage graph with ${nodes.length} nodes and ${edges.length} links.`,
    });
    const defs = svgEl('defs');
    const marker = svgEl('marker', { id: 'lineage-arrow', viewBox: '0 0 6 6', refX: '5', refY: '3', markerWidth: '6', markerHeight: '6', orient: 'auto-start-reverse' });
    marker.appendChild(svgEl('path', { d: 'M0,0 L6,3 L0,6 z', class: 'lineage-arrow' }));
    defs.appendChild(marker);
    svg.appendChild(defs);
    for (const edge of edges) {
      const fromPos = positions.get(edge.from);
      const toPos = positions.get(edge.to);
      if (!fromPos || !toPos) continue;
      let left = fromPos;
      let right = toPos;
      if (rankOf.get(edge.from) > rankOf.get(edge.to)) { left = toPos; right = fromPos; }
      svg.appendChild(svgEl('line', {
        class: 'lineage-edge',
        x1: String(left.x + nodeWidth),
        y1: String(left.y + nodeHeight / 2),
        x2: String(right.x),
        y2: String(right.y + nodeHeight / 2),
        'marker-end': 'url(#lineage-arrow)',
      }));
    }
    for (const node of nodes) {
      const pos = positions.get(node.name);
      if (!pos) continue;
      const group = svgEl('g', { class: `lineage-node${seeds.has(node.name) ? ' lineage-node--seed' : ''}` });
      group.appendChild(svgEl('title', {}, `${node.name} (${node.layer})`));
      group.appendChild(svgEl('rect', { x: String(pos.x), y: String(pos.y), width: String(nodeWidth), height: String(nodeHeight), rx: '13' }));
      group.appendChild(svgEl('text', { x: String(pos.x + 10), y: String(pos.y + 22) }, node.name.length > 32 ? `${node.name.slice(0, 29)}...` : node.name));
      group.appendChild(svgEl('text', { x: String(pos.x + 10), y: String(pos.y + 42), class: 'layer' }, String(node.layer || 'unknown')));
      svg.appendChild(group);
    }
    return svg;
  }

  async function renderLineageInto(container) {
    if (!container) return;
    container.replaceChildren(skeletonBlock(2));
    let lineage = normalizeLineage(state.snapshot && state.snapshot.lineage, currentIncident());
    if ((!lineage || !lineage.nodes.length) && state.lineageFallback && state.lineageFallback !== 'loading') {
      lineage = state.lineageFallback;
    }
    if ((!lineage || !lineage.nodes.length) && !state.lineageFallbackError) {
      state.lineageFallback = 'loading';
      try {
        const data = await apiFetch('/api/lineage');
        state.lineageFallback = normalizeLineage(data, currentIncident());
      } catch (err) {
        state.lineageFallbackError = err;
        state.lineageFallback = null;
      }
      lineage = state.lineageFallback && state.lineageFallback !== 'loading' ? state.lineageFallback : lineage;
    }
    container.replaceChildren();
    if (!lineage || !lineage.nodes.length) {
      container.appendChild(h('p', { class: 'sheet-empty' }, state.lineageFallbackError ? errorMessage(state.lineageFallbackError) : 'No lineage recorded for this case.'));
      return;
    }
    const svg = renderLineageSvg(lineage);
    if (svg) container.appendChild(svg);
    container.appendChild(h('p', { class: 'meta-text' }, `${lineage.nodes.length} nodes, ${lineage.edges.length} links.`));
  }

  function renderAll() {
    renderTopbar();
    renderSignals();
    renderSignalPreview();
    renderPasteError();
    renderJobs();
    renderStageState();
    renderVerdictCard();
    updateStepBar();
    updateExploreToggle();
    updateReplayButton();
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

  function renderDiff(diff) {
    const pre = h('pre', { class: 'diff', 'aria-label': 'Proposed diff, not applied' });
    for (const line of String(diff || '').split('\n')) {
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
    for (const citation of asArray(option && option.citations)) ids.push(...idList(citation && citation.evidence_ids));
    return uniqueList(ids);
  }

  function optionListBlock(title, items, emptyText, barClass) {
    const clean = asArray(items).filter((item) => item !== null && item !== undefined && item !== '');
    const block = h('div', { class: `option-block${barClass ? ` ${barClass}` : ''}` }, [h('h3', {}, title)]);
    if (!clean.length) {
      block.appendChild(h('p', {}, emptyText));
      return block;
    }
    block.appendChild(
      h('ul', {}, clean.map((item) => h('li', {}, typeof item === 'object' ? prettyJson(item) : String(item))))
    );
    return block;
  }

  function renderApprovalSection() {
    const snapshot = state.snapshot || {};
    const section = h('div', { class: 'sheet-section', id: 'approval-section' }, [
      h('h3', {}, 'Approval gate'),
      h('p', { class: 'approval-rule' }, 'Approve, Reject and Send back record the decision only. Nothing is applied or executed.'),
    ]);
    const pkg = state.package;
    const pkgError = state.packageError;
    const status = String(snapshot.status || '').toLowerCase();
    if (!pkg) {
      if (isRunning(status)) {
        section.appendChild(stateBlock('empty', 'Approval package pending', 'The approval package appears after diagnosis finishes.'));
        return section;
      }
      if (!pkgError && snapshot.replay && (snapshot.approval_package_version === null || snapshot.approval_package_version === undefined)) {
        section.appendChild(stateBlock('empty', 'No approval package stored', 'This saved job has no approval package.'));
        return section;
      }
      if (pkgError) {
        section.appendChild(stateBlock('error', 'Approval package unavailable', errorMessage(pkgError), 'Retry approval package', () => refreshSelectedJob(state.selectedJobId, state.loadToken, true)));
        return section;
      }
      if (status === 'failed') {
        section.appendChild(stateBlock('error', 'Approval gate unavailable', 'The run failed before an approval package was created.'));
        return section;
      }
      section.appendChild(stateBlock('empty', 'No approval package yet', 'The approval package is not available for this case.'));
      return section;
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
    const statusLine = h('p', { class: 'approval-rule' }, ['Decision status: ']);
    statusLine.appendChild(statusBadge(decisionStatusKind(pkg.decision_status), decisionStatusLabel(pkg.decision_status)));
    statusLine.appendChild(document.createTextNode(' | Applied: no | Executed: no'));
    section.appendChild(statusLine);
    section.appendChild(
      h('div', { class: 'approval-meta' }, [
        h('div', { class: 'approval-meta-item' }, [h('span', {}, 'Package: '), h('span', { class: 'mono' }, textOr(pkg.package_id, 'Not reported'))]),
        h('div', { class: 'approval-meta-item' }, [h('span', {}, 'Version: '), h('span', { class: 'mono' }, textOr(pkg.package_version, 'Not reported'))]),
        h('div', { class: 'approval-meta-item' }, [h('span', {}, 'Hash: '), h('span', { class: 'mono' }, textOr(pkg.package_hash || pkg.package_sha256, 'Not reported'))]),
      ])
    );
    const decisions = asArray(pkg.package_decisions).length
      ? asArray(pkg.package_decisions)
      : pkg.latest_decision
      ? [pkg.latest_decision]
      : [];
    if (decisions.length) {
      section.appendChild(
        h('div', { class: 'decision-list' }, decisions.map((decision) => {
          const record = h('div', { class: 'decision-item' }, [
            h('div', { class: 'decision-item-head' }, [
              statusBadge(decisionRecordKind(decision.decision), decisionLabel(decision.decision)),
              h('span', { class: 'meta-text' }, `Reviewer: ${textOr(decision.reviewer, 'Not reported')}`),
              h('span', { class: 'meta-text' }, `Time: ${textOr(decision.time || decision.timestamp, 'Not reported')}`),
            ]),
          ]);
          if (decision.comment) record.appendChild(h('div', { class: 'decision-comment' }, `Comment: ${decision.comment}`));
          return record;
        }))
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
      const sealIcon = { approve: 'check', reject: 'cross', send_back: 'return' }[state.lastDecisionKind];
      const seal = sealIcon
        ? h('span', { class: `decision-seal decision-seal--${state.lastDecisionKind}`, 'aria-hidden': 'true' }, icon(sealIcon))
        : null;
      section.appendChild(
        h('div', { class: 'inline-success decision-result', role: 'status' }, [
          seal,
          h('span', {}, state.decisionMessage),
        ])
      );
    }
    if (state.decisionError) {
      section.appendChild(h('div', { class: 'inline-error', role: 'alert' }, state.decisionError));
    }
    if (latestDecision && !state.decisionMessage) {
      section.appendChild(
        h('div', { class: 'state-block' }, [
          h('div', { class: 'state-title' }, 'Decision recorded'),
          h('div', { class: 'state-text' }, `${decisionLabel(latestDecision.decision)} by ${textOr(latestDecision.reviewer, 'reviewer not reported')}. Nothing was applied.`),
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
    reviewer.addEventListener('input', () => { draft.reviewer = reviewer.value; });
    const comment = h('textarea', {
      id: 'approval-comment',
      name: 'comment',
      rows: '3',
      placeholder: 'Optional for approve or reject; required for send back.',
      disabled: formDisabled,
    }, draft.comment);
    comment.addEventListener('input', () => { draft.comment = comment.value; });
    const buttons = [
      ['approve', 'Approve', 'key key--primary key--approve', 'check'],
      ['reject', 'Reject', 'key key--reject', 'cross'],
      ['send_back', 'Send back', 'key key--sendback', 'return'],
    ].map(([decision, label, cls, iconName]) => {
      const button = h('button', { type: 'button', class: cls, disabled: formDisabled }, [
        icon(iconName),
        h('span', {}, label),
      ]);
      button.addEventListener('click', () => submitDecision(decision));
      return button;
    });
    const form = h('div', { class: 'approval-form', 'aria-busy': state.decisionBusy ? 'true' : 'false' }, [
      h('div', { class: 'field' }, [h('label', { for: 'approval-reviewer' }, 'Reviewer'), reviewer]),
      h('div', { class: 'field' }, [h('label', { for: 'approval-comment' }, 'Comment'), comment]),
      h('div', { class: 'form-actions' }, buttons),
    ]);
    if (latestDecision) {
      form.appendChild(h('p', { class: 'approval-rule' }, 'This package version already has a recorded decision. The controls stay visible but disabled.'));
    }
    section.appendChild(form);
    return section;
  }

  function renderFixSheetContent() {
    if (state.sheetMode !== 'fix' || !dom.sheetBody) return;
    const body = dom.sheetBody;
    body.replaceChildren();
    const snapshot = state.snapshot || {};
    const diagnosis = snapshot.diagnosis || {};
    const pkg = state.package || {};
    const options = asArray(pkg.options).length ? asArray(pkg.options) : asArray(diagnosis.recommendations);
    if (snapshot.replay) {
      body.appendChild(
        h('p', { class: 'replay-notice' }, [
          h('strong', {}, 'Replay from saved job.'),
          ' ',
          textOr(snapshot.replay_reason, 'Values come from saved files.'),
        ])
      );
    }
    if (!options.length) {
      const verdictKey = String(diagnosis.verdict || currentVerdict() || '').toLowerCase();
      const inconclusive = ['inconclusive', 'insufficient_evidence'].includes(verdictKey);
      if (inconclusive) {
        const wrap = h('div', { class: 'sheet-section' }, [
          h('h3', {}, 'No fix proposed'),
          h('p', {}, 'Diagnosis is inconclusive, so no remediation is proposed. Missing evidence and next checks are listed below.'),
        ]);
        const missing = asArray(diagnosis.missing_evidence);
        if (missing.length) {
          const list = h('div', { class: 'missing-evidence' });
          for (const item of missing) {
            const sources = uniqueList(
              asArray(item && item.attempted_sources).flatMap((value) => extractEvidenceIds(value))
            );
            list.appendChild(
              h('div', { class: 'missing-item' }, [
                h('div', { class: 'missing-title' }, textOr(item && item.description, 'Missing evidence item')),
                h('div', { class: 'missing-meta' }, [
                  item && item.importance ? `Importance: ${item.importance}` : null,
                  item && item.would_change_verdict !== undefined ? `Would change verdict: ${item.would_change_verdict ? 'yes' : 'no'}` : null,
                ].filter(Boolean).join(' | ')),
                item && item.how_to_get ? h('div', { class: 'missing-text' }, `How to get it: ${item.how_to_get}`) : null,
                sources.length ? h('div', { class: 'missing-text' }, [h('span', {}, 'Attempted sources: '), evidenceRefs(sources, 'missing evidence')]) : null,
              ])
            );
          }
          wrap.appendChild(h('h3', {}, `Missing evidence (${missing.length})`));
          wrap.appendChild(list);
        } else {
          wrap.appendChild(h('p', {}, 'No missing evidence items were reported.'));
        }
        const checks = asArray(diagnosis.next_checks);
        if (checks.length) {
          wrap.appendChild(h('h3', {}, 'Next checks'));
          wrap.appendChild(h('ul', {}, checks.map((check) => h('li', {}, typeof check === 'object' ? prettyJson(check) : String(check)))));
        }
        body.appendChild(wrap);
      } else {
        body.appendChild(stateBlock('empty', 'No remediation returned', 'The diagnosis did not include a recommendation. No change is proposed.'));
      }
    } else {
      options.forEach((option, index) => {
        const targetParts = [];
        if (option.type) targetParts.push(String(option.type));
        if (option.target_file) targetParts.push(String(option.target_file));
        if (option.target_setting) targetParts.push(String(option.target_setting));
        const summary = h('summary', {}, [
          h('div', {}, [
            h('div', { class: 'option-title' }, textOr(option.title || option.id, 'Remediation option')),
            targetParts.length ? h('div', { class: 'option-sub' }, targetParts.join(' | ')) : null,
          ]),
          h('span', { class: 'not-applied' }, textOr(option.diff_label, 'NOT APPLIED')),
        ]);
        const details = h('details', { class: 'option', open: index === 0 }, [summary]);
        const optionBody = h('div', { class: 'option-body' });
        if (option.why) {
          optionBody.appendChild(h('div', { class: 'option-block' }, [h('h3', {}, 'Why'), h('p', {}, String(option.why))]));
        }
        const diffBlock = h('div', { class: 'option-block option-block--diff' }, [h('h3', {}, 'Proposed diff')]);
        if (option.diff_withheld) {
          diffBlock.appendChild(stateBlock('warning', 'Diff withheld', textOr(option.unsafe_reason, 'The diff was withheld because it did not pass the safety check.')));
        } else if (option.diff) {
          diffBlock.appendChild(renderDiff(option.diff));
        } else {
          diffBlock.appendChild(h('p', {}, 'No diff text supplied.'));
        }
        if (option.temp_copy_check && option.temp_copy_check.detail) {
          diffBlock.appendChild(h('p', { class: 'option-sub' }, `Safety check: ${option.temp_copy_check.detail}`));
        }
        optionBody.appendChild(diffBlock);
        optionBody.appendChild(optionListBlock('Risks', option.risks, 'No risks listed.', 'option-block--risks'));
        optionBody.appendChild(optionListBlock('Validation', option.validation_steps, 'No validation steps listed.', 'option-block--validation'));
        optionBody.appendChild(optionListBlock('Rollback', option.rollback_steps, 'No rollback steps listed.', 'option-block--rollback'));
        if (option.if_nothing_done) {
          optionBody.appendChild(h('div', { class: 'option-block' }, [h('h3', {}, 'If nothing is done'), h('p', {}, String(option.if_nothing_done))]));
        }
        optionBody.appendChild(optionListBlock('Impacted components', option.impacted_components, 'No impacted components listed.'));
        optionBody.appendChild(h('div', { class: 'option-block' }, [h('h3', {}, 'Evidence'), evidenceRefs(optionEvidenceIds(option), 'remediation option')]));
        const citations = asArray(option.citations);
        if (citations.length) {
          const citationDetails = h('details', { class: 'option-block' }, [h('summary', { class: 'key key--small' }, `Citations (${citations.length})`)]);
          const list = h('ul', {});
          for (const citation of citations) {
            const claim = textOr(citation && citation.claim, 'Citation');
            const citIds = idList(citation && citation.evidence_ids);
            list.appendChild(h('li', {}, [h('div', {}, claim), citIds.length ? evidenceRefs(citIds, 'citation') : null]));
          }
          citationDetails.appendChild(list);
          optionBody.appendChild(citationDetails);
        }
        details.appendChild(optionBody);
        body.appendChild(details);
      });
    }
    body.appendChild(renderApprovalSection());
  }

  function openFixSheet(trigger, options = {}) {
    if (!state.snapshot) return;
    state.sheetMode = 'fix';
    state.sheetNodeId = null;
    state.currentStep = 3;
    updateStepBar();
    openSheet({
      kicker: options.kicker || 'What to do',
      title: 'Fix and decide',
      body: h('div', { id: 'fix-sheet-body', class: 'sheet-fix' }),
      trigger: trigger || document.activeElement,
    });
    renderFixSheetContent();
    if (state.map) {
      const root = state.mapModel && state.mapModel.nodes.find((node) => node.type === 'root');
      if (root) requestAnimationFrame(() => state.map.focusNode(root.id, { animate: true }));
    }
    setUrlState({ node: null });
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
      if (state.sheetMode === 'fix') renderFixSheetContent();
      return;
    }
    if (decision === 'send_back' && !comment) {
      state.decisionError = 'Send back requires a comment.';
      if (state.sheetMode === 'fix') renderFixSheetContent();
      return;
    }
    state.decisionBusy = true;
    if (state.sheetMode === 'fix') renderFixSheetContent();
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
      if (result && result.replay_note) state.decisionMessage = String(result.replay_note);
      else {
        const parts = ['Decision recorded. Nothing was applied.'];
        if (result && result.rerun) parts.push('The investigation was sent back for another round.');
        state.decisionMessage = parts.join(' ');
      }
      state.lastDecisionKind = decision;
      state.approvalDraft = { reviewer: '', comment: '', packageKey: '' };
      await refreshSelectedJob(state.selectedJobId, state.loadToken, true);
      await loadJobs({ skipAutoSelect: true });
      renderAll();
      if (state.sheetMode === 'fix') renderFixSheetContent();
    } catch (err) {
      state.decisionError = errorMessage(err);
    } finally {
      state.decisionBusy = false;
      if (state.sheetMode === 'fix') renderFixSheetContent();
    }
  }

  function bindTilt(card) {
    if (!card) return;
    card.addEventListener('pointermove', (event) => {
      if (prefersReduced()) return;
      const rect = card.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width - 0.5;
      const y = (event.clientY - rect.top) / rect.height - 0.5;
      const rotateX = (-y * 4).toFixed(2);
      const rotateY = (x * 5).toFixed(2);
      card.style.transform = `perspective(1200px) rotateX(${rotateX}deg) rotateY(${rotateY}deg)`;
    });
    card.addEventListener('pointerleave', () => {
      card.style.transform = '';
    });
  }

  function cacheDom() {
    const map = {
      appShell: 'app-shell',
      incidentRail: 'incident-rail',
      railToggle: 'rail-toggle',
      railBody: 'rail-body',
      refreshBtn: 'refresh-btn',
      jobsState: 'jobs-state',
      jobsList: 'jobs-list',
      signalsState: 'signals-state',
      signalsList: 'signals-list',
      signalsRefreshBtn: 'signals-refresh-btn',
      samplesDetails: 'samples-details',
      samplesSummary: 'samples-summary',
      samplesList: 'samples-list',
      signalPreview: 'signal-preview',
      pasteDetails: 'paste-details',
      pasteInput: 'paste-input',
      startPasteBtn: 'start-paste-btn',
      pasteError: 'paste-error',
      topCaseNumber: 'top-case-number',
      stepBack: 'step-back',
      stepNext: 'step-next',
      exploreToggle: 'explore-toggle',
      calmToggle: 'calm-toggle',
      mapFx: 'map-fx',
      topReplay: 'top-replay',
      apiStatus: 'api-status',
      mapStage: 'map-stage',
      stageState: 'stage-state',
      incidentMap: 'incident-map',
      verdictCard: 'verdict-card',
      verdictBody: 'verdict-body',
      replayBtn: 'replay-btn',
      timelineRange: 'timeline-range',
      timelineTicks: 'timeline-ticks',
      timelineLabel: 'timeline-label',
      sideSheet: 'side-sheet',
      sheetKicker: 'sheet-kicker',
      sheetTitle: 'sheet-title',
      sheetClose: 'sheet-close',
      sheetBody: 'sheet-body',
    };
    for (const [key, id] of Object.entries(map)) dom[key] = byId(id);
    dom.stepButtons = [...document.querySelectorAll('.step-button')];
    dom.railToggleLabel = dom.railToggle ? dom.railToggle.querySelector('.rail-toggle-label') : null;
  }

  const MAGNET_SELECTOR = '.key, .step-button, .explore-toggle, .verdict-change';

  function resetMagnets() {
    if (state.magnetEl) {
      state.magnetEl.style.translate = '';
      state.magnetEl = null;
    }
  }

  function handleMagnetMove(event) {
    if (state.calm || prefersReduced()) {
      resetMagnets();
      return;
    }
    const target = event.target instanceof Element ? event.target.closest(MAGNET_SELECTOR) : null;
    if (state.magnetEl && state.magnetEl !== target) {
      state.magnetEl.style.translate = '';
      state.magnetEl = null;
    }
    if (!target || target.disabled) return;
    const rect = target.getBoundingClientRect();
    const dx = Math.max(-3, Math.min(3, (event.clientX - (rect.left + rect.width / 2)) * 0.07));
    const dy = Math.max(-3, Math.min(3, (event.clientY - (rect.top + rect.height / 2)) * 0.07));
    target.style.translate = `${dx.toFixed(2)}px ${dy.toFixed(2)}px`;
    state.magnetEl = target;
  }

  function handleMagnetOut(event) {
    const target = event.target instanceof Element ? event.target.closest(MAGNET_SELECTOR) : null;
    if (!target) return;
    if (!event.relatedTarget || !target.contains(event.relatedTarget)) {
      target.style.translate = '';
      if (state.magnetEl === target) state.magnetEl = null;
    }
  }

  function computeMapSafeRect() {
    if (!dom.mapStage) return { left: 0, top: 0, width: 1, height: 1 };
    const rect = dom.mapStage.getBoundingClientRect();
    const pad = 13;
    let rightLimit = rect.width - pad;
    if (dom.verdictCard && !dom.verdictCard.hidden) {
      const cardRect = dom.verdictCard.getBoundingClientRect();
      const cardLeft = cardRect.left - rect.left;
      rightLimit = Math.max(pad + 120, Math.min(rect.width - pad, cardLeft - pad));
    }
    return {
      left: pad,
      top: pad,
      width: Math.max(120, rightLimit - pad),
      height: Math.max(120, rect.height - pad * 2),
    };
  }

  function init() {
    cacheDom();
    if (window.IncidentMap) {
      state.map = new window.IncidentMap.IncidentMap({
        svg: dom.incidentMap,
        stage: dom.mapStage,
        onNodeSelect: handleNodeSelect,
        getSafeRect: computeMapSafeRect,
      });
      window.__incidentMap = state.map;
    }
    if (dom.railToggle) {
      dom.railToggle.addEventListener('click', () => {
        state.railCollapsed = !state.railCollapsed;
        dom.appShell.classList.toggle('rail-collapsed', state.railCollapsed);
        dom.incidentRail.dataset.collapsed = state.railCollapsed ? 'true' : 'false';
        dom.railToggle.setAttribute('aria-expanded', state.railCollapsed ? 'false' : 'true');
        if (dom.railToggleLabel) dom.railToggleLabel.textContent = state.railCollapsed ? 'Expand' : 'Collapse';
        if (state.map) requestAnimationFrame(() => state.map.fitVisible({ animate: true }));
      });
    }
    if (dom.refreshBtn) dom.refreshBtn.addEventListener('click', refreshInbox);
    if (dom.signalsRefreshBtn) {
      dom.signalsRefreshBtn.addEventListener('click', () => {
        loadSignals();
      });
    }
    if (state.signalsTimer) window.clearInterval(state.signalsTimer);
    state.signalsTimer = window.setInterval(() => {
      if (!document.hidden && !state.signalsLoading) loadSignals();
    }, 10000);
    if (dom.startPasteBtn) dom.startPasteBtn.addEventListener('click', startFromPaste);
    if (dom.exploreToggle) dom.exploreToggle.addEventListener('click', handleExploreToggle);
    if (dom.calmToggle) {
      dom.calmToggle.addEventListener('click', () => {
        state.calm = !state.calm;
        dom.calmToggle.setAttribute('aria-pressed', state.calm ? 'true' : 'false');
        document.body.classList.toggle('calm-mode', state.calm);
        if (state.calm) resetMagnets();
        if (state.map) state.map.setCalm(state.calm);
      });
    }
    if (dom.stepButtons) {
      dom.stepButtons.forEach((button) => {
        button.addEventListener('click', () => goToStep(Number(button.dataset.step)));
      });
    }
    if (dom.stepBack) dom.stepBack.addEventListener('click', () => goToStep(state.currentStep - 1));
    if (dom.stepNext) dom.stepNext.addEventListener('click', () => goToStep(state.currentStep + 1));
    if (dom.replayBtn) dom.replayBtn.addEventListener('click', togglePlayback);
    if (dom.timelineRange) {
      dom.timelineRange.addEventListener('input', () => {
        stopPlayback();
        setTraceIndex(Number(dom.timelineRange.value), { animate: true });
      });
    }
    if (dom.sheetClose) dom.sheetClose.addEventListener('click', () => closeSheet({ restoreFocus: true }));
    if (dom.sideSheet) {
      dom.sideSheet.inert = true;
      dom.sideSheet.setAttribute('aria-hidden', 'true');
    }
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && dom.sideSheet && !dom.sideSheet.hidden) {
        event.preventDefault();
        closeSheet({ restoreFocus: true });
      }
    });
    document.addEventListener('pointermove', handleMagnetMove);
    document.addEventListener('pointerout', handleMagnetOut);
    bindTilt(dom.verdictCard);
    window.addEventListener('beforeunload', () => {
      closeEvents();
      stopPlayback();
      if (state.signalsTimer) window.clearInterval(state.signalsTimer);
    });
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

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
