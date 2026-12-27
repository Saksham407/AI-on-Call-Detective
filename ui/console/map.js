'use strict';

(() => {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const SIZES = { symptom: 89, root: 89, cause: 70, evidence: 55 };
  const COLUMNS = { symptom: 0, cause: 1, evidence: 2, root: 3 };
  const COL_X = [0, 195, 390, 585];
  const CAUSE_PITCH = 200;
  const EVIDENCE_PITCH = 180;
  const EVIDENCE_START = 150;
  const CAUSE_PRIORITY = { supported: 0, unknown: 1, refuted: 2 };

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === 'text') {
          node.textContent = String(value);
        } else if (key === 'dataset') {
          for (const [dk, dv] of Object.entries(value)) node.dataset[dk] = String(dv);
        } else if (key === 'aria') {
          for (const [ak, av] of Object.entries(value)) {
            if (av !== null && av !== undefined && av !== false) {
              node.setAttribute(`aria-${ak}`, String(av));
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
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function nodeDiameter(node) {
    if (node.type === 'evidence') return SIZES.evidence;
    if (node.type === 'cause') return SIZES.cause;
    return SIZES.symptom;
  }

  function computeLayout(nodes, edges) {
    const causes = nodes
      .filter((node) => node.type === 'cause')
      .slice()
      .sort((a, b) => {
        const pa = CAUSE_PRIORITY[a.kind] === undefined ? 1 : CAUSE_PRIORITY[a.kind];
        const pb = CAUSE_PRIORITY[b.kind] === undefined ? 1 : CAUSE_PRIORITY[b.kind];
        if (pa !== pb) return pa - pb;
        return (a.order || 0) - (b.order || 0);
      });
    const evidence = nodes.filter((node) => node.type === 'evidence');
    const placed = new Map();

    function place(node, x, y) {
      const d = nodeDiameter(node);
      placed.set(node.id, Object.assign({}, node, { x, y, r: d / 2, d }));
    }

    for (const node of nodes) {
      if (node.type === 'symptom' || node.type === 'root') {
        place(node, COL_X[COLUMNS[node.type]], 0);
      }
    }
    causes.forEach((node, index) => {
      let y = 0;
      if (index > 0) {
        const sign = index % 2 === 1 ? 1 : -1;
        const distance = Math.ceil(index / 2);
        y = sign * distance * CAUSE_PITCH;
      }
      place(node, COL_X[1], y);
    });
    evidence.forEach((node, index) => {
      const sign = index % 2 === 0 ? 1 : -1;
      const distance = Math.floor(index / 2);
      const y = sign * (EVIDENCE_START + distance * EVIDENCE_PITCH);
      place(node, COL_X[2], y);
    });
    const placedNodes = nodes.map((node) => placed.get(node.id)).filter(Boolean);
    const placedEdges = (edges || [])
      .map((edge) => {
        const from = placed.get(edge.from);
        const to = placed.get(edge.to);
        return from && to ? Object.assign({}, edge, { fromNode: from, toNode: to }) : null;
      })
      .filter(Boolean);
    return { nodes: placedNodes, edges: placedEdges, byId: placed };
  }

  function nodesBBox(nodes) {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const node of nodes) {
      minX = Math.min(minX, node.x - node.r - 100);
      maxX = Math.max(maxX, node.x + node.r + 100);
      minY = Math.min(minY, node.y - node.r - 55);
      maxY = Math.max(maxY, node.y + node.r + 105);
    }
    if (!Number.isFinite(minX)) return { minX: -100, minY: -100, maxX: 100, maxY: 100 };
    return { minX, minY, maxX, maxY };
  }

  function wrapHeadline(text, maxChars = 24, maxLines = 3) {
    const words = String(text || '').trim().split(/\s+/).filter(Boolean);
    const lines = [];
    let line = '';
    for (const word of words) {
      if (!line) {
        line = word;
        continue;
      }
      const next = `${line} ${word}`;
      if (next.length <= maxChars) {
        line = next;
      } else {
        lines.push(line);
        line = word;
        if (lines.length >= maxLines) break;
      }
    }
    if (line && lines.length < maxLines) lines.push(line);
    if (!lines.length) return ['Detail not recorded in this diagnosis.'];
    return lines;
  }

  function edgePath(from, to) {
    const forward = to.x >= from.x;
    const startX = forward ? from.x + from.r * 0.92 : from.x - from.r * 0.92;
    const endX = forward ? to.x - to.r * 0.92 : to.x + to.r * 0.92;
    const startY = from.y;
    const endY = to.y;
    const midX = (startX + endX) / 2;
    return `M ${startX.toFixed(2)} ${startY.toFixed(2)} C ${midX.toFixed(2)} ${startY.toFixed(2)}, ${midX.toFixed(2)} ${endY.toFixed(2)}, ${endX.toFixed(2)} ${endY.toFixed(2)}`;
  }

  function easeOutCubic(t) {
    return 1 - Math.pow(1 - t, 3);
  }

  class IncidentMap {
    constructor({ svg, stage, onNodeSelect, getSafeRect }) {
      this.svg = svg;
      this.stage = stage;
      this.onNodeSelect = onNodeSelect || (() => {});
      this.getSafeRect = getSafeRect || null;
      this.model = null;
      this.layout = null;
      this.nodeEls = new Map();
      this.edgeEls = new Map();
      this.nodeState = new Map();
      this.edgeState = new Map();
      this.edgeTargets = new Map();
      this.explore = false;
      this.traceIndex = Infinity;
      this.evalIndex = Infinity;
      this.viewBox = { x: 0, y: 0, w: 1000, h: 600 };
      this.cameraRaf = 0;
      this.selectedId = null;
      this.resizeObserver = null;
      if (typeof ResizeObserver !== 'undefined') {
        this.resizeObserver = new ResizeObserver(() => {
          if (this.model) this.fitVisible({ animate: false });
        });
        this.resizeObserver.observe(this.stage);
      }
    }

    prefersReduced() {
      return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    }

    stageSize() {
      const rect = this.stage.getBoundingClientRect();
      return { width: Math.max(1, rect.width), height: Math.max(1, rect.height) };
    }

    setData(model, options = {}) {
      this.model = model;
      this.layout = computeLayout(model.nodes || [], model.edges || []);
      this.traceIndex = options.traceIndex === undefined ? Infinity : options.traceIndex;
      this.evalIndex = model.evalIndex === undefined ? Infinity : model.evalIndex;
      this.explore = Boolean(options.explore);
      this.selectedId = null;
      this.defaultIds = new Set();
      for (const node of model.nodes || []) {
        if (node.type === 'symptom' || node.type === 'root') this.defaultIds.add(node.id);
      }
      const supported = (model.nodes || []).filter(
        (node) => node.type === 'cause' && node.kind === 'supported'
      );
      for (const node of supported.slice(0, 5)) this.defaultIds.add(node.id);
      this.build();
      this.applyVisibility({ animate: false, force: true });
      this.fitVisible({ animate: false });
    }

    build() {
      this.svg.replaceChildren();
      this.nodeEls.clear();
      this.edgeEls.clear();
      this.nodeState.clear();
      this.edgeState.clear();
      this.edgeTargets.clear();
      const world = svgEl('g', { class: 'map-world' });
      const edgesLayer = svgEl('g', { class: 'map-edges' });
      const nodesLayer = svgEl('g', { class: 'map-nodes' });
      const pulseLayer = svgEl('g', { class: 'map-pulse-layer' });
      world.appendChild(edgesLayer);
      world.appendChild(nodesLayer);
      world.appendChild(pulseLayer);
      this.svg.appendChild(world);
      this.world = world;
      this.edgesLayer = edgesLayer;
      this.nodesLayer = nodesLayer;
      this.pulseLayer = pulseLayer;

      for (const edge of this.layout.edges) {
        const status = edge.status || 'neutral';
        const path = svgEl('path', {
          class: `map-edge map-edge--${edge.kind || 'trail'} map-edge--${status}`,
          d: edgePath(edge.fromNode, edge.toNode),
          pathLength: '1',
          'data-edge-id': edge.id,
        });
        path.style.strokeDasharray = '1';
        path.style.strokeDashoffset = '1';
        path.style.visibility = 'hidden';
        path.style.opacity = '0';
        this.edgesLayer.appendChild(path);
        this.edgeEls.set(edge.id, path);
        this.edgeState.set(edge.id, { shown: false });
        this.edgeTargets.set(edge.id, edge);
      }

      for (const node of this.layout.nodes) {
        const outer = svgEl('g', {
          class: `map-node map-node--${node.type} map-node--${node.kind || 'neutral'}`,
          transform: `translate(${node.x.toFixed(2)} ${node.y.toFixed(2)})`,
          role: 'button',
          tabindex: '0',
          'aria-label': `${node.ariaLabel || node.label || node.type}`,
          dataset: { nodeId: node.id },
        });
        const inner = svgEl('g', { class: 'map-node-inner' });
        inner.appendChild(svgEl('circle', { class: 'map-node-glow', r: String(node.r + 13) }));
        inner.appendChild(svgEl('circle', { class: 'map-node-body', r: String(node.r) }));
        inner.appendChild(
          svgEl('circle', { class: 'map-node-focus-ring', r: String(node.r + 8) })
        );
        inner.appendChild(
          svgEl(
            'text',
            {
              class: 'map-node-caption',
              x: '0',
              y: String(-(node.r + 13)),
              'text-anchor': 'middle',
            },
            node.caption || ''
          )
        );
        const headline = svgEl('text', {
          class: 'map-node-label map-node-headline',
          x: '0',
          y: String(node.r + 21),
          'text-anchor': 'middle',
        });
        const lines = wrapHeadline(node.headline || node.label || 'Detail not recorded in this diagnosis.', 23, 3);
        lines.forEach((line, index) => {
          headline.appendChild(
            svgEl('tspan', { x: '0', dy: index === 0 ? '0' : '18' }, index < lines.length - 1 ? `${line} ` : line)
          );
        });
        inner.appendChild(headline);
        const count = Number.isFinite(node.evidenceCount) ? node.evidenceCount : 0;
        const badge = svgEl('g', {
          class: 'map-node-count',
          transform: `translate(${(node.r * 0.72).toFixed(2)} ${(-node.r * 0.72).toFixed(2)})`,
          'aria-hidden': 'true',
        });
        badge.appendChild(svgEl('circle', { r: '10' }));
        badge.appendChild(
          svgEl('text', { x: '0', y: '4', 'text-anchor': 'middle' }, String(count))
        );
        inner.appendChild(badge);
        outer.appendChild(svgEl('title', {}, node.ariaLabel || node.label || node.type));
        outer.appendChild(inner);
        outer.addEventListener('click', () => this.activateNode(node.id));
        outer.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
            event.preventDefault();
            this.activateNode(node.id);
          }
        });
        this.nodesLayer.appendChild(outer);
        this.nodeEls.set(node.id, { outer, inner });
        this.nodeState.set(node.id, { shown: false, scale: 1, opacity: 1 });
      }
    }

    activateNode(nodeId) {
      const node = this.layout && this.layout.byId.get(nodeId);
      if (!node) return;
      if (!this.isNodeVisible(node)) return;
      this.selectNode(nodeId);
      this.onNodeSelect(node);
    }

    selectNode(nodeId) {
      this.selectedId = nodeId;
      for (const [id, els] of this.nodeEls.entries()) {
        els.outer.classList.toggle('is-selected', id === nodeId);
      }
    }

    clearSelection() {
      this.selectedId = null;
      for (const els of this.nodeEls.values()) {
        els.outer.classList.remove('is-selected');
      }
    }

    isDefaultVisible(node) {
      return this.defaultIds ? this.defaultIds.has(node.id) : false;
    }

    isNodeVisible(node) {
      const allowed = this.explore || this.isDefaultVisible(node);
      if (!allowed) return false;
      return (node.arrivalIndex === undefined ? 0 : node.arrivalIndex) <= this.traceIndex;
    }

    targetFor(node) {
      const show = this.isNodeVisible(node);
      const evaluated = this.traceIndex >= this.evalIndex;
      const refuted = evaluated && node.type === 'cause' && node.kind === 'refuted';
      const supported = evaluated && node.type === 'cause' && node.kind === 'supported';
      let scale = 1;
      let opacity = 1;
      if (!show) {
        scale = 0.78;
        opacity = 0;
      } else if (refuted) {
        scale = 0.78;
        opacity = 0.55;
      } else if (supported) {
        scale = 1.06;
      }
      return { show, scale, opacity, refuted, supported };
    }

    applyVisibility({ animate = false, force = false } = {}) {
      if (!this.layout) return;
      const reduce = this.prefersReduced();
      for (const node of this.layout.nodes) {
        this.updateNode(node, { animate: animate && !reduce, force });
      }
      for (const edge of this.layout.edges) {
        const from = this.layout.byId.get(edge.from);
        const to = this.layout.byId.get(edge.to);
        const show = Boolean(from && to && this.isNodeVisible(from) && this.isNodeVisible(to));
        this.updateEdge(edge, show, { animate: animate && !reduce, force });
      }
    }

    updateNode(node, { animate, force }) {
      const els = this.nodeEls.get(node.id);
      if (!els) return;
      const prev = this.nodeState.get(node.id) || { shown: false, scale: 1, opacity: 1 };
      const target = this.targetFor(node);
      const same =
        prev.shown === target.show &&
        Math.abs(prev.scale - target.scale) < 0.001 &&
        Math.abs(prev.opacity - target.opacity) < 0.001;
      if (same && !force) return;
      const wasShown = prev.shown;
      this.nodeState.set(node.id, { shown: target.show, scale: target.scale, opacity: target.opacity });
      const { outer, inner } = els;
      outer.setAttribute('tabindex', target.show ? '0' : '-1');
      outer.setAttribute('aria-hidden', target.show ? 'false' : 'true');
      outer.style.pointerEvents = target.show ? 'auto' : 'none';
      outer.classList.toggle('is-supported', target.supported);
      outer.classList.toggle('is-refuted', target.refuted);
      outer.classList.toggle('is-hidden', !target.show);
      if (node._anim) {
        try { node._anim.cancel(); } catch (_err) { /* ignore */ }
        node._anim = null;
      }
      if (!animate) {
        outer.style.visibility = target.show ? 'visible' : 'hidden';
        inner.style.transform = `scale(${target.scale})`;
        inner.style.opacity = String(target.opacity);
        return;
      }
      if (target.show && !wasShown) {
        outer.style.visibility = 'visible';
        node._anim = inner.animate(
          [
            { opacity: 0, transform: 'scale(0.72)' },
            { opacity: target.opacity, transform: `scale(${target.scale * 1.045})`, offset: 0.72 },
            { opacity: target.opacity, transform: `scale(${target.scale})` },
          ],
          { duration: 420, easing: 'cubic-bezier(0.22, 1.2, 0.36, 1)', fill: 'both' }
        );
      } else if (target.show && wasShown) {
        const fromTransform = inner.style.transform || `scale(${prev.scale})`;
        const fromOpacity = inner.style.opacity || String(prev.opacity);
        node._anim = inner.animate(
          [
            { opacity: Number(fromOpacity), transform: fromTransform },
            { opacity: target.opacity, transform: `scale(${target.scale})` },
          ],
          { duration: 200, easing: 'cubic-bezier(0.16, 1, 0.3, 1)', fill: 'both' }
        );
      } else {
        const fromTransform = inner.style.transform || `scale(${prev.scale})`;
        const fromOpacity = inner.style.opacity || String(prev.opacity);
        node._anim = inner.animate(
          [
            { opacity: Number(fromOpacity), transform: fromTransform },
            { opacity: 0, transform: 'scale(0.78)' },
          ],
          { duration: 200, easing: 'ease-out', fill: 'both' }
        );
        node._anim.finished
          .then(() => {
            const state = this.nodeState.get(node.id);
            if (state && !state.shown) outer.style.visibility = 'hidden';
          })
          .catch(() => {});
      }
    }

    updateEdge(edge, show, { animate, force }) {
      const path = this.edgeEls.get(edge.id);
      if (!path) return;
      const prev = this.edgeState.get(edge.id) || { shown: false };
      if (prev.shown === show && !force) return;
      this.edgeState.set(edge.id, { shown: show });
      if (edge._anim) {
        try { edge._anim.cancel(); } catch (_err) { /* ignore */ }
        edge._anim = null;
      }
      if (!show) {
        path.style.opacity = '0';
        path.style.visibility = 'hidden';
        path.style.strokeDashoffset = '1';
        return;
      }
      path.style.visibility = 'visible';
      path.style.opacity = '1';
      if (!animate) {
        path.style.strokeDashoffset = '0';
        return;
      }
      path.style.strokeDashoffset = '1';
      edge._anim = path.animate(
        [
          { strokeDashoffset: '1', opacity: 0.4 },
          { strokeDashoffset: '0', opacity: 1 },
        ],
        { duration: 420, easing: 'cubic-bezier(0.16, 1, 0.3, 1)', fill: 'both' }
      );
    }

    setExplore(value, { animate = true } = {}) {
      const next = Boolean(value);
      if (this.explore === next) return;
      this.explore = next;
      this.applyVisibility({ animate });
      this.fitVisible({ animate });
    }

    setTraceIndex(index, { animate = true } = {}) {
      this.traceIndex = index;
      this.applyVisibility({ animate });
    }

    visibleNodes() {
      if (!this.layout) return [];
      return this.layout.nodes.filter((node) => this.isNodeVisible(node));
    }

    fitViewBox(bbox, { padding = 34, maxScale = 1.25 } = {}) {
      const size = this.stageSize();
      const safe = this.getSafeRect
        ? this.getSafeRect()
        : { left: 0, top: 0, width: size.width, height: size.height };
      const safeW = Math.max(1, safe.width);
      const safeH = Math.max(1, safe.height);
      const cx = (bbox.minX + bbox.maxX) / 2;
      const cy = (bbox.minY + bbox.maxY) / 2;
      const w = Math.max(1, bbox.maxX - bbox.minX + padding * 2);
      const h = Math.max(1, bbox.maxY - bbox.minY + padding * 2);
      let scale = Math.min(safeW / w, safeH / h);
      if (scale > maxScale) scale = maxScale;
      const viewW = size.width / scale;
      const viewH = size.height / scale;
      const safeCx = safe.left + safeW / 2;
      const safeCy = safe.top + safeH / 2;
      return {
        x: cx - safeCx / scale,
        y: cy - safeCy / scale,
        w: viewW,
        h: viewH,
        scale,
      };
    }

    setViewBox(viewBox) {
      this.viewBox = { x: viewBox.x, y: viewBox.y, w: viewBox.w, h: viewBox.h };
      this.svg.setAttribute(
        'viewBox',
        `${viewBox.x.toFixed(2)} ${viewBox.y.toFixed(2)} ${viewBox.w.toFixed(2)} ${viewBox.h.toFixed(2)}`
      );
      const size = this.stageSize();
      const scale = Math.min(size.width / viewBox.w, size.height / viewBox.h);
      const dense = this.explore && scale < 0.72;
      this.svg.classList.toggle('map-svg--dense', dense);
      this.stage.classList.toggle('map-stage--dense', dense);
    }

    animateViewBox(target, duration = 420) {
      if (this.cameraRaf) cancelAnimationFrame(this.cameraRaf);
      this.cameraRaf = 0;
      if (this.prefersReduced() || duration <= 0) {
        this.setViewBox(target);
        return;
      }
      const from = Object.assign({}, this.viewBox);
      const start = performance.now();
      const step = (now) => {
        const t = Math.min(1, (now - start) / duration);
        const e = easeOutCubic(t);
        this.setViewBox({
          x: from.x + (target.x - from.x) * e,
          y: from.y + (target.y - from.y) * e,
          w: from.w + (target.w - from.w) * e,
          h: from.h + (target.h - from.h) * e,
        });
        if (t < 1) {
          this.cameraRaf = requestAnimationFrame(step);
        } else {
          this.cameraRaf = 0;
        }
      };
      this.cameraRaf = requestAnimationFrame(step);
    }

    fitVisible({ animate = true, maxScale = 1.25 } = {}) {
      if (!this.layout) return;
      const visible = this.visibleNodes();
      const nodes = visible.length ? visible : this.layout.nodes;
      const bbox = nodesBBox(nodes);
      const target = this.fitViewBox(bbox, { padding: 5, maxScale });
      this.animateViewBox(target, animate ? 420 : 0);
    }

    focusNode(nodeId, { animate = true } = {}) {
      if (!this.layout) return;
      const node = this.layout.byId.get(nodeId);
      if (!node) return;
      const related = new Set([node.id]);
      for (const edge of this.layout.edges) {
        const fromNode = this.layout.byId.get(edge.from);
        const toNode = this.layout.byId.get(edge.to);
        if (edge.from === node.id && toNode && this.isNodeVisible(toNode)) {
          related.add(edge.to);
        }
        if (edge.to === node.id && fromNode && this.isNodeVisible(fromNode)) {
          related.add(edge.from);
        }
      }
      const nodes = [...related].map((id) => this.layout.byId.get(id)).filter(Boolean);
      const bbox = nodesBBox(nodes.length ? nodes : [node]);
      const target = this.fitViewBox(bbox, { padding: 13, maxScale: 1.4 });
      this.animateViewBox(target, animate ? 420 : 0);
    }

    focusNodes(nodeIds, { animate = true, maxScale = 1.25 } = {}) {
      if (!this.layout) return;
      const nodes = (nodeIds || [])
        .map((id) => this.layout.byId.get(id))
        .filter((node) => node && this.isNodeVisible(node));
      if (!nodes.length) {
        this.fitVisible({ animate, maxScale });
        return;
      }
      const bbox = nodesBBox(nodes);
      const target = this.fitViewBox(bbox, { padding: 13, maxScale });
      this.animateViewBox(target, animate ? 420 : 0);
    }

    pulseVerdict() {
      if (!this.layout || this.prefersReduced()) return;
      const root = this.layout.nodes.find((node) => node.type === 'root');
      const symptom = this.layout.nodes.find((node) => node.type === 'symptom');
      if (!root || !symptom) return;
      if (this.pulsePath) {
        try { this.pulsePath.remove(); } catch (_err) { /* ignore */ }
      }
      const forward = symptom.x <= root.x;
      const startX = forward ? root.x - root.r * 0.92 : root.x + root.r * 0.92;
      const endX = forward ? symptom.x + symptom.r * 0.92 : symptom.x - symptom.r * 0.92;
      const midX = (startX + endX) / 2;
      const d = `M ${startX.toFixed(2)} ${root.y.toFixed(2)} C ${midX.toFixed(2)} ${root.y.toFixed(2)}, ${midX.toFixed(2)} ${symptom.y.toFixed(2)}, ${endX.toFixed(2)} ${symptom.y.toFixed(2)}`;
      const path = svgEl('path', {
        class: 'map-pulse-path',
        d,
        pathLength: '1',
      });
      path.style.strokeDasharray = '0.16 1';
      path.style.strokeDashoffset = '0';
      path.style.opacity = '0';
      this.pulseLayer.appendChild(path);
      this.pulsePath = path;
      const animation = path.animate(
        [
          { opacity: 0, strokeDashoffset: '0' },
          { opacity: 1, strokeDashoffset: '-0.08', offset: 0.15 },
          { opacity: 1, strokeDashoffset: '-0.92', offset: 0.85 },
          { opacity: 0, strokeDashoffset: '-1' },
        ],
        { duration: 700, easing: 'cubic-bezier(0.25, 0.8, 0.25, 1)', fill: 'both' }
      );
      animation.finished
        .then(() => {
          if (this.pulsePath === path) path.style.opacity = '0';
        })
        .catch(() => {});
    }

    getLayout() {
      return this.layout;
    }
  }

  window.IncidentMap = { IncidentMap, computeLayout, nodesBBox, SIZES, COL_X };
})();
