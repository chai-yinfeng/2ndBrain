// 全库星图：二维 Canvas 渲染 + 自写力导向布局。默认由 wiki_graph_3d.js 接管为三维，不可用时回退到这里。
// 只承担俯瞰与定位；查看具体关系请用页面内的局部图（wiki_local_graph.js）。
(() => {
  "use strict";
  const host = document.getElementById("graph");
  if (!host) return;
  const $ = id => document.getElementById(id);
  const stage = host.closest(".graph-sky") || host;
  const status = $("graph-status");
  const typeFilters = [...document.querySelectorAll(".f-type")];
  const topicSelect = $("graph-topic");
  const colorInputs = [...document.querySelectorAll('input[name="graph-color"]')];
  const picker = $("node-picker");
  const kinds = {topic: "主题", concept: "概念", entity: "实体", paper: "论文", article: "文章与网页", video: "视频", other: "其他资料"};
  const knowledgeStatus = {recorded: "已登记阅读后的知识", curated: "已编入知识库",
    draft: "机器草稿（未登记阅读）",
    legacy: "历史知识页（未记录登记状态）"};
  const motionQuery = matchMedia("(prefers-reduced-motion: reduce)");
  const calm = () => motionQuery.matches;

  const canvas = document.createElement("canvas");
  canvas.className = "graph-sky-canvas";
  host.append(canvas);
  const ctx = canvas.getContext("2d");

  // ---- 颜色 ----
  const colorProbe = document.createElement("canvas").getContext("2d");
  function rgbOf(value, fallback = [150, 165, 200]) {
    colorProbe.fillStyle = "#000";
    colorProbe.fillStyle = value || "#000";
    const hex = colorProbe.fillStyle;
    if (!value || !/^#[0-9a-f]{6}$/i.test(hex)) return fallback;
    return [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  }
  const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));
  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
  const WHITE = [255, 255, 255];
  let palette = null;
  function readPalette() {
    const style = getComputedStyle(stage);
    const v = name => rgbOf(style.getPropertyValue(name).trim());
    const material = v("--sky-material");
    palette = {
      kind: {topic: v("--sky-topic"), concept: v("--sky-concept"), entity: v("--sky-entity"),
        paper: v("--sky-paper"), article: material, video: material, other: material},
      topics: Array.from({length: 8}, (_, i) => v(`--sky-topic-${i + 1}`)),
      neutral: v("--sky-neutral"), edge: v("--sky-edge"), label: v("--sky-label"),
      shade: v("--sky-bg"),
    };
  }

  // 预渲染的径向渐变光点：中心偏白、外圈按颜色衰减；绘制时用 lighter 叠加出辉光，不用 shadowBlur。
  const SPRITE = 128, HALO = 5;  // 光点贴图半宽 = 节点半径 × HALO
  const sprites = new Map();
  function sprite(rgb) {
    const key = rgb.join(",");
    let image = sprites.get(key);
    if (image) return image;
    image = document.createElement("canvas");
    image.width = image.height = SPRITE;
    const g = image.getContext("2d"), h = SPRITE / 2;
    const gradient = g.createRadialGradient(h, h, 0, h, h, h);
    gradient.addColorStop(0, "rgba(255,255,255,1)");
    gradient.addColorStop(0.06, rgba(mix(rgb, WHITE, 0.55), 1));
    gradient.addColorStop(0.17, rgba(rgb, 0.92));
    gradient.addColorStop(0.24, rgba(rgb, 0.42));
    gradient.addColorStop(0.4, rgba(rgb, 0.13));
    gradient.addColorStop(0.68, rgba(rgb, 0.035));
    gradient.addColorStop(1, rgba(rgb, 0));
    g.fillStyle = gradient;
    g.fillRect(0, 0, SPRITE, SPRITE);
    sprites.set(key, image);
    return image;
  }

  // 背景星尘：两层可平铺贴图，平移时做轻微视差。
  function dustTile(size, count, seed, maxAlpha) {
    const tile = document.createElement("canvas");
    const dpr = window.devicePixelRatio || 1;
    tile.width = tile.height = Math.round(size * dpr);
    const g = tile.getContext("2d");
    g.scale(dpr, dpr);
    const rand = prng(seed);
    for (let i = 0; i < count; i++) {
      const r = 0.25 + rand() ** 3 * 0.9;
      g.fillStyle = `rgba(${200 + rand() * 55 | 0},${210 + rand() * 45 | 0},255,${0.08 + rand() * maxAlpha})`;
      g.beginPath();
      g.arc(rand() * size, rand() * size, r, 0, Math.PI * 2);
      g.fill();
    }
    return tile;
  }
  let dust = [];

  function prng(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function hash(text) {
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
    return h >>> 0;
  }

  fetch(host.dataset.src).then(response => {
    if (!response.ok) throw new Error("网络索引读取失败");
    return response.json();
  }).then(start).catch(error => {
    status.textContent = `${error.message}。请重新索引或刷新页面。`;
  });

  function start(data) {
    const nodes = data.nodes;
    const N = nodes.length;
    const index = new Map(nodes.map((node, i) => [node.id, i]));
    const records = new Map(nodes.map(node => [node.id, node]));
    const neighbors = nodes.map(() => []);
    const edges = data.edges.filter(edge => index.has(edge.source) && index.has(edge.target));
    const E = edges.length;
    const ES = new Int32Array(E), ET = new Int32Array(E), EK = new Uint8Array(E);  // EK: 1 = 主题归属
    const edgeRecords = new Map();
    const edgeKey = (a, b) => a < b ? `${a}\u0000${b}` : `${b}\u0000${a}`;
    edges.forEach((edge, i) => {
      ES[i] = index.get(edge.source);
      ET[i] = index.get(edge.target);
      EK[i] = edge.kind === "topic" ? 1 : 0;
      neighbors[ES[i]].push(ET[i]);
      neighbors[ET[i]].push(ES[i]);
      edgeRecords.set(edgeKey(edge.source, edge.target), edge);
    });
    let linkEdges = 0;
    for (let e = 0; e < E; e++) if (!EK[e]) linkEdges++;
    const incident = nodes.map(() => []);
    for (let i = 0; i < E; i++) { incident[ES[i]].push(i); incident[ET[i]].push(i); }
    const searchTerms = new Map(nodes.map(node => [node.id,
      [node.label, node.id, ...(node.aliases || [])].join(" ").toLocaleLowerCase()]));

    // ---- 节点外观参数 ----
    const isTopic = new Uint8Array(N);
    const radius = new Float32Array(N);    // 世界坐标半径
    const phase = new Float32Array(N), drift = new Float32Array(N), breath = new Float32Array(N);
    const degrees = nodes.map(node => node.degree).sort((a, b) => a - b);
    const hubDegree = Math.max(4, degrees[Math.floor(degrees.length * 0.85)] || 0);
    nodes.forEach((node, i) => {
      const r = prng(hash(node.id));
      isTopic[i] = node.type === "topic" ? 1 : 0;
      radius[i] = isTopic[i] ? 4.6 + 1.3 * Math.sqrt(node.degree) : 2.1 + 1.15 * Math.sqrt(node.degree);
      phase[i] = r() * Math.PI * 2;
      drift[i] = 0.06 + r() * 0.05;        // 漂移角频率（rad/s），周期约 60–100 s
      breath[i] = 0.7 + r() * 0.8;         // 呼吸角频率（rad/s），周期约 4–9 s
    });
    const rank = [...nodes.keys()].sort((a, b) =>
      isTopic[b] - isTopic[a] || nodes[b].degree - nodes[a].degree || nodes[a].id.localeCompare(nodes[b].id));
    const rankOf = new Int32Array(N);
    rank.forEach((i, r) => { rankOf[i] = r; });

    // ---- 主题与颜色 ----
    const topicOrder = topicSelect ? [...topicSelect.options].map(option => option.value).filter(id => index.has(id)) : [];
    const topicRank = new Map(topicOrder.map((id, i) => [id, i]));
    const nodeTopic = node => node.type === "topic" && topicRank.has(node.id) ? node.id
      : (node.topics || []).find(id => topicRank.has(id)) || null;
    const homeTopic = nodes.map(node => nodeTopic(node));
    const homeRank = Int32Array.from(homeTopic, id => id === null ? -1 : topicRank.get(id));
    // 主题色按下拉顺序（标题序）分配；超过 8 个时循环，每轮整体提亮以区分同色主题。
    function topicColor(id) {
      const i = topicRank.get(id);
      const base = palette.topics[i % palette.topics.length];
      const round = Math.floor(i / palette.topics.length);
      return round ? mix(base, WHITE, Math.min(0.5, 0.22 * round)) : base;
    }
    const colorMode = () => topicOrder.length ? (colorInputs.find(el => el.checked)?.value || "topic") : "kind";
    const colors = new Array(N);
    let edgeGroups = [];
    function applyColors() {
      const byTopic = colorMode() === "topic";
      nodes.forEach((node, i) => {
        if (!byTopic) colors[i] = palette.kind[node.type] || palette.kind.other;
        else colors[i] = homeTopic[i] ? topicColor(homeTopic[i]) : palette.neutral;
        if (isTopic[i] && !byTopic) colors[i] = palette.kind.topic;
      });
      // 边按颜色分组批量描边：两端同色用该色，否则用中性星光色。
      const groups = new Map();
      for (let i = 0; i < E; i++) {
        const a = colors[ES[i]], b = colors[ET[i]];
        const color = a === b ? a : palette.edge;
        const key = color.join(",");
        if (!groups.has(key)) groups.set(key, {color, link: [], topic: []});
        groups.get(key)[EK[i] ? "topic" : "link"].push(i);
      }
      edgeGroups = [...groups.values()];
      $("legend-kind").hidden = byTopic;
      const legend = $("legend-topic");
      legend.hidden = !byTopic;
      if (byTopic) {
        const shown = selectedTopic() !== null ? [nodes[selectedTopic()].id] : topicOrder;
        legend.replaceChildren(...shown.map(id => {
          const item = document.createElement("span");
          const dot = document.createElement("i");
          dot.className = "graph-dot";
          dot.style.background = `rgb(${topicColor(id).join(",")})`;
          dot.style.color = dot.style.background;
          item.append(dot, records.get(id)?.label || id);
          return item;
        }), Object.assign(document.createElement("span"), {textContent: "灰白：未归入主题"}));
      }
      requestDraw();
    }

    // ---- 力导向布局（d3-force 同款公式的精简版） ----
    const X = new Float64Array(N), Y = new Float64Array(N);
    const VX = new Float64Array(N), VY = new Float64Array(N);
    {
      // 主题页排在大圆上、成员落在所属主题附近，收敛更快且每次打开形状一致（种子取自页面路径）。
      const spread = 26 * Math.sqrt(N + 1);
      const hubs = new Map(topicOrder.map((id, i) => {
        const angle = 2 * Math.PI * i / Math.max(1, topicOrder.length);
        return [id, [spread * 0.55 * Math.cos(angle), spread * 0.55 * Math.sin(angle)]];
      }));
      nodes.forEach((node, i) => {
        const r = prng(hash(node.id) ^ 0x9e3779b9);
        const hub = hubs.get(homeTopic[i]);
        const angle = r() * Math.PI * 2, dist = Math.sqrt(r());
        const [cx, cy] = hub && !isTopic[i] ? hub : hub ? hub : [0, 0];
        const reach = hub && !isTopic[i] ? spread * 0.25 : hub ? 0 : spread;
        X[i] = cx + Math.cos(angle) * dist * reach + (r() - 0.5);
        Y[i] = cy + Math.sin(angle) * dist * reach + (r() - 0.5);
      });
    }
    const linkCount = new Float64Array(N);
    for (let i = 0; i < E; i++) { linkCount[ES[i]]++; linkCount[ET[i]]++; }
    const linkDistance = new Float64Array(E), linkStrength = new Float64Array(E), linkBias = new Float64Array(E);
    for (let i = 0; i < E; i++) {
      const s = ES[i], t = ET[i];
      linkDistance[i] = EK[i] ? 46 + radius[s] + radius[t] : 30 + radius[s] + radius[t];
      linkStrength[i] = (EK[i] ? 0.7 : 1) / Math.min(linkCount[s], linkCount[t]);
      linkBias[i] = linkCount[s] / (linkCount[s] + linkCount[t]);
    }
    const CHARGE = -40, GRAVITY = 0.075, DECAY = 0.6, ALPHA_MIN = 0.002;
    const ALPHA_DECAY = 1 - Math.pow(ALPHA_MIN, 1 / 320);
    let alpha = 1;
    const gridLimit = 500;  // 超过该节点数时斥力改用网格近似（远处格子按质心计算）
    const cellIds = new Int32Array(N), cellNext = new Int32Array(N);
    function charge() {
      if (N <= gridLimit) {
        for (let i = 0; i < N; i++) {
          for (let j = i + 1; j < N; j++) {
            let dx = X[j] - X[i], dy = Y[j] - Y[i];
            let l = dx * dx + dy * dy;
            if (l < 1) { dx = (i % 7) - 3 || 1; dy = (j % 5) - 2 || 1; l = dx * dx + dy * dy; }
            const w = CHARGE * alpha / l;
            VX[i] += dx * w; VY[i] += dy * w;
            VX[j] -= dx * w; VY[j] -= dy * w;
          }
        }
        return;
      }
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (let i = 0; i < N; i++) {
        if (X[i] < minX) minX = X[i]; if (X[i] > maxX) maxX = X[i];
        if (Y[i] < minY) minY = Y[i]; if (Y[i] > maxY) maxY = Y[i];
      }
      const G = Math.max(4, Math.ceil(Math.sqrt(N / 3)));
      const sx = (maxX - minX) / G + 1e-6, sy = (maxY - minY) / G + 1e-6;
      const cells = G * G;
      const head = new Int32Array(cells).fill(-1);
      const mass = new Float64Array(cells), mx = new Float64Array(cells), my = new Float64Array(cells);
      for (let i = 0; i < N; i++) {
        const cx = Math.min(G - 1, (X[i] - minX) / sx | 0), cy = Math.min(G - 1, (Y[i] - minY) / sy | 0);
        const c = cy * G + cx;
        cellIds[i] = c;
        cellNext[i] = head[c];
        head[c] = i;
        mass[c]++; mx[c] += X[i]; my[c] += Y[i];
      }
      for (let c = 0; c < cells; c++) if (mass[c]) { mx[c] /= mass[c]; my[c] /= mass[c]; }
      for (let i = 0; i < N; i++) {
        const c = cellIds[i], cx = c % G, cy = (c / G) | 0;
        let fx = 0, fy = 0;
        for (let d = 0; d < cells; d++) {
          if (!mass[d]) continue;
          const dx0 = (d % G) - cx, dy0 = ((d / G) | 0) - cy;
          if (dx0 >= -1 && dx0 <= 1 && dy0 >= -1 && dy0 <= 1) {
            for (let j = head[d]; j !== -1; j = cellNext[j]) {
              if (j === i) continue;
              let dx = X[j] - X[i], dy = Y[j] - Y[i];
              let l = dx * dx + dy * dy;
              if (l < 1) { dx = (i % 7) - 3 || 1; dy = (j % 5) - 2 || 1; l = dx * dx + dy * dy; }
              fx += dx / l; fy += dy / l;
            }
          } else {
            const dx = mx[d] - X[i], dy = my[d] - Y[i];
            const l = dx * dx + dy * dy;
            fx += dx * mass[d] / l; fy += dy * mass[d] / l;
          }
        }
        VX[i] += fx * CHARGE * alpha; VY[i] += fy * CHARGE * alpha;
      }
    }
    function tick() {
      for (let i = 0; i < E; i++) {
        const s = ES[i], t = ET[i];
        let dx = X[t] + VX[t] - X[s] - VX[s], dy = Y[t] + VY[t] - Y[s] - VY[s];
        let l = Math.sqrt(dx * dx + dy * dy) || 1e-3;
        l = (l - linkDistance[i]) / l * alpha * linkStrength[i];
        dx *= l; dy *= l;
        VX[t] -= dx * linkBias[i]; VY[t] -= dy * linkBias[i];
        VX[s] += dx * (1 - linkBias[i]); VY[s] += dy * (1 - linkBias[i]);
      }
      charge();
      for (let i = 0; i < N; i++) {
        VX[i] -= X[i] * GRAVITY * alpha; VY[i] -= Y[i] * GRAVITY * alpha;
        VX[i] *= DECAY; VY[i] *= DECAY;
        X[i] += VX[i]; Y[i] += VY[i];
      }
      alpha += (0 - alpha) * ALPHA_DECAY;
    }
    const settled = () => alpha < ALPHA_MIN;

    // ---- 视图状态 ----
    let width = 0, height = 0, dpr = 1;
    const view = {zoom: 1, x: 0, y: 0};       // 屏幕 = 世界 × zoom + (x, y)
    let target = null;                         // 相机动画目标
    let fitZoom = 1;                           // 「适应视图」时的缩放，作为缩放百分比与标签阈值的基准
    let autoFit = true;                        // 用户操作前持续跟随布局适应视图
    const hidden = new Uint8Array(N);
    let selected = -1, hover = -1;
    let lit = null;                            // 当前点亮的节点集合（Uint8Array）或 null
    let litFocus = -1;
    let dim = 0;                               // 0..1，未点亮部分的变暗程度（渐变）
    const review = nodes.map(node => node.review_role || null);
    const hasReview = review.some(Boolean);
    const DX = new Float64Array(N), DY = new Float64Array(N);   // 带漂移的绘制坐标
    const pulses = [];

    function selectedTopic() {
      const id = topicSelect?.value;
      return id && index.has(id) ? index.get(id) : null;
    }
    function topicMembers(t) {
      const set = new Uint8Array(N);
      set[t] = 1;
      const id = nodes[t].id;
      nodes.forEach((node, i) => { if ((node.topics || []).includes(id)) set[i] = 1; });
      return set;
    }
    function updateLit() {
      const focus = hover >= 0 ? hover : selected;
      litFocus = focus >= 0 && !hidden[focus] ? focus : -1;
      if (litFocus >= 0) {
        lit = new Uint8Array(N);
        lit[litFocus] = 1;
        for (const j of neighbors[litFocus]) lit[j] = 1;
      } else if (selectedTopic() !== null) {
        lit = topicMembers(selectedTopic());
      } else if (hasReview) {
        lit = Uint8Array.from(review, role => role ? 1 : 0);
      } else lit = null;
      requestDraw();
    }

    function bounds(set) {
      let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
      for (let i = 0; i < N; i++) {
        if (hidden[i] || (set && !set[i])) continue;
        left = Math.min(left, X[i] - radius[i]); right = Math.max(right, X[i] + radius[i]);
        top = Math.min(top, Y[i] - radius[i]); bottom = Math.max(bottom, Y[i] + radius[i]);
      }
      return left === Infinity ? null : {left, right, top, bottom};
    }
    function fitFor(set) {
      const box = bounds(set);
      if (!box || !width) return null;
      const pad = Math.min(56, width / 8);
      const zoom = Math.min(width > 520 ? 2.4 : 1.8,
        (width - 2 * pad) / Math.max(40, box.right - box.left),
        (height - 2 * pad) / Math.max(40, box.bottom - box.top));
      return {zoom, x: width / 2 - (box.left + box.right) / 2 * zoom,
        y: height / 2 - (box.top + box.bottom) / 2 * zoom};
    }
    function fitView(animate = true) {
      if (renderer.fit) { renderer.fit(animate); return; }
      const goal = fitFor(null);
      if (!goal) return;
      fitZoom = goal.zoom;
      moveTo(goal, animate);
    }
    function moveTo(goal, animate = true) {
      if (!animate || calm()) {
        Object.assign(view, goal);
        target = null;
      } else target = goal;
      updateZoomLabel();
      requestDraw();
    }
    const minZoom = () => fitZoom * 0.35, maxZoom = () => Math.max(fitZoom * 14, 4);
    function zoomAt(px, py, factor) {
      autoFit = false;
      target = null;
      const zoom = Math.max(minZoom(), Math.min(maxZoom(), view.zoom * factor));
      view.x = px - (px - view.x) * zoom / view.zoom;
      view.y = py - (py - view.y) * zoom / view.zoom;
      view.zoom = zoom;
      updateZoomLabel();
      requestDraw();
    }
    function updateZoomLabel() {
      const zoom = target ? target.zoom : view.zoom;
      $("graph-zoom-level").textContent = `${Math.round(zoom / fitZoom * 100)}%`;
    }

    // ---- 渲染 ----
    function resize() {
      const rect = host.getBoundingClientRect();
      const w = Math.max(1, Math.round(rect.width)), h = Math.max(1, Math.round(rect.height));
      const ratio = Math.min(window.devicePixelRatio || 1, 2.5);
      if (w === width && h === height && ratio === dpr) return;
      if (width && !autoFit) { view.x += (w - width) / 2; view.y += (h - height) / 2; }
      const firstRatio = ratio !== dpr;
      width = w; height = h; dpr = ratio;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      renderer.resize(w, h, dpr);
      if (firstRatio || !dust.length) dust = [dustTile(220, 150, 7, 0.3), dustTile(360, 60, 11, 0.6)];
      const goal = fitFor(null);
      if (goal) fitZoom = goal.zoom;
      if (autoFit) fitView(false);
      requestDraw();
    }

    let raf = 0, lastDraw = 0, drawPending = false;
    function requestDraw() {
      // 接管整个画面的渲染器（三维）自带渲染循环，这里只通知它刷新外观。
      if (renderer.takeover) { renderer.invalidate(); return; }
      drawPending = true;
      if (!raf && !document.hidden) raf = requestAnimationFrame(frame);
    }
    function animating() {
      return !settled() || target !== null || (!calm() && visibleOnScreen);
    }

    function frame(now) {
      raf = 0;
      if (document.hidden) return;
      const busy = !settled() || target !== null || Math.abs(dim - (lit ? 1 : 0)) > 0.01 || pointerActive;
      // 布局稳定后只剩呼吸与脉冲，降到约 30 fps 以节省电量。
      if (!busy && !drawPending && now - lastDraw < 32) {
        raf = requestAnimationFrame(frame);
        return;
      }
      drawPending = false;
      if (!settled()) {
        if (calm()) { while (!settled()) tick(); }
        else {
          // 每帧最多 3 步，让星图在约 1–2 秒内缓缓聚拢；大图受 9 ms 预算限制。
          const budget = performance.now() + 9;
          let steps = 0;
          do { tick(); steps++; } while (!settled() && steps < 3 && performance.now() < budget);
        }
        if (autoFit) {
          const goal = fitFor(null);
          if (goal) {
            fitZoom = goal.zoom;
            const k = calm() ? 1 : 0.12;
            view.zoom += (goal.zoom - view.zoom) * k;
            view.x += (goal.x - view.x) * k;
            view.y += (goal.y - view.y) * k;
            updateZoomLabel();
          }
        }
      }
      if (target) {
        const k = 0.16;
        view.zoom += (target.zoom - view.zoom) * k;
        view.x += (target.x - view.x) * k;
        view.y += (target.y - view.y) * k;
        if (Math.abs(target.zoom - view.zoom) / target.zoom < 0.002
          && Math.abs(target.x - view.x) < 0.5 && Math.abs(target.y - view.y) < 0.5) {
          Object.assign(view, target);
          target = null;
        }
      }
      const goalDim = lit ? 1 : 0;
      dim = calm() ? goalDim : dim + (goalDim - dim) * 0.2;
      draw(now / 1000);
      lastDraw = now;
      if (animating() || Math.abs(dim - goalDim) > 0.01) raf = requestAnimationFrame(frame);
    }

    // ---- 渲染层 ----
    // 主体（夜空、星云、边、节点、脉冲）由可替换的渲染器绘制；光环、标签与悬停提示始终画在 2D 画布上。
    // 共享的外观计算放在下面几个函数里，Canvas 与 WebGL 渲染器得到一致的颜色、透明度与尺寸。
    const crowd = N > 700 ? 0.9 : 1;
    const look = {r: 0, a: 0, color: null, alpha: 0, width: 1};
    function nodeLook(i, t, still, sizeScale) {
      let r = Math.max(0.9, radius[i] * sizeScale);
      let a = crowd;
      if (!still) {
        const b = Math.sin(t * breath[i] + phase[i]);
        a *= 0.84 + 0.16 * b;
        r *= 1 + 0.05 * b;
      }
      if (lit && !lit[i]) a *= 1 - dim * 0.8;
      else if (lit && i === litFocus) r *= 1 + 0.25 * dim;
      if (isTopic[i]) a = Math.min(1, a * 1.15);
      look.r = r;
      look.a = a;
      return look;
    }
    function edgeLit(s, d) {
      return lit && lit[s] && lit[d] && (litFocus < 0 || s === litFocus || d === litFocus);
    }
    function edgeLook(e) {
      const s = ES[e], d = ET[e];
      if (hidden[s] || hidden[d]) return null;
      const base = EK[e] ? 0.075 : 0.2;
      if (edgeLit(s, d)) {
        look.color = litFocus >= 0 ? colors[litFocus] : colors[s] === colors[d] ? colors[s] : palette.edge;
        const strong = litFocus >= 0 ? (EK[e] ? 0.28 : 0.6) : (EK[e] ? 0.14 : 0.36);
        look.alpha = strong * dim + base * (1 - dim);
        look.width = litFocus >= 0 ? 1.6 : 1.2;
      } else {
        look.color = colors[s] === colors[d] ? colors[s] : palette.edge;
        look.alpha = base * (1 - dim * 0.82);
        look.width = 1;
      }
      return look;
    }
    const lineWidth = () => Math.max(0.45, Math.min(1.1, 0.7 * Math.sqrt(view.zoom / fitZoom)));
    // 星云：每个主题成员分布处一团极淡的光（按主题着色时用主题色）；返回屏幕坐标。
    function nebulae() {
      const zoom = view.zoom, byTopic = colorMode() === "topic";
      const T = topicOrder.length;
      const tCount = new Float64Array(T), tX = new Float64Array(T), tY = new Float64Array(T), tS = new Float64Array(T);
      for (let i = 0; i < N; i++) {
        const k = homeRank[i];
        if (k < 0 || hidden[i]) continue;
        tCount[k]++; tX[k] += DX[i]; tY[k] += DY[i];
      }
      for (let k = 0; k < T; k++) if (tCount[k]) { tX[k] /= tCount[k]; tY[k] /= tCount[k]; }
      for (let i = 0; i < N; i++) {
        const k = homeRank[i];
        if (k < 0 || hidden[i]) continue;
        tS[k] += (DX[i] - tX[k]) ** 2 + (DY[i] - tY[k]) ** 2;
      }
      const list = [];
      for (let k = 0; k < T; k++) {
        const id = topicOrder[k], tIndex = index.get(id);
        const count = tCount[k];
        if (hidden[tIndex] || count < 3) continue;
        let strength = byTopic ? 0.15 : 0.07;
        if (lit && !lit[tIndex]) strength *= 1 - dim * 0.7;
        list.push({x: tX[k] * zoom + view.x, y: tY[k] * zoom + view.y,
          r: Math.sqrt(tS[k] / count) * zoom * 2.2 + 30,
          color: byTopic ? topicColor(id) : palette.kind.concept, strength});
      }
      return list;
    }
    // 沿边流动的微弱脉冲（神经元激活感）：生成、过期，并返回当前可见的脉冲。
    function livePulses(t) {
      const limit = Math.max(2, Math.min(28, Math.round((linkEdges || E) * 0.035)));
      const rand = Math.random;
      while (pulses.length < limit && E && rand() < 0.08) {
        const e = rand() * E | 0;
        if (EK[e] && linkEdges && rand() < 0.85) continue;
        if (hidden[ES[e]] || hidden[ET[e]]) continue;
        pulses.push({e, forward: rand() < 0.5, start: t, duration: 2.2 + rand() * 2.4, strength: 0.55});
      }
      const live = [];
      for (let p = pulses.length - 1; p >= 0; p--) {
        const pulse = pulses[p];
        const progress = (t - pulse.start) / pulse.duration;
        if (progress >= 1 || progress < 0) { pulses.splice(p, 1); continue; }
        const from = pulse.forward ? ES[pulse.e] : ET[pulse.e];
        const to = pulse.forward ? ET[pulse.e] : ES[pulse.e];
        if (hidden[from] || hidden[to]) continue;
        let a = Math.sin(Math.PI * progress) * pulse.strength;
        if (lit && !(lit[from] && lit[to])) a *= 1 - dim * 0.85;
        if (a >= 0.01) live.push({from, to, progress, a});
      }
      return live;
    }

    // 默认渲染器：Canvas 2D，与上一版行为一致。
    const canvasRenderer = {
      name: "canvas",
      separate: false,
      resize() {},
      draw(t, still) {
        const zoom = view.zoom;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.globalCompositeOperation = "source-over";
        ctx.globalAlpha = 1;
        // 夜空底色
        const sky = ctx.createRadialGradient(width * 0.5, height * 0.42, 0, width * 0.5, height * 0.5, Math.hypot(width, height) * 0.62);
        sky.addColorStop(0, rgba(mix(palette.shade, [40, 52, 110], 0.32), 1));
        sky.addColorStop(1, rgba(palette.shade, 1));
        ctx.fillStyle = sky;
        ctx.fillRect(0, 0, width, height);
        // 星尘（视差）
        dust.forEach((tile, layer) => {
          const size = tile.width / dpr, depth = layer ? 0.22 : 0.08;
          const pattern = ctx.createPattern(tile, "repeat");
          pattern.setTransform(new DOMMatrix([1 / dpr, 0, 0, 1 / dpr, 0, 0]));
          const ox = ((view.x * depth) % size + size) % size, oy = ((view.y * depth) % size + size) % size;
          ctx.save();
          ctx.translate(ox - size, oy - size);
          ctx.fillStyle = pattern;
          ctx.globalAlpha = still ? 0.8 : 0.72 + 0.08 * Math.sin(t * 0.4 + layer * 2);
          ctx.fillRect(0, 0, width + size, height + size);
          ctx.restore();
        });
        ctx.globalAlpha = 1;
        const sx = i => DX[i] * zoom + view.x, sy = i => DY[i] * zoom + view.y;

        ctx.globalCompositeOperation = "lighter";
        for (const cloud of nebulae()) {
          const glow = ctx.createRadialGradient(cloud.x, cloud.y, 0, cloud.x, cloud.y, cloud.r);
          glow.addColorStop(0, rgba(cloud.color, cloud.strength));
          glow.addColorStop(0.5, rgba(cloud.color, cloud.strength * 0.4));
          glow.addColorStop(1, rgba(cloud.color, 0));
          ctx.fillStyle = glow;
          ctx.fillRect(cloud.x - cloud.r, cloud.y - cloud.r, cloud.r * 2, cloud.r * 2);
        }
        ctx.globalCompositeOperation = "source-over";

        // 边：极细、低透明度；主题归属边更淡
        const line = lineWidth();
        const dimEdge = 1 - dim * 0.82;
        ctx.lineWidth = line;
        for (const group of edgeGroups) {
          for (const kind of ["topic", "link"]) {
            const list = group[kind];
            if (!list.length) continue;
            ctx.beginPath();
            for (const e of list) {
              const s = ES[e], d = ET[e];
              if (hidden[s] || hidden[d] || edgeLit(s, d)) continue;
              ctx.moveTo(sx(s), sy(s));
              ctx.lineTo(sx(d), sy(d));
            }
            ctx.strokeStyle = rgba(group.color, (kind === "topic" ? 0.075 : 0.2) * dimEdge);
            ctx.stroke();
          }
        }
        // 点亮的边
        if (lit) {
          for (let e = 0; e < E; e++) {
            const s = ES[e], d = ET[e];
            if (hidden[s] || hidden[d] || !edgeLit(s, d)) continue;
            const style = edgeLook(e);
            ctx.lineWidth = line * style.width;
            ctx.strokeStyle = rgba(style.color, style.alpha);
            ctx.beginPath();
            ctx.moveTo(sx(s), sy(s));
            ctx.lineTo(sx(d), sy(d));
            ctx.stroke();
          }
        }

        // 节点
        ctx.globalCompositeOperation = "lighter";
        const sizeScale = Math.pow(zoom, 0.62);
        for (let o = N - 1; o >= 0; o--) {
          const i = rank[o];
          if (hidden[i]) continue;
          const x = sx(i), y = sy(i);
          const halo = Math.max(0.9, radius[i] * sizeScale) * HALO * 1.06;
          if (x < -halo || y < -halo || x > width + halo || y > height + halo) continue;
          const {r, a} = nodeLook(i, t, still, sizeScale);
          ctx.globalAlpha = a;
          const size = r * HALO;
          ctx.drawImage(sprite(colors[i]), x - size, y - size, size * 2, size * 2);
        }
        ctx.globalAlpha = 1;
        if (!still) {
          const r = Math.max(1.1, 1.5 * sizeScale);
          for (const {from, to, progress, a} of livePulses(t)) {
            const image = sprite(colors[from]);
            for (let k = 0; k < 4; k++) {
              const q = Math.max(0, progress - k * 0.025);
              const x = sx(from) + (sx(to) - sx(from)) * q, y = sy(from) + (sy(to) - sy(from)) * q;
              ctx.globalAlpha = a * (1 - k * 0.24);
              const size = r * HALO * (1 - k * 0.15);
              ctx.drawImage(image, x - size, y - size, size * 2, size * 2);
            }
          }
          ctx.globalAlpha = 1;
        }
        ctx.globalCompositeOperation = "source-over";
      },
    };
    let renderer = canvasRenderer;
    let renderNote = "";

    function draw(t) {
      const still = calm();
      const zoom = view.zoom;
      // 绘制坐标：布局坐标加上缓慢漂移（静止模式下不漂移）
      const amp = still ? 0 : 1.6;
      for (let i = 0; i < N; i++) {
        DX[i] = X[i] + amp * Math.sin(t * drift[i] + phase[i]);
        DY[i] = Y[i] + amp * Math.cos(t * drift[i] * 0.83 + phase[i] * 1.7);
      }
      renderer.draw(t, still);
      if (renderer.separate) {
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.globalCompositeOperation = "source-over";
        ctx.globalAlpha = 1;
        ctx.clearRect(0, 0, width, height);
      }
      const sx = i => DX[i] * zoom + view.x, sy = i => DY[i] * zoom + view.y;
      const sizeScale = Math.pow(zoom, 0.62);

      // 光环：回顾材料（实线）/ 引用材料的知识页（虚线）/ 选中节点
      ctx.lineWidth = 1.3;
      for (let i = 0; i < N; i++) {
        if (hidden[i] || (!review[i] && i !== selected)) continue;
        const r = Math.max(4, radius[i] * sizeScale * 1.8) + 3;
        ctx.strokeStyle = rgba(i === selected ? WHITE : palette.label, i === selected ? 0.9 : 0.85);
        ctx.setLineDash(review[i] === "evidence" && i !== selected ? [3, 3] : []);
        ctx.beginPath();
        ctx.arc(sx(i), sy(i), r, 0, Math.PI * 2);
        ctx.stroke();
        if (review[i] && i === selected) {
          ctx.setLineDash(review[i] === "evidence" ? [3, 3] : []);
          ctx.beginPath();
          ctx.arc(sx(i), sy(i), r + 4, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
      ctx.setLineDash([]);
      drawLabels(sx, sy, sizeScale);
    }

    function activate(i) {
      // 悬停时沿相连边各发一枚稍亮的脉冲，制造「激活」感；数量有限。
      if (calm() || i < 0) return;
      const now = performance.now() / 1000;
      incident[i].slice(0, 10).forEach(e => {
        pulses.push({e, forward: ES[e] === i, start: now, duration: 1.1 + Math.random() * 0.5, strength: 0.9});
      });
    }

    const labelWidth = new Map();
    function measure(text, font) {
      const key = `${font}|${text}`;
      let w = labelWidth.get(key);
      if (w === undefined) { ctx.font = font; w = ctx.measureText(text).width; labelWidth.set(key, w); }
      return w;
    }
    const FONT = 'ui-sans-serif, -apple-system, "PingFang SC", "Segoe UI", sans-serif';
    function clip(text, max) {
      return text.length > max ? `${text.slice(0, max - 1)}…` : text;
    }
    // 标签阈值以「适应视图」为 100%：≥100% 显示主题名，≥220% 加上枢纽页面，≥380% 显示全部（仍按避让过滤）。
    function drawLabels(sx, sy, sizeScale) {
      const k = view.zoom / fitZoom;
      const occupied = [];
      const placed = [];
      function place(i, strong) {
        if (hidden[i] || i === hover) return;  // 悬停节点由提示框显示标题
        const topic = isTopic[i];
        const font = `${topic || strong ? 600 : 400} ${topic ? 12 : 11}px ${FONT}`;
        const text = clip(nodes[i].label, topic ? 22 : 18);
        const w = measure(text, font);
        const x = sx(i), y = sy(i) + Math.max(4, radius[i] * sizeScale) + 5;
        const box = {left: x - w / 2 - 3, right: x + w / 2 + 3, top: y - 2, bottom: y + 15};
        if (box.right < 0 || box.left > width || box.top > height || box.bottom < 0) return;
        if (!strong && occupied.some(o => box.left < o.right && box.right > o.left && box.top < o.bottom && box.bottom > o.top)) return;
        occupied.push(box);
        placed.push({i, text, font, x, y, strong});
      }
      if (litFocus >= 0) {
        place(litFocus, true);
        [...neighbors[litFocus]].sort((a, b) => rankOf[a] - rankOf[b]).forEach(j => place(j, false));
      } else {
        const limit = k >= 3.8 ? Infinity : k >= 2.2 ? 40 : 14;
        for (const i of rank) {
          if (placed.length >= limit) break;
          if (lit && !lit[i]) continue;
          const eligible = isTopic[i] ? k >= 0.9 || lit : nodes[i].degree >= hubDegree ? k >= 2.2 : k >= 3.8;
          if (eligible || (lit && k >= 1.6)) place(i, false);
        }
      }
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.lineJoin = "round";
      for (const {i, text, font, x, y, strong} of placed) {
        ctx.font = font;
        ctx.lineWidth = 3;
        ctx.strokeStyle = rgba(palette.shade, 0.85);
        ctx.strokeText(text, x, y);
        const tint = isTopic[i] ? mix(colors[i], WHITE, 0.45) : palette.label;
        ctx.fillStyle = rgba(tint, strong ? 1 : isTopic[i] ? 0.92 : 0.8);
        ctx.fillText(text, x, y);
      }
      // 悬停提示：标题 + 类别（不参与避让）
      if (hover >= 0 && !hidden[hover]) {
        const node = nodes[hover];
        const title = clip(node.label, 40), sub = kinds[node.type] || node.type;
        const titleFont = `600 13px ${FONT}`, subFont = `400 11px ${FONT}`;
        const w = Math.max(measure(title, titleFont), measure(sub, subFont)) + 20;
        let x = sx(hover) + 14, y = sy(hover) - 46;
        if (x + w > width - 6) x = sx(hover) - 14 - w;
        if (y < 6) y = sy(hover) + 14;
        ctx.fillStyle = rgba(palette.shade, 0.88);
        ctx.strokeStyle = rgba(colors[hover], 0.55);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect ? ctx.roundRect(x, y, w, 40, 7) : ctx.rect(x, y, w, 40);
        ctx.fill();
        ctx.stroke();
        ctx.textAlign = "left";
        ctx.font = titleFont;
        ctx.fillStyle = rgba(WHITE, 0.96);
        ctx.fillText(title, x + 10, y + 6);
        ctx.font = subFont;
        ctx.fillStyle = rgba(mix(colors[hover], WHITE, 0.35), 0.9);
        ctx.fillText(sub, x + 10, y + 23);
      }
    }

    // ---- 命中检测与指针交互 ----
    function hit(px, py) {
      const sizeScale = Math.pow(view.zoom, 0.62);
      let best = -1, bestDist = Infinity;
      for (let i = 0; i < N; i++) {
        if (hidden[i]) continue;
        const dx = DX[i] * view.zoom + view.x - px, dy = DY[i] * view.zoom + view.y - py;
        const reach = Math.max(9, radius[i] * sizeScale * 1.6);
        const d = dx * dx + dy * dy;
        if (d <= reach * reach && d < bestDist) { best = i; bestDist = d; }
      }
      return best;
    }
    function setHover(i) {
      if (i === hover) return;
      hover = i;
      canvas.style.cursor = i >= 0 ? "pointer" : "";
      activate(i);
      updateLit();
    }
    const pointers = new Map();
    let pointerActive = false, moved = false, downAt = null, pinch = null;
    const local = event => {
      const rect = canvas.getBoundingClientRect();
      return {x: event.clientX - rect.left, y: event.clientY - rect.top};
    };
    canvas.addEventListener("pointerdown", event => {
      canvas.setPointerCapture(event.pointerId);
      pointers.set(event.pointerId, local(event));
      pointerActive = true;
      moved = false;
      downAt = local(event);
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = {dist: Math.hypot(a.x - b.x, a.y - b.y)};
      }
      canvas.classList.add("dragging");
    });
    canvas.addEventListener("pointermove", event => {
      const p = local(event);
      if (!pointers.has(event.pointerId)) {
        if (event.pointerType === "mouse") setHover(hit(p.x, p.y));
        return;
      }
      const last = pointers.get(event.pointerId);
      pointers.set(event.pointerId, p);
      if (pointers.size === 2 && pinch) {
        const [a, b] = [...pointers.values()];
        const dist = Math.hypot(a.x - b.x, a.y - b.y);
        zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, dist / (pinch.dist || dist));
        pinch.dist = dist;
        moved = true;
        return;
      }
      if (Math.hypot(p.x - downAt.x, p.y - downAt.y) > 4) moved = true;
      if (moved) {
        autoFit = false;
        target = null;
        view.x += p.x - last.x;
        view.y += p.y - last.y;
        if (hover >= 0) setHover(-1);
        requestDraw();
      }
    });
    function release(event) {
      if (!pointers.has(event.pointerId)) return;
      const p = local(event);
      const single = pointers.size === 1;
      pointers.delete(event.pointerId);
      if (pointers.size < 2) pinch = null;
      if (!pointers.size) { pointerActive = false; canvas.classList.remove("dragging"); }
      if (single && !moved && event.type === "pointerup") {
        const i = hit(p.x, p.y);
        if (i >= 0) choose(nodes[i].id, false);
        else clearSelection();
      }
    }
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("pointerleave", event => { if (event.pointerType === "mouse") setHover(-1); });
    canvas.addEventListener("wheel", event => {
      event.preventDefault();
      const p = local(event);
      const delta = event.deltaY * (event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? 400 : 1);
      zoomAt(p.x, p.y, Math.exp(-Math.max(-300, Math.min(300, delta)) * 0.0016));
    }, {passive: false});
    const zoomBy = factor => {
      if (renderer.zoomBy) { renderer.zoomBy(factor); return; }
      autoFit = false;
      const zoom = Math.max(minZoom(), Math.min(maxZoom(), (target || view).zoom * factor));
      const base = target || view;
      const cx = width / 2, cy = height / 2;
      moveTo({zoom, x: cx - (cx - base.x) * zoom / base.zoom, y: cy - (cy - base.y) * zoom / base.zoom});
    };
    $("graph-zoom-in").addEventListener("click", () => zoomBy(1.4));
    $("graph-zoom-out").addEventListener("click", () => zoomBy(1 / 1.4));

    // ---- 侧栏：定位与详情 ----
    function updateLocation(value, name = "focus") {
      const url = new URL(location.href);
      if (value) url.searchParams.set(name, value);
      else url.searchParams.delete(name);
      // 保留 drafts=1 等其他参数。
      history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
    function filterPicker() {
      const query = $("node-search").value.trim().toLocaleLowerCase();
      const fragment = document.createDocumentFragment();
      let matches = 0;
      for (const node of nodes) {
        if (!searchTerms.get(node.id).includes(query)) continue;
        const option = document.createElement("option");
        option.value = node.id;
        option.textContent = `${node.label} · ${kinds[node.type] || node.type}`;
        option.title = option.textContent;
        option.selected = selected >= 0 && node.id === nodes[selected].id;
        fragment.append(option);
        matches++;
      }
      if (!matches) {
        const option = document.createElement("option");
        option.textContent = "没有匹配名称 / 别名的页面";
        option.disabled = true;
        fragment.append(option);
      }
      picker.replaceChildren(fragment);
      if (![...picker.options].some(option => option.selected)) picker.selectedIndex = -1;
      $("node-results").textContent = `${matches} 个匹配 · 列表包含筛选隐藏的页面，同名可打开页面核对来源。`;
    }
    function updateStatus() {
      let shown = 0, links = 0;
      for (let i = 0; i < N; i++) if (!hidden[i]) shown++;
      for (let e = 0; e < E; e++) if (!hidden[ES[e]] && !hidden[ET[e]]) links++;
      const topic = selectedTopic();
      let text = `${shown} / ${N} 个节点 · ${links} 条连接`;
      if (topic !== null) text = `主题：${nodes[topic].label} · ${text}`;
      if (hasReview) text += ` · 回顾高亮 ${review.filter(Boolean).length} 个`;
      if (selected >= 0 && hidden[selected]) text += " · 选中节点被当前筛选隐藏";
      if (renderNote) text += ` · ${renderNote}`;
      status.textContent = text;
      status.title = text;
      $("graph-filter-empty").hidden = shown !== 0;
    }
    function updateVisibility() {
      const types = new Set(typeFilters.filter(el => el.checked).map(el => el.value));
      nodes.forEach((node, i) => { hidden[i] = types.has(node.type) ? 0 : 1; });
      updateStatus();
      updateLit();
    }
    function clearSelection() {
      selected = -1;
      $("node-detail").hidden = true;
      $("node-placeholder").hidden = false;
      picker.selectedIndex = -1;
      updateLocation(null);
      updateStatus();
      updateLit();
    }
    function focusOn(i) {
      if (renderer.focus) { renderer.focus(i); return; }
      autoFit = false;
      const zoom = Math.max(view.zoom, fitZoom * 2.4);
      moveTo({zoom, x: width / 2 - X[i] * zoom, y: height / 2 - Y[i] * zoom});
    }
    function choose(id, center = true) {
      if (!index.has(id)) return;
      const i = index.get(id);
      const node = nodes[i];
      selected = i;
      $("node-detail").hidden = false;
      $("node-placeholder").hidden = true;
      $("node-title").textContent = node.label;
      $("node-kind").textContent = kinds[node.type] || node.type;
      $("node-aliases").textContent = node.aliases.length ? `别名：${node.aliases.join("、")}` : "暂无别名";
      const syncStatus = {withdrawn: "来源材料已回收", unsupported: "无有效来源，待复核", review: "部分来源待复核"}[node.material_sync_status];
      $("node-state").textContent = `${syncStatus ? syncStatus + " · " : ""}${knowledgeStatus[node.knowledge_status] || "知识页"}`;
      $("node-open").href = node.url;
      $("node-local").href = `${node.url}#local-graph`;
      const sources = $("node-sources");
      sources.replaceChildren();
      const sourceIds = new Set(node.sources);
      if (node.material_id) sourceIds.add(node.material_id);
      for (const sid of sourceIds) {
        const link = document.createElement("a");
        link.className = "fb";
        const destination = node.source_links?.[sid];
        link.href = destination?.href || `/item/${encodeURIComponent(sid)}`;
        if (destination?.external) {
          link.target = "_blank";
          link.rel = "noopener noreferrer";
        }
        link.textContent = (node.source_titles || {})[sid] || "来源材料";
        sources.append(link);
      }
      if (!sourceIds.size) sources.textContent = "未记录来源材料。";
      const adjacent = [...neighbors[i]].sort((a, b) => rankOf[a] - rankOf[b]);
      $("node-neighbor-count").textContent = adjacent.length;
      const links = document.createDocumentFragment();
      for (const j of adjacent) {
        const record = nodes[j];
        const edge = edgeRecords.get(edgeKey(node.id, record.id));
        const button = document.createElement("button");
        button.type = "button";
        button.className = "fb neighbor";
        const title = document.createElement("span");
        title.className = "neighbor-title";
        title.textContent = record.label;
        const kind = document.createElement("span");
        kind.className = "neighbor-kind";
        kind.textContent = `${kinds[record.type] || record.type}${edge?.kind === "topic" ? " · 主题归属" : ""}`;
        button.append(title, kind);
        for (const reason of edge?.reasons || []) {
          const reasonLine = document.createElement("span");
          reasonLine.className = "neighbor-reason";
          reasonLine.textContent = reason.text;
          button.append(reasonLine);
        }
        button.addEventListener("click", () => choose(record.id));
        links.append(button);
      }
      $("node-neighbors").replaceChildren(links);
      if (!adjacent.length) $("node-neighbors").textContent = "孤立页面：暂无直接链接。";
      filterPicker();
      updateLocation(id);
      updateStatus();
      updateLit();
      if (center && !hidden[i]) focusOn(i);
    }

    picker.addEventListener("change", () => choose(picker.value));
    $("node-search").addEventListener("input", filterPicker);
    $("node-search").addEventListener("keydown", event => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      const option = [...picker.options].find(option => !option.disabled);
      if (option) choose(option.value);
    });
    $("graph-fit").addEventListener("click", () => { autoFit = false; fitView(); });
    $("graph-reset").addEventListener("click", () => {
      typeFilters.forEach(el => { el.checked = true; });
      if (topicSelect) {
        topicSelect.value = "";
        colorInputs.forEach(el => { el.checked = el.value === "topic"; });
        updateLocation(null, "topic");
        updateLocation(null, "color");
      }
      $("node-search").value = "";
      filterPicker();
      updateVisibility();
      applyColors();
      clearSelection();
      fitView();
    });
    typeFilters.forEach(el => el.addEventListener("change", updateVisibility));
    topicSelect?.addEventListener("change", () => {
      updateLocation(topicSelect.value, "topic");
      applyColors();
      updateStatus();
      updateLit();
      const topic = selectedTopic();
      autoFit = false;
      if (topic !== null && renderer.fitSet) renderer.fitSet(topicMembers(topic));
      else if (topic !== null) {
        const goal = fitFor(topicMembers(topic));
        if (goal) moveTo({...goal, zoom: Math.min(goal.zoom, fitZoom * 3)});
      } else fitView();
    });
    colorInputs.forEach(el => el.addEventListener("change", () => {
      updateLocation(colorMode() === "kind" ? "kind" : null, "color");
      applyColors();
    }));
    document.addEventListener("secondbrain:themechange", () => {
      readPalette();
      sprites.clear();
      applyColors();
    });

    let visibleOnScreen = true;
    if (typeof IntersectionObserver !== "undefined") {
      new IntersectionObserver(entries => {
        visibleOnScreen = entries.some(entry => entry.isIntersecting);
        if (visibleOnScreen) requestDraw();
      }).observe(host);
    }
    document.addEventListener("visibilitychange", () => { if (!document.hidden) requestDraw(); });
    motionQuery.addEventListener?.("change", requestDraw);
    if (typeof ResizeObserver !== "undefined") new ResizeObserver(resize).observe(host);
    window.addEventListener("resize", resize);

    readPalette();
    // 渲染器切换：默认 3d（三维星系），?render=canvas | gl 为二维。外部渲染器由各自脚本注册到
    // window.SecondBrainGraphRenderers；不可用或初始化失败时回退到 Canvas 并在状态栏说明。
    const scene = {
      N, E, ES, ET, EK, X, Y, DX, DY, radius, isTopic, rank, hidden, nodes, neighbors, HALO, host, canvas, kinds,
      get colors() { return colors; }, get palette() { return palette; }, get view() { return view; },
      get width() { return width; }, get height() { return height; }, get dpr() { return dpr; },
      get fitZoom() { return fitZoom; }, get lit() { return lit; }, get litFocus() { return litFocus; },
      get dim() { return dim; }, get dust() { return dust; }, get hover() { return hover; },
      get selected() { return selected; },
      nodeLook, edgeLook, lineWidth, nebulae, livePulses, topicColor, homeTopic, topicOrder, colorMode,
      calm, requestDraw, setHover, choose: id => choose(id, false), clearSelection,
      fallback(reason) {
        // 运行中失败（如 WebGL 上下文丢失）时切回 Canvas。
        if (renderer === canvasRenderer) return;
        renderer.dispose?.();
        renderer = canvasRenderer;
        renderNote = `${reason}，已回退到 Canvas`;
        host.dataset.renderer = "canvas";
        updateStatus();
        requestDraw();
      },
    };
    const renderMode = new URLSearchParams(location.search).get("render") || "3d";
    if (renderMode !== "canvas") {
      const factory = (window.SecondBrainGraphRenderers || {})[renderMode];
      try {
        renderer = factory ? factory(scene) : null;
      } catch (error) {
        console.warn("graph renderer failed", error);
        renderer = null;
      }
      if (renderer) renderNote = renderer.label || "";
      else {
        renderer = canvasRenderer;
        renderNote = `${renderMode === "3d" ? "三维" : "WebGL "}渲染不可用，已回退到 Canvas`;
      }
    }
    host.dataset.renderer = renderer.name;
    // 先同步跑一段布局（最多约 120 ms），首帧即接近成形，再在动画中继续收敛。
    const warmup = performance.now() + (renderer.takeover ? 0 : calm() ? 1500 : 120);
    while (!settled() && performance.now() < warmup && (calm() || alpha > 0.12)) tick();
    applyColors();
    updateVisibility();
    filterPicker();
    resize();
    const params = new URLSearchParams(location.search);
    const initial = params.get("focus");
    if (initial && index.has(initial)) {
      choose(initial, false);
      autoFit = false;
      while (!settled() && !renderer.takeover) tick();
      if (!renderer.takeover) fitView(false);
      focusOn(index.get(initial));
    } else if (selectedTopic() !== null && renderer.takeover) {
      renderer.fitSet(topicMembers(selectedTopic()));
    } else if (selectedTopic() !== null) {
      while (!settled()) tick();
      fitView(false);
      autoFit = false;
      const goal = fitFor(topicMembers(selectedTopic()));
      if (goal) moveTo({...goal, zoom: Math.min(goal.zoom, fitZoom * 3)}, false);
      if (initial) status.textContent += " · 请求的节点不存在，请按名称重新定位";
    } else if (initial) {
      status.textContent += " · 请求的节点不存在，请按名称重新定位";
    }
    requestDraw();
  }
})();
