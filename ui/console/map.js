'use strict';

(() => {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const SIZES = { symptom: 89, root: 89, cause: 70, evidence: 55 };
  const COLUMNS = { symptom: 0, cause: 1, evidence: 2, root: 3 };
  const COL_X = [0, 185, 320, 600];
  const CAUSE_PITCH = 200;
  const EVIDENCE_PITCH = 100;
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
    const evidenceCols = evidence.length > 8 ? 3 : evidence.length > 1 ? 2 : 1;
    const evidenceXs = evidenceCols === 3 ? [320, 415, 510] : evidenceCols === 2 ? [350, 465] : [400];
    const placed = new Map();

    function place(node, x, y) {
      const d = nodeDiameter(node);
      placed.set(node.id, Object.assign({}, node, { x, y, r: d / 2, d }));
    }

    for (const node of nodes) {
      if (node.type === 'symptom') place(node, 0, 0);
      else if (node.type === 'root') place(node, 600, 0);
    }
    causes.forEach((node, index) => {
      let y = 0;
      if (index > 0) {
        const sign = index % 2 === 1 ? 1 : -1;
        const distance = Math.ceil(index / 2);
        y = sign * distance * CAUSE_PITCH;
      }
      place(node, 185, y);
    });
    const evidenceColumns = evidenceXs.map(() => []);
    evidence.forEach((node, index) => {
      evidenceColumns[index % evidenceCols].push(node);
    });
    evidenceColumns.forEach((column, colIndex) => {
      column.forEach((node, rowIndex) => {
        const y = (rowIndex - (column.length - 1) / 2) * EVIDENCE_PITCH;
        place(node, evidenceXs[colIndex], y);
      });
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

  function edgeHash(text) {
    let hash = 2166136261;
    const value = String(text || '');
    for (let index = 0; index < value.length; index += 1) {
      hash ^= value.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return Math.abs(hash);
  }

  function edgePath(edge) {
    const from = edge.fromNode;
    const to = edge.toNode;
    const forward = to.x >= from.x;
    const startX = forward ? from.x + from.r * 0.92 : from.x - from.r * 0.92;
    const endX = forward ? to.x - to.r * 0.92 : to.x + to.r * 0.92;
    const startY = from.y;
    const endY = to.y;
    const dx = endX - startX;
    const seed = edgeHash(edge.id);
    const direction = seed % 2 === 0 ? 1 : -1;
    const amplitude = edge.kind === 'evidence' ? 28 : 20;
    const bow = direction * (0.55 + ((seed % 100) / 100) * 0.45) * amplitude;
    const c1x = startX + dx * 0.32;
    const c2x = startX + dx * 0.68;
    return `M ${startX.toFixed(2)} ${startY.toFixed(2)} C ${c1x.toFixed(2)} ${(startY + bow).toFixed(2)}, ${c2x.toFixed(2)} ${(endY - bow).toFixed(2)}, ${endX.toFixed(2)} ${endY.toFixed(2)}`;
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
      this.hoveredId = null;
      this.calm = false;
      this.pulses = [];
      this.pulseRaf = 0;
      this.pulseLast = 0;
      this.canvas = document.getElementById('map-fx');
      this.fx = {
        ctx: null,
        width: 0,
        height: 0,
        dpr: 1,
        stars: [],
        particles: [],
        rings: [],
        colors: {},
        pointer: { x: 0.5, y: 0.5, tx: 0.5, ty: 0.5 },
        lastTime: 0,
      };
      this.reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
      this.reducedHandler = () => {
        if (this.prefersReduced()) {
          this.stopPulseLoop();
          this.drawStaticFx();
        } else if (!this.calm && !document.hidden) {
          this.ensurePulseLoop();
        }
      };
      if (this.reducedQuery.addEventListener) {
        this.reducedQuery.addEventListener('change', this.reducedHandler);
      }
      this.pointerHandler = (event) => {
        if (!this.fx) return;
        const rect = this.stage.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        this.fx.pointer.tx = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
        this.fx.pointer.ty = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
      };
      this.pointerLeaveHandler = () => {
        if (!this.fx) return;
        this.fx.pointer.tx = 0.5;
        this.fx.pointer.ty = 0.5;
      };
      this.stage.addEventListener('pointermove', this.pointerHandler);
      this.stage.addEventListener('pointerleave', this.pointerLeaveHandler);
      this.resizeObserver = null;
      this.visibilityHandler = () => {
        document.body.classList.toggle('tab-hidden', document.hidden);
        if (document.hidden) {
          this.stopPulseLoop();
        } else if (!this.calm && !this.prefersReduced()) {
          this.ensurePulseLoop();
        } else {
          this.drawStaticFx();
        }
      };
      document.addEventListener('visibilitychange', this.visibilityHandler);
      if (typeof ResizeObserver !== 'undefined') {
        this.resizeObserver = new ResizeObserver(() => {
          this.resizeCanvas();
          if (this.model) this.fitVisible({ animate: false });
        });
        this.resizeObserver.observe(this.stage);
      }
      this.initCanvas();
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
      this.fx.particles = [];
      this.fx.rings = [];
      this.resizeCanvas();
      this.build();
      this.applyVisibility({ animate: false, force: true });
      this.fitVisible({ animate: false });
      if (this.calm || this.prefersReduced() || document.hidden) this.drawStaticFx();
      else this.ensurePulseLoop();
    }

    build() {
      this.svg.replaceChildren();
      this.nodeEls.clear();
      this.edgeEls.clear();
      this.nodeState.clear();
      this.edgeState.clear();
      this.edgeTargets.clear();
      this.pulses = [];
      this.stopPulseLoop();
      this.hoveredId = null;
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
          d: edgePath(edge),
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

      this.layout.nodes.forEach((node, nodeIndex) => {
        node._staggerIndex = nodeIndex;
        node._burstDone = false;
        const outer = svgEl('g', {
          class: `map-node map-node--${node.type} map-node--${node.kind || 'neutral'}`,
          transform: `translate(${node.x.toFixed(2)} ${node.y.toFixed(2)})`,
          role: 'button',
          tabindex: '0',
          'aria-label': `${node.ariaLabel || node.label || node.type}`,
          dataset: { nodeId: node.id },
        });
        const inner = svgEl('g', { class: 'map-node-inner' });
        const glow = svgEl('circle', { class: 'map-node-glow', r: String(node.r + 13) });
        glow.style.setProperty('--breathe-delay', `${(-((nodeIndex % 7) * 0.55)).toFixed(2)}s`);
        inner.appendChild(glow);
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
        outer.addEventListener('pointerenter', () => this.setHover(node.id));
        outer.addEventListener('pointerleave', () => this.setHover(null));
        outer.addEventListener('focus', () => this.setHover(node.id));
        outer.addEventListener('blur', () => this.setHover(null));
        this.nodesLayer.appendChild(outer);
        this.nodeEls.set(node.id, { outer, inner });
        this.nodeState.set(node.id, { shown: false, scale: 1, opacity: 1 });
      });
      this.setupPulses();
    }

    initCanvas() {
      if (!this.canvas) return;
      const ctx = this.canvas.getContext('2d');
      if (!ctx) return;
      this.fx.ctx = ctx;
      this.fx.colors = {
        star: this.colorVar('--color-muted', 'rgb(174,184,203)'),
        starAlt: this.colorVar('--color-second', 'rgb(64,217,193)'),
        accent: this.colorVar('--color-accent', 'rgb(255,139,89)'),
        refuted: this.colorVar('--color-refuted', 'rgb(255,116,127)'),
        primary: this.colorVar('--color-primary', 'rgb(106,153,255)'),
        second: this.colorVar('--color-second', 'rgb(64,217,193)'),
        text: this.colorVar('--color-text', 'rgb(238,242,249)'),
      };
      this.resizeCanvas();
    }

    colorVar(name, fallback) {
      const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      if (!value || !this.fx.ctx) return fallback;
      const ctx = this.fx.ctx;
      const previous = ctx.fillStyle;
      ctx.fillStyle = '#010203';
      ctx.fillStyle = value;
      const supported = ctx.fillStyle !== '#010203' && ctx.fillStyle !== '#000000';
      ctx.fillStyle = previous;
      return supported ? value : fallback;
    }

    resizeCanvas() {
      if (!this.canvas || !this.fx.ctx) return;
      const size = this.stageSize();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      this.fx.width = size.width;
      this.fx.height = size.height;
      this.fx.dpr = dpr;
      this.canvas.width = Math.max(1, Math.round(size.width * dpr));
      this.canvas.height = Math.max(1, Math.round(size.height * dpr));
      this.fx.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (!this.fx.stars.length) this.generateStars();
      if (this.calm || this.prefersReduced() || document.hidden) this.drawStaticFx();
    }

    generateStars() {
      let seed = 987654321;
      const random = () => {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      this.fx.stars = Array.from({ length: 96 }, (_, index) => ({
        x: random(),
        y: random(),
        depth: 0.25 + random() * 0.75,
        size: 0.5 + random() * 1.1,
        phase: random() * Math.PI * 2,
        speed: 0.015 + random() * 0.035,
        alpha: 0.05 + random() * 0.11,
        warm: index % 5 === 0,
      }));
    }

    nodeScreenPos(nodeOrId) {
      const id = typeof nodeOrId === 'string' ? nodeOrId : nodeOrId && nodeOrId.id;
      const els = this.nodeEls.get(id);
      if (!els) return null;
      const body = els.outer.querySelector('.map-node-body');
      const target = body || els.outer;
      const rect = target.getBoundingClientRect();
      const stageRect = this.stage.getBoundingClientRect();
      return {
        x: rect.left - stageRect.left + rect.width / 2,
        y: rect.top - stageRect.top + rect.height / 2,
      };
    }

    spawnBurst(node) {
      if (this.calm || this.prefersReduced() || document.hidden) return;
      const pos = this.nodeScreenPos(node);
      if (!pos) return;
      const color = this.fx.colors.refuted || 'rgb(255,116,127)';
      for (let index = 0; index < 22; index += 1) {
        const angle = (Math.PI * 2 * index) / 22 + Math.random() * 0.35;
        const speed = 36 + Math.random() * 120;
        const life = 0.45 + Math.random() * 0.45;
        this.fx.particles.push({
          x: pos.x,
          y: pos.y,
          vx: Math.cos(angle) * speed,
          vy: Math.sin(angle) * speed,
          life,
          maxLife: life,
          size: 1.4 + Math.random() * 2.2,
          color,
        });
      }
      this.ensurePulseLoop();
    }

    thinkingWave() {
      if (this.calm || this.prefersReduced() || document.hidden) return;
      const cx = this.fx.width / 2;
      const cy = this.fx.height / 2;
      const maxR = Math.max(this.fx.width, this.fx.height) * 0.42;
      for (let index = 0; index < 3; index += 1) {
        this.fx.rings.push({
          x: cx,
          y: cy,
          startR: 12 + index * 12,
          maxR,
          elapsed: -index * 0.14,
          duration: 1.15,
          color: index % 2 === 0 ? this.fx.colors.primary : this.fx.colors.second,
          lineWidth: 2,
          alpha: 0.24,
        });
      }
      this.ensurePulseLoop();
    }

    verdictShockwave(pos) {
      if (this.calm || this.prefersReduced() || document.hidden || !pos) return;
      const color = this.fx.colors.accent || 'rgb(255,139,89)';
      this.fx.rings.push({
        x: pos.x,
        y: pos.y,
        startR: 10,
        maxR: 190,
        elapsed: 0,
        duration: 0.85,
        color,
        lineWidth: 3.2,
        alpha: 0.6,
      });
      this.fx.rings.push({
        x: pos.x,
        y: pos.y,
        startR: 6,
        maxR: 120,
        elapsed: 0,
        duration: 0.65,
        color,
        lineWidth: 2,
        alpha: 0.42,
      });
      this.ensurePulseLoop();
    }

    renderFx(delta, now) {
      const ctx = this.fx.ctx;
      if (!ctx) return;
      const width = this.fx.width;
      const height = this.fx.height;
      if (!width || !height) return;
      ctx.clearRect(0, 0, width, height);
      const time = now / 1000;
      const pointer = this.fx.pointer;
      const ease = Math.min(1, delta * 4);
      pointer.x += (pointer.tx - pointer.x) * ease;
      pointer.y += (pointer.ty - pointer.y) * ease;
      const offsetX = (pointer.x - 0.5) * 22;
      const offsetY = (pointer.y - 0.5) * 16;

      for (const star of this.fx.stars) {
        const driftX = Math.sin(time * star.speed + star.phase) * 0.012;
        const driftY = Math.cos(time * star.speed * 0.8 + star.phase) * 0.01;
        let sx = (star.x + driftX + (offsetX / width) * star.depth) % 1;
        let sy = (star.y + driftY + (offsetY / height) * star.depth) % 1;
        if (sx < 0) sx += 1;
        if (sy < 0) sy += 1;
        ctx.globalAlpha = star.alpha * (0.72 + 0.28 * Math.sin(time * 0.7 + star.phase));
        ctx.fillStyle = star.warm ? this.fx.colors.star : this.fx.colors.starAlt;
        ctx.fillRect(sx * width, sy * height, star.size, star.size);
      }

      if (this.fx.rings.length) {
        const alive = [];
        for (const ring of this.fx.rings) {
          ring.elapsed += delta;
          if (ring.elapsed < 0) {
            alive.push(ring);
            continue;
          }
          const progress = ring.elapsed / ring.duration;
          if (progress >= 1) continue;
          const radius = ring.startR + (ring.maxR - ring.startR) * easeOutCubic(progress);
          ctx.globalAlpha = ring.alpha * (1 - progress);
          ctx.strokeStyle = ring.color;
          ctx.lineWidth = Math.max(0.5, ring.lineWidth * (1 - progress * 0.4));
          ctx.beginPath();
          ctx.arc(ring.x, ring.y, radius, 0, Math.PI * 2);
          ctx.stroke();
          alive.push(ring);
        }
        this.fx.rings = alive;
      }

      if (this.fx.particles.length) {
        const alive = [];
        for (const particle of this.fx.particles) {
          particle.life -= delta;
          if (particle.life <= 0) continue;
          particle.x += particle.vx * delta;
          particle.y += particle.vy * delta;
          particle.vx *= Math.max(0, 1 - delta * 2.2);
          particle.vy *= Math.max(0, 1 - delta * 2.2);
          const ratio = particle.life / particle.maxLife;
          ctx.globalAlpha = Math.min(0.9, ratio);
          ctx.fillStyle = particle.color;
          ctx.beginPath();
          ctx.arc(particle.x, particle.y, particle.size * (0.5 + ratio * 0.5), 0, Math.PI * 2);
          ctx.fill();
          alive.push(particle);
        }
        this.fx.particles = alive;
      }
      ctx.globalAlpha = 1;
    }

    drawStaticFx() {
      const ctx = this.fx.ctx;
      if (!ctx) return;
      const width = this.fx.width;
      const height = this.fx.height;
      if (!width || !height) return;
      ctx.clearRect(0, 0, width, height);
      for (const star of this.fx.stars) {
        ctx.globalAlpha = star.alpha * 0.8;
        ctx.fillStyle = star.warm ? this.fx.colors.star : this.fx.colors.starAlt;
        ctx.fillRect(star.x * width, star.y * height, star.size, star.size);
      }
      ctx.globalAlpha = 1;
    }

    playOpening() {
      if (this.calm || this.prefersReduced() || !this.layout) return;
      const visible = this.visibleNodes();
      visible.forEach((node, index) => {
        const els = this.nodeEls.get(node.id);
        if (!els) return;
        const target = this.targetFor(node);
        if (!target.show) return;
        if (node._anim) {
          try { node._anim.cancel(); } catch (_err) { /* ignore */ }
        }
        els.outer.style.visibility = 'visible';
        node._anim = els.inner.animate(
          [
            { opacity: 0, transform: 'scale(0.35) translateY(12px)' },
            { opacity: target.opacity, transform: `scale(${target.scale * 1.045})`, offset: 0.72 },
            { opacity: target.opacity, transform: `scale(${target.scale})` },
          ],
          {
            duration: 520,
            delay: Math.min(280, index * 14),
            easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
            fill: 'both',
          }
        );
      });
      let edgeIndex = 0;
      for (const edge of this.layout.edges) {
        const state = this.edgeState.get(edge.id);
        if (!state || !state.shown) continue;
        const path = this.edgeEls.get(edge.id);
        if (!path) continue;
        if (edge._anim) {
          try { edge._anim.cancel(); } catch (_err) { /* ignore */ }
        }
        path.style.visibility = 'visible';
        path.style.opacity = '1';
        path.style.strokeDashoffset = '0';
        edge._anim = path.animate(
          [
            { strokeDashoffset: '1', opacity: 0.15 },
            { strokeDashoffset: '0', opacity: 1 },
          ],
          {
            duration: 460,
            delay: 100 + Math.min(320, edgeIndex * 18),
            easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
            fill: 'both',
          }
        );
        edgeIndex += 1;
      }
    }

    setupPulses() {
      this.pulses = [];
      for (const edge of this.layout.edges) {
        if (edge.kind !== 'evidence') continue;
        const path = this.edgeEls.get(edge.id);
        if (!path) continue;
        let length = 0;
        try {
          length = path.getTotalLength();
        } catch (_err) {
          length = 0;
        }
        if (!length) continue;
        const samples = [];
        const count = 48;
        for (let index = 0; index <= count; index += 1) {
          const point = path.getPointAtLength((index / count) * length);
          samples.push({ x: point.x, y: point.y });
        }
        const group = svgEl('g', { class: 'map-signal-group', 'aria-hidden': 'true' });
        const trail2 = svgEl('circle', { class: 'map-signal map-signal--trail2', r: '2' });
        const trail1 = svgEl('circle', { class: 'map-signal map-signal--trail1', r: '2.6' });
        const main = svgEl('circle', { class: 'map-signal map-signal--main', r: '3.6' });
        group.appendChild(trail2);
        group.appendChild(trail1);
        group.appendChild(main);
        group.style.display = 'none';
        this.pulseLayer.appendChild(group);
        this.pulses.push({
          edgeId: edge.id,
          group,
          circles: [main, trail1, trail2],
          samples,
          phase: (edgeHash(edge.id) % 1000) / 1000,
        });
      }
    }

    samplePulse(samples, progress) {
      const clamped = Math.max(0, Math.min(1, progress));
      const scaled = clamped * (samples.length - 1);
      const low = Math.floor(scaled);
      const high = Math.min(samples.length - 1, low + 1);
      const t = scaled - low;
      return {
        x: samples[low].x + (samples[high].x - samples[low].x) * t,
        y: samples[low].y + (samples[high].y - samples[low].y) * t,
      };
    }

    updatePulses(delta) {
      const active = this.explore && !this.calm && !this.prefersReduced();
      for (const pulse of this.pulses) {
        const edgeShown = this.edgeState.get(pulse.edgeId) && this.edgeState.get(pulse.edgeId).shown;
        if (!active || !edgeShown) {
          pulse.group.style.display = 'none';
          continue;
        }
        pulse.group.style.display = '';
        pulse.phase = (pulse.phase + delta * 0.22) % 1;
        const progress = 1 - pulse.phase;
        const offsets = [0, 0.028, 0.056];
        pulse.circles.forEach((circle, index) => {
          const point = this.samplePulse(pulse.samples, progress + offsets[index]);
          circle.setAttribute('cx', point.x.toFixed(2));
          circle.setAttribute('cy', point.y.toFixed(2));
        });
      }
    }

    ensurePulseLoop() {
      if (this.pulseRaf || document.hidden || this.calm || this.prefersReduced()) return;
      this.pulseLast = performance.now();
      this.fx.lastTime = this.pulseLast;
      const step = (now) => {
        if (document.hidden || this.calm || this.prefersReduced()) {
          this.pulseRaf = 0;
          this.updatePulses(0);
          this.drawStaticFx();
          return;
        }
        const delta = Math.min(0.05, (now - this.pulseLast) / 1000);
        this.pulseLast = now;
        this.updatePulses(delta);
        this.renderFx(delta, now);
        this.pulseRaf = requestAnimationFrame(step);
      };
      this.pulseRaf = requestAnimationFrame(step);
    }

    stopPulseLoop() {
      if (this.pulseRaf) cancelAnimationFrame(this.pulseRaf);
      this.pulseRaf = 0;
      for (const pulse of this.pulses) pulse.group.style.display = 'none';
    }

    setHover(nodeId) {
      if (this.hoveredId === nodeId) return;
      this.hoveredId = nodeId;
      const connected = new Set();
      const connectedEdges = new Set();
      if (nodeId) {
        connected.add(nodeId);
        for (const edge of this.layout ? this.layout.edges : []) {
          if (edge.from === nodeId || edge.to === nodeId) {
            connected.add(edge.from);
            connected.add(edge.to);
            connectedEdges.add(edge.id);
          }
        }
      }
      for (const [id, els] of this.nodeEls.entries()) {
        els.outer.classList.toggle('is-dimmed', Boolean(nodeId) && !connected.has(id));
        els.outer.classList.toggle('is-neighbor', Boolean(nodeId) && connected.has(id) && id !== nodeId);
      }
      for (const [id, path] of this.edgeEls.entries()) {
        path.classList.toggle('is-highlighted', Boolean(nodeId) && connectedEdges.has(id));
        path.classList.toggle('is-dimmed', Boolean(nodeId) && !connectedEdges.has(id));
      }
    }

    setCalm(value) {
      this.calm = Boolean(value);
      this.stage.classList.toggle('map-stage--calm', this.calm);
      if (this.calm) {
        this.stopPulseLoop();
        this.fx.particles = [];
        this.fx.rings = [];
        this.drawStaticFx();
      } else if (!this.prefersReduced() && !document.hidden) {
        this.ensurePulseLoop();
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

    updateHeadline(nodeId, headline) {
      const els = this.nodeEls.get(nodeId);
      if (!els) return;
      const label = els.outer.querySelector('.map-node-label');
      if (!label) return;
      const lines = wrapHeadline(headline, 23, 3);
      label.replaceChildren();
      lines.forEach((line, index) => {
        label.appendChild(
          svgEl('tspan', { x: '0', dy: index === 0 ? '0' : '18' }, index < lines.length - 1 ? `${line} ` : line)
        );
      });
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
      if (target.show && target.refuted && !node._burstDone && animate) {
        node._burstDone = true;
        this.spawnBurst(node);
      }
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
        const delay = this.explore ? Math.min(700, (node._staggerIndex || 0) * 32) : 0;
        node._anim = inner.animate(
          [
            { opacity: 0, transform: 'scale(0.72)' },
            { opacity: target.opacity, transform: `scale(${target.scale * 1.045})`, offset: 0.72 },
            { opacity: target.opacity, transform: `scale(${target.scale})` },
          ],
          { duration: 420, delay, easing: 'cubic-bezier(0.22, 1.2, 0.36, 1)', fill: 'both' }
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
      if (next) this.ensurePulseLoop();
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
      if (!this.layout || this.prefersReduced() || this.calm) return;
      const root = this.layout.nodes.find((node) => node.type === 'root');
      const symptom = this.layout.nodes.find((node) => node.type === 'symptom');
      if (!root || !symptom) return;
      const rootPos = this.nodeScreenPos(root);
      if (rootPos) this.verdictShockwave(rootPos);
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
