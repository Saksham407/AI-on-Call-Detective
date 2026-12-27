'use strict';

(() => {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const state = {
    payload: null,
    previousActiveFault: null,
    faultSignature: '',
    faultButtons: new Map(),
    pendingFault: null,
    localBusy: false,
    lastErrorKey: '',
    pollTimer: null,
    healTimer: null,
    pipelineBuilt: false,
  };
  const dom = {};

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
    const node = document.createElementNS(SVG_NS, tag);
    applyAttrs(node, attrs);
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function plain(value, fallback = 'Not reported') {
    if (value === null || value === undefined || value === '') return fallback;
    return String(value);
  }

  function formatDuration(ms) {
    const seconds = Math.max(0, Math.round(Number(ms || 0) / 1000));
    if (seconds < 60) return `${seconds}s`;
    return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, '0')}s`;
  }

  function wrapSvgText(text, maxChars = 14) {
    const words = String(text || '').trim().split(/\s+/).filter(Boolean);
    const lines = [];
    let line = '';
    for (let word of words) {
      while (word.length > maxChars) {
        if (line) {
          lines.push(line);
          line = '';
        }
        lines.push(word.slice(0, maxChars));
        word = word.slice(maxChars);
      }
      if (!word) continue;
      const next = line ? `${line} ${word}` : word;
      if (next.length <= maxChars) line = next;
      else {
        if (line) lines.push(line);
        line = word;
      }
    }
    if (line) lines.push(line);
    return lines.length ? lines : [''];
  }

  function appendWrappedText(parent, lines, className, startY, lineHeight = 14) {
    const text = svgEl('text', {
      class: className,
      x: '0',
      y: String(startY),
      'text-anchor': 'middle',
    });
    lines.forEach((line, index) => {
      text.appendChild(
        svgEl('tspan', { x: '0', dy: index === 0 ? '0' : String(lineHeight) }, index < lines.length - 1 ? `${line} ` : line)
      );
    });
    parent.appendChild(text);
    return text;
  }

  function faultLabel(name) {
    if (!name) return 'Fault';
    const text = String(name).replace(/_/g, ' ').trim();
    return text ? text[0].toUpperCase() + text.slice(1) : 'Fault';
  }

  function faultNode(name) {
    const payload = state.payload;
    if (!payload || !name) return null;
    for (const group of payload.fault_groups || []) {
      for (const fault of group.faults || []) {
        if (fault.name === name) return fault.node || null;
      }
    }
    return null;
  }

  function buildPipeline(payload) {
    const svg = dom.pipelineMap;
    if (!svg) return;
    svg.replaceChildren();
    const nodes = payload.pipeline_nodes || [];
    const edges = payload.pipeline_edges || [];
    if (!nodes.length) return;
    const width = 760;
    const height = 210;
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    const positions = new Map();
    const gap = 126;
    const startX = 64;
    const centerY = 88;
    nodes.forEach((node, index) => {
      positions.set(node.id, { x: startX + index * gap, y: centerY });
    });
    const edgesGroup = svgEl('g', { class: 'pipeline-edges' });
    for (const edge of edges) {
      const from = positions.get(edge.from);
      const to = positions.get(edge.to);
      if (!from || !to) continue;
      const startXEdge = from.x + 36;
      const endXEdge = to.x - 36;
      const midX = (startXEdge + endXEdge) / 2;
      const path = svgEl('path', {
        class: 'pipeline-edge',
        d: `M ${startXEdge.toFixed(1)} ${from.y.toFixed(1)} C ${midX.toFixed(1)} ${from.y.toFixed(1)}, ${midX.toFixed(1)} ${to.y.toFixed(1)}, ${endXEdge.toFixed(1)} ${to.y.toFixed(1)}`,
        dataset: { edgeId: `${edge.from}:${edge.to}`, from: edge.from, to: edge.to },
      });
      edgesGroup.appendChild(path);
    }
    svg.appendChild(edgesGroup);
    const nodesGroup = svgEl('g', { class: 'pipeline-nodes' });
    for (const node of nodes) {
      const pos = positions.get(node.id);
      if (!pos) continue;
      const group = svgEl('g', {
        class: 'pipeline-node',
        transform: `translate(${pos.x} ${pos.y})`,
        dataset: { nodeId: node.id },
      });
      group.appendChild(svgEl('title', {}, `${node.label} - ${node.detail}`));
      group.appendChild(svgEl('circle', { class: 'pipeline-node-glow', r: '44' }));
      group.appendChild(svgEl('circle', { class: 'pipeline-node-ring', r: '38' }));
      group.appendChild(svgEl('circle', { class: 'pipeline-node-body', r: '32' }));
      group.appendChild(svgEl('text', { class: 'pipeline-node-status', x: '0', y: '-48', 'text-anchor': 'middle' }, 'Broken'));
      const labelLines = wrapSvgText(node.label, 14);
      const detailLines = wrapSvgText(node.detail, 14);
      const labelStart = 52;
      const labelBottom = labelStart + (labelLines.length - 1) * 14;
      appendWrappedText(group, labelLines, 'pipeline-node-label', labelStart, 14);
      appendWrappedText(group, detailLines, 'pipeline-node-detail', labelBottom + 20, 14);
      nodesGroup.appendChild(group);
    }
    svg.appendChild(nodesGroup);
  }

  function setPipelineHighlight(payload) {
    const svg = dom.pipelineMap;
    if (!svg) return;
    const activeFault = payload.active_fault;
    const targetNode = faultNode(activeFault);
    const job = payload.job || {};
    const busy = Boolean(job.busy || state.localBusy);
    const resetting = busy && job.action === 'reset';
    for (const node of svg.querySelectorAll('.pipeline-node')) {
      const isBroken = Boolean(targetNode && node.dataset.nodeId === targetNode && !resetting);
      node.classList.toggle('pipeline-node--broken', isBroken);
      node.classList.remove('pipeline-node--healed');
    }
    for (const edge of svg.querySelectorAll('.pipeline-edge')) {
      const connected = Boolean(
        targetNode && (edge.dataset.from === targetNode || edge.dataset.to === targetNode)
      );
      edge.classList.toggle('is-active', Boolean(connected && targetNode && !resetting));
      edge.classList.remove('is-healing');
    }
    if (resetting) {
      for (const edge of svg.querySelectorAll('.pipeline-edge')) edge.classList.add('is-healing');
    }
    if (state.previousActiveFault && !activeFault && !busy) {
      if (state.healTimer) window.clearTimeout(state.healTimer);
      for (const node of svg.querySelectorAll('.pipeline-node')) {
        node.classList.add('pipeline-node--healed');
      }
      state.healTimer = window.setTimeout(() => {
        if (!dom.pipelineMap) return;
        for (const node of dom.pipelineMap.querySelectorAll('.pipeline-node')) {
          node.classList.remove('pipeline-node--healed');
        }
      }, 950);
    }
    state.previousActiveFault = activeFault || null;
  }

  function renderPipelineCaption(payload) {
    const job = payload.job || {};
    const busy = Boolean(job.busy || state.localBusy);
    const activeFault = payload.active_fault;
    const targetNode = faultNode(activeFault);
    const node = targetNode
      ? (payload.pipeline_nodes || []).find((item) => item.id === targetNode)
      : null;
    const nodeLabel = node ? node.label : 'pipeline stage';
    if (busy && job.action === 'inject') {
      dom.pipelineCaption.textContent = `Injecting simulated fault ${faultLabel(job.fault)}: lighting up ${nodeLabel} as the broken stage.`;
    } else if (busy && job.action === 'reset') {
      dom.pipelineCaption.textContent = 'Resetting the baseline: healing the pipeline stages.';
    } else if (activeFault) {
      dom.pipelineCaption.textContent = `Simulated fault active: ${faultLabel(activeFault)} breaks ${nodeLabel}.`;
    } else {
      dom.pipelineCaption.textContent = 'Pipeline connected and healthy at every stage shown.';
    }
  }

  function renderPipelineState(payload) {
    const job = payload.job || {};
    const health = payload.health || {};
    const busy = Boolean(job.busy || state.localBusy);
    const activeFault = payload.active_fault;
    let label = 'Unknown';
    let kind = '';
    if (busy) {
      label = job.action === 'reset' ? 'Resetting' : 'Injecting';
      kind = 'state-pill--running';
    } else if (activeFault) {
      label = 'Fault active';
      kind = 'state-pill--broken';
    } else if (health.status === 'succeeded') {
      label = 'Healthy';
      kind = 'state-pill--ok';
    } else if (health.status === 'failed') {
      label = 'Pipeline failed';
      kind = 'state-pill--broken';
    } else {
      label = 'No status yet';
    }
    dom.pipelineState.className = `state-pill${kind ? ` ${kind}` : ''}`;
    dom.pipelineState.textContent = label;
  }

  function renderHealth(payload) {
    const health = payload.health || {};
    const job = payload.job || {};
    const busy = Boolean(job.busy || state.localBusy);
    const checks = health.checks && typeof health.checks === 'object' ? health.checks : {};
    const checkText = Object.keys(checks).length
      ? Object.entries(checks)
          .map(([name, value]) => `${String(name).replace(/_/g, ' ')}: ${value ? 'passed' : 'failed'}`)
          .join('; ')
      : 'No checks reported';
    const statusText = busy
      ? (job.action === 'reset' ? 'resetting' : 'injecting')
      : plain(health.status, 'No status yet');
    const items = [
      { term: 'Pipeline status', value: statusText },
      { term: 'Signals emitted', value: plain(health.signals_emitted, 'Not reported'), mono: true },
      { term: 'Checks', value: checkText },
      { term: 'Last updated', value: plain(health.updated_at, 'Not reported'), mono: true },
    ];
    dom.healthGrid.replaceChildren(
      ...items.map((item) =>
        h('div', { class: 'health-item' }, [
          h('div', { class: 'health-term' }, item.term),
          h('div', { class: `health-value${item.mono ? ' health-value--mono' : ''}` }, item.value),
        ])
      )
    );
    dom.healthUpdated.textContent = health.updated_at ? `Updated ${health.updated_at}` : '';
  }

  function renderProgress(payload) {
    const job = payload.job || {};
    const busy = Boolean(job.busy || state.localBusy);
    dom.progressPhase.textContent = plain(job.phase, 'Ready.');
    dom.progressIndicator.className = 'progress-dot';
    if (busy) dom.progressIndicator.classList.add('progress-dot--busy');
    else if (job.success === true) dom.progressIndicator.classList.add('progress-dot--ok');
    else if (job.error) dom.progressIndicator.classList.add('progress-dot--error');
    dom.progressElapsed.textContent = busy
      ? `Elapsed ${formatDuration((job.elapsed_ms || 0) + 0)}`
      : job.elapsed_ms ? `Took ${formatDuration(job.elapsed_ms)}` : '';
  }

  function renderError(payload) {
    const job = payload.job || {};
    if (!job.error) {
      dom.errorBox.hidden = true;
      state.lastErrorKey = '';
      return;
    }
    const key = `${job.started_at || ''}:${job.error}`;
    dom.errorBox.hidden = false;
    dom.errorMessage.textContent = job.error;
    dom.errorOutput.textContent = job.details || 'No command output was returned.';
    if (key !== state.lastErrorKey) {
      state.lastErrorKey = key;
      dom.errorDetails.open = false;
    }
  }

  function renderSignal(payload) {
    const signal = payload.latest_signal;
    const consoleUrl = payload.console_url || '#';
    dom.consoleLink.href = consoleUrl;
    if (signal) {
      const name = plain(signal.name, 'New signal');
      const time = signal.timestamp ? ` at ${signal.timestamp}` : '';
      dom.signalName.textContent = `${name}${time}`;
      dom.consoleLink.textContent = 'Open new signal in console';
    } else {
      dom.signalName.textContent = 'No new signal yet.';
      dom.consoleLink.textContent = 'Open console';
    }
  }

  function isBusy() {
    return Boolean((state.payload && state.payload.job && state.payload.job.busy) || state.localBusy);
  }

  function updateDisabled() {
    const busy = isBusy();
    if (dom.resetBtn) dom.resetBtn.disabled = busy;
    for (const button of state.faultButtons.values()) button.disabled = busy;
    if (dom.confirmInject) dom.confirmInject.disabled = busy;
  }

  function renderFaults(payload) {
    const groups = payload.fault_groups || [];
    const signature = JSON.stringify(groups.map((group) => [group.failure_class, group.faults.map((fault) => fault.name)]));
    if (signature !== state.faultSignature) {
      state.faultSignature = signature;
      state.faultButtons = new Map();
      const list = dom.faultsList;
      list.replaceChildren();
      for (const group of groups) {
        const groupNode = h('section', { class: 'fault-group' }, [
          h('h3', { class: 'fault-group-title' }, group.label),
        ]);
        for (const fault of group.faults || []) {
          const button = h('button', {
            type: 'button',
            class: 'key key--small key--danger fault-button',
            dataset: { fault: fault.name },
          }, 'Inject');
          button.addEventListener('click', () => openConfirm(fault));
          state.faultButtons.set(fault.name, button);
          groupNode.appendChild(
            h('div', { class: 'fault-row' }, [
              h('div', { class: 'fault-label-wrap' }, [
                h('span', { class: 'fault-label' }, fault.label),
                fault.simulated ? h('span', { class: 'simulated-badge' }, 'Simulated') : null,
              ]),
              button,
            ])
          );
        }
        list.appendChild(groupNode);
      }
      if (!groups.length) {
        list.appendChild(
          h('div', { class: 'health-item' }, [
            h('div', { class: 'health-term' }, 'Faults unavailable'),
            h('div', { class: 'health-value' }, 'No fault definitions could be read from the workspace.'),
          ])
        );
      }
    }
    updateDisabled();
  }

  function openConfirm(fault) {
    if (isBusy()) return;
    state.pendingFault = fault;
    dom.confirmTitle.textContent = `Inject simulated fault: ${fault.label}?`;
    dom.confirmText.textContent = `This injects the simulated "${fault.label}" fault under ${fault.failure_class ? fault.failure_class.replace(/_/g, ' ') : 'its failure class'}. It resets the baseline first, breaks the pipeline on purpose, rebuilds services and waits for the pipeline to settle.`;
    dom.confirmInject.disabled = false;
    if (typeof dom.confirmDialog.showModal === 'function') dom.confirmDialog.showModal();
    else dom.confirmDialog.setAttribute('open', '');
    if (dom.confirmCancel) dom.confirmCancel.focus();
  }

  function closeConfirm() {
    state.pendingFault = null;
    if (typeof dom.confirmDialog.close === 'function') dom.confirmDialog.close();
    else dom.confirmDialog.removeAttribute('open');
  }

  async function postJson(path, payload) {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await response.json().catch(() => null) : null;
    if (!response.ok) {
      const detail = data && (data.error || data.detail) ? String(data.error || data.detail) : `Request failed with ${response.status}`;
      throw new Error(detail);
    }
    return data;
  }

  function showClientError(message, details) {
    dom.errorBox.hidden = false;
    dom.errorMessage.textContent = message;
    dom.errorOutput.textContent = details || message;
    dom.errorDetails.open = false;
  }

  async function confirmInject() {
    if (!state.pendingFault || isBusy()) return;
    const fault = state.pendingFault;
    state.localBusy = true;
    updateDisabled();
    dom.confirmInject.disabled = true;
    try {
      await postJson('/api/panel/inject', { fault: fault.name });
      closeConfirm();
      await refresh();
    } catch (err) {
      showClientError('Could not start the injection.', err && err.message ? err.message : String(err));
      closeConfirm();
    } finally {
      state.localBusy = false;
      updateDisabled();
    }
  }

  async function resetBaseline() {
    if (isBusy()) return;
    state.localBusy = true;
    updateDisabled();
    try {
      await postJson('/api/panel/reset', {});
      await refresh();
    } catch (err) {
      showClientError('Could not start the reset.', err && err.message ? err.message : String(err));
    } finally {
      state.localBusy = false;
      updateDisabled();
    }
  }

  function render(payload) {
    if (!payload) return;
    state.payload = payload;
    if (!state.pipelineBuilt && dom.pipelineMap && (payload.pipeline_nodes || []).length) {
      buildPipeline(payload);
      state.pipelineBuilt = true;
    }
    renderPipelineState(payload);
    renderPipelineCaption(payload);
    renderHealth(payload);
    renderProgress(payload);
    renderError(payload);
    renderSignal(payload);
    renderFaults(payload);
    setPipelineHighlight(payload);
  }

  async function refresh() {
    try {
      const response = await fetch('/api/panel/state', { headers: { Accept: 'application/json' }, cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data && data.error ? data.error : `Request failed with ${response.status}`);
      render(data);
    } catch (err) {
      showClientError('Could not load the test lab state.', err && err.message ? err.message : String(err));
    }
  }

  function cacheDom() {
    const map = {
      pipelineMap: 'pipeline-map',
      pipelineState: 'pipeline-state',
      pipelineCaption: 'pipeline-caption',
      healthGrid: 'health-grid',
      healthUpdated: 'health-updated',
      progressIndicator: 'progress-indicator',
      progressPhase: 'progress-phase',
      progressElapsed: 'progress-elapsed',
      errorBox: 'error-box',
      errorMessage: 'error-message',
      errorDetails: 'error-details',
      errorOutput: 'error-output',
      signalName: 'signal-name',
      consoleLink: 'console-link',
      faultsList: 'faults-list',
      resetBtn: 'reset-btn',
      confirmDialog: 'confirm-dialog',
      confirmTitle: 'confirm-title',
      confirmText: 'confirm-text',
      confirmClose: 'confirm-close',
      confirmCancel: 'confirm-cancel',
      confirmInject: 'confirm-inject',
    };
    for (const [key, id] of Object.entries(map)) dom[key] = byId(id);
  }

  function init() {
    cacheDom();
    if (dom.resetBtn) dom.resetBtn.addEventListener('click', resetBaseline);
    if (dom.confirmInject) dom.confirmInject.addEventListener('click', confirmInject);
    if (dom.confirmCancel) dom.confirmCancel.addEventListener('click', closeConfirm);
    if (dom.confirmClose) dom.confirmClose.addEventListener('click', closeConfirm);
    if (dom.confirmDialog) {
      dom.confirmDialog.addEventListener('click', (event) => {
        if (event.target === dom.confirmDialog) closeConfirm();
      });
      dom.confirmDialog.addEventListener('close', () => {
        state.pendingFault = null;
      });
    }
    refresh();
    state.pollTimer = window.setInterval(() => {
      if (!document.hidden) refresh();
    }, 1000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) refresh();
    });
    window.addEventListener('beforeunload', () => {
      if (state.pollTimer) window.clearInterval(state.pollTimer);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
