// 页面局部图：用 Cytoscape 画当前页 1 跳 / 2 跳邻域，连线可查看关联理由。
// 数据取自 /wiki/graph.json，在前端按 slug 过滤邻域。
(() => {
  "use strict";
  const container = document.querySelector("[data-local-graph]");
  if (!container || typeof cytoscape === "undefined") return;
  const section = container.closest(".local-graph");
  const reasonLine = section.querySelector("[data-local-reason]");
  const tip = section.querySelector(".local-graph-tip");
  const depthButtons = [...section.querySelectorAll("[data-depth]")];
  const slug = container.dataset.slug;
  const LIMIT = 60;  // 超过时按 degree 保留
  const kinds = {topic: "主题", concept: "概念", entity: "实体", paper: "论文", article: "文章与网页", video: "视频", other: "其他资料"};
  let records = new Map(), adjacency = new Map(), edgeList = [];
  let cy = null, depth = 1, summary = "", pinned = null;

  function style() {
    const css = getComputedStyle(document.documentElement);
    const color = name => css.getPropertyValue(name).trim();
    return [
      {selector: "node", style: {"background-color": color("--graph-concept"), width: "data(size)", height: "data(size)",
        label: "data(label)", "font-size": 11, "font-family": "sans-serif", color: color("--fg"),
        "text-valign": "bottom", "text-margin-y": 5, "text-wrap": "ellipsis", "text-max-width": 130,
        "text-outline-color": color("--card"), "text-outline-width": 2, "border-width": 0, "overlay-opacity": 0,
        "transition-property": "opacity", "transition-duration": "120ms"}},
      {selector: "node[type = 'article'], node[type = 'video'], node[type = 'other']", style: {shape: "round-rectangle",
        "background-color": color("--graph-material")}},
      {selector: "node[type = 'paper']", style: {shape: "round-rectangle", "background-color": color("--graph-paper")}},
      {selector: "node[type = 'entity']", style: {shape: "diamond", "background-color": color("--graph-entity")}},
      {selector: "node[type = 'topic']", style: {shape: "hexagon", "background-color": color("--graph-topic")}},
      {selector: "node.hop2", style: {opacity: 0.78, "font-size": 10, color: color("--muted")}},
      {selector: "node.center", style: {"border-width": 3, "border-color": color("--accent"),
        "underlay-color": color("--accent"), "underlay-opacity": 0.16, "underlay-padding": 7, "underlay-shape": "ellipse",
        "font-size": 13, "font-weight": 600, "text-margin-y": 7, "z-index": 10}},
      {selector: "node.lbl-right", style: {"text-halign": "right", "text-valign": "center", "text-margin-x": 6, "text-margin-y": 0}},
      {selector: "node.lbl-left", style: {"text-halign": "left", "text-valign": "center", "text-margin-x": -6, "text-margin-y": 0}},
      {selector: "node.lbl-top", style: {"text-valign": "top", "text-margin-y": -5}},
      {selector: "edge", style: {width: 1.2, "line-color": color("--graph-edge"), "curve-style": "straight",
        opacity: 0.9, "overlay-opacity": 0, "overlay-padding": 6,
        "transition-property": "opacity, width, line-color", "transition-duration": "120ms"}},
      {selector: "edge[?reasoned]", style: {"line-color": color("--accent"), opacity: 0.55, width: 1.7}},
      {selector: "edge[kind = 'topic']", style: {"line-style": "dashed", "line-dash-pattern": [4, 4], width: 1,
        opacity: 0.6}},
      {selector: "edge.side", style: {opacity: 0.22, width: 0.8}},
      {selector: "node.hop2", style: {"min-zoomed-font-size": 8}},
      {selector: ".faded", style: {opacity: 0.12}},
      {selector: "edge.active, edge:selected", style: {width: 3, "line-color": color("--accent"), opacity: 1, "z-index": 5}},
      {selector: "node.active", style: {"underlay-color": color("--accent"), "underlay-opacity": 0.14,
        "underlay-padding": 5, "underlay-shape": "ellipse"}},
    ];
  }

  function neighborhood() {
    // BFS：hop 记录到中心的跳数。
    const hop = new Map([[slug, 0]]);
    let ring = [slug];
    for (let level = 1; level <= depth; level++) {
      const next = [];
      for (const id of ring) for (const other of adjacency.get(id) || []) {
        if (hop.has(other)) continue;
        hop.set(other, level);
        next.push(other);
      }
      ring = next;
    }
    const total = hop.size;
    let kept = [...hop.keys()];
    if (kept.length > LIMIT) {
      kept.sort((a, b) => hop.get(a) - hop.get(b)
        || records.get(b).degree - records.get(a).degree || a.localeCompare(b));
      kept = kept.slice(0, LIMIT);
    }
    return {hop, kept: new Set(kept), total};
  }

  function reasonText(edge) {
    const a = records.get(edge.source), b = records.get(edge.target);
    const pair = `${a.label} — ${b.label}`;
    if (edge.kind === "topic") {
      const [topic, member] = a.type === "topic" ? [a, b] : [b, a];
      return `${member.label} 归属主题「${topic.label}」。`;
    }
    if (!edge.reasons.length) return `${pair}：页面链接，未记录关联理由。`;
    return `${pair}：${edge.reasons.map(reason =>
      `${reason.text}（来自《${records.get(reason.from)?.label || reason.from}》）`).join("；")}`;
  }

  function orient(node, a) {
    // 标签朝外：左右两侧的节点把标签放在外侧，上下两端放在上方 / 下方，减少相邻标签重叠。
    const c = Math.cos(a), s = Math.sin(a);
    node.removeClass("lbl-left lbl-right lbl-top");
    if (c > 0.15) node.addClass("lbl-right");
    else if (c < -0.15) node.addClass("lbl-left");
    else if (s < 0) node.addClass("lbl-top");
  }
  const typeOrder = ["topic", "concept", "entity", "paper", "article", "video", "other"];
  function layout(hop) {
    // 径向布局：中心页居中，1 跳按类别排一圈，2 跳排在外圈并靠近各自的 1 跳上级，减少连线交叉。
    // 横向可用空间更大，圆按容器宽高比拉成椭圆。
    const aspect = Math.max(1, Math.min(2.4, container.clientWidth / Math.max(1, container.clientHeight)));
    const sx = Math.pow(aspect, 0.62), sy = Math.pow(aspect, -0.2);
    const center = cy.getElementById(slug);
    center.position({x: 0, y: 0});
    const ring1 = cy.nodes(".hop1").sort((a, b) =>
      typeOrder.indexOf(a.data("type")) - typeOrder.indexOf(b.data("type"))
      || records.get(b.id()).degree - records.get(a.id()).degree);
    const r1 = Math.max(120, ring1.length * 62 / (2 * Math.PI) / sy);
    const angle = new Map();
    ring1.forEach((node, i) => {
      const a = 2 * Math.PI * i / ring1.length - Math.PI / 2;
      angle.set(node.id(), a);
      orient(node, a);
      node.position({x: r1 * sx * Math.cos(a), y: r1 * sy * Math.sin(a)});
    });
    const ring2 = cy.nodes(".hop2").map(node => {
      const parents = [...(adjacency.get(node.id()) || [])].filter(id => angle.has(id));
      // 取上级角度的圆周平均，避免跨 -π/π 时被拉到对侧。
      const x = parents.reduce((sum, id) => sum + Math.cos(angle.get(id)), 0);
      const y = parents.reduce((sum, id) => sum + Math.sin(angle.get(id)), 0);
      return {node, a: Math.atan2(y, x)};
    }).sort((p, q) => p.a - q.a);
    if (!ring2.length) return;
    const r2 = Math.max(r1 + 130, ring2.length * 44 / (2 * Math.PI) / sy);
    // 均匀分布，但整体旋转到与上级角度最接近的位置。
    const step = 2 * Math.PI / ring2.length;
    let offset = 0;
    ring2.forEach((item, i) => { offset += Math.sin(item.a - i * step); });
    let cos = 0;
    ring2.forEach((item, i) => { cos += Math.cos(item.a - i * step); });
    offset = Math.atan2(offset, cos);
    ring2.forEach(({node}, i) => {
      const a = offset + i * step;
      orient(node, a);
      node.position({x: r2 * sx * Math.cos(a), y: r2 * sy * Math.sin(a)});
    });
  }

  function showTip(text, {x, y}) {
    tip.textContent = text;
    tip.hidden = false;
    const width = container.clientWidth, height = container.clientHeight;
    tip.style.left = `${Math.min(Math.max(8, x + 12), width - Math.min(268, tip.offsetWidth + 8))}px`;
    tip.style.top = `${y + 14 + tip.offsetHeight > height - 8 ? Math.max(8, y - 14 - tip.offsetHeight) : y + 14}px`;
  }

  function render() {
    const {hop, kept, total} = neighborhood();
    const elements = [];
    for (const id of kept) {
      const node = records.get(id);
      const level = hop.get(id);
      elements.push({group: "nodes", data: {id, label: node.label, type: node.type, url: node.url,
        size: level === 0 ? 30 : Math.min(24, (level === 1 ? 13 : 10) + 2 * Math.sqrt(node.degree))},
        classes: level === 0 ? "center" : `hop${level}`});
    }
    edgeList.forEach((edge, index) => {
      if (!kept.has(edge.source) || !kept.has(edge.target)) return;
      elements.push({group: "edges", data: {id: `e${index}`, source: edge.source, target: edge.target,
        kind: edge.kind, reasoned: edge.kind !== "topic" && edge.reasons.length > 0, index},
        // 不经过中心、也不连接相邻两圈的边是「旁支」，画淡以突出放射结构。
        classes: Math.abs(hop.get(edge.source) - hop.get(edge.target)) === 1 ? "" : "side"});
    });
    pinned = null;
    tip.hidden = true;
    if (cy) cy.destroy();
    // 节点多时加高画布，避免缩得太小看不清标签。
    container.style.height = kept.size > 24 ? "480px" : "";
    cy = cytoscape({container, elements, style: style(), minZoom: 0.2, maxZoom: 3,
      userZoomingEnabled: false, boxSelectionEnabled: false, selectionType: "single", autounselectify: false});
    const first = (adjacency.get(slug) || new Set()).size;
    const count = kept.size - 1;
    summary = depth === 1 ? `${first} 个直接相连页面` : `2 跳内 ${total - 1} 个页面`;
    if (kept.size < total) summary += `；节点较多，已按连接数保留 ${LIMIT} 个（含当前页）`;
    if (!count) summary = depth === 1 ? "暂无相连页面。" : "2 跳内暂无相连页面。";
    reasonLine.textContent = summary;
    layout(hop);
    cy.fit(undefined, 30);
    if (cy.zoom() > 1.5) { cy.zoom(1.5); cy.center(); }

    cy.on("tap", "node", event => {
      const url = event.target.data("url");
      if (event.target.id() !== slug && url) location.href = url;
    });
    cy.on("mouseover", "node", event => {
      const node = event.target;
      container.style.cursor = node.id() === slug ? "" : "pointer";
      cy.elements().not(node.closedNeighborhood()).addClass("faded");
      node.connectedEdges().addClass("active");
      const record = records.get(node.id());
      showTip(`${record.label} · ${kinds[record.type] || record.type}`, node.renderedPosition());
    });
    cy.on("mouseout", "node", () => {
      container.style.cursor = "";
      tip.hidden = true;
      cy.elements().removeClass("faded active");
    });
    cy.on("mouseover", "edge", event => {
      const edge = event.target;
      edge.addClass("active");
      container.style.cursor = "pointer";
      showTip(reasonText(edgeList[edge.data("index")]), event.renderedPosition);
    });
    cy.on("mouseout", "edge", event => {
      if (event.target !== pinned) event.target.removeClass("active");
      container.style.cursor = "";
      tip.hidden = true;
    });
    cy.on("tap", "edge", event => {
      pinned?.removeClass("active");
      pinned = event.target;
      pinned.addClass("active");
      reasonLine.textContent = reasonText(edgeList[pinned.data("index")]);
    });
    cy.on("tap", event => {
      if (event.target !== cy) return;
      pinned?.removeClass("active");
      pinned = null;
      reasonLine.textContent = summary;
    });
  }

  depthButtons.forEach(button => button.addEventListener("click", () => {
    depth = Number(button.dataset.depth);
    depthButtons.forEach(other => other.setAttribute("aria-pressed", String(other === button)));
    if (records.size) render();
  }));
  section.querySelectorAll("[data-zoom]").forEach(button => button.addEventListener("click", () => {
    if (!cy) return;
    const action = button.dataset.zoom;
    if (action === "fit") { cy.fit(undefined, 36); return; }
    const level = Math.max(cy.minZoom(), Math.min(cy.maxZoom(), cy.zoom() * (action === "in" ? 1.3 : 1 / 1.3)));
    cy.zoom({level, renderedPosition: {x: cy.width() / 2, y: cy.height() / 2}});
  }));
  document.addEventListener("secondbrain:themechange", () => cy?.style(style()));
  if (typeof ResizeObserver !== "undefined") {
    let last = 0;
    new ResizeObserver(entries => {
      const width = Math.round(entries[0].contentRect.width);
      if (!cy || width === last) return;
      last = width;
      cy.resize();
      cy.fit(undefined, 36);
    }).observe(container);
  }

  fetch(container.dataset.src).then(response => {
    if (!response.ok) throw new Error("知识网络读取失败");
    return response.json();
  }).then(data => {
    records = new Map(data.nodes.map(node => [node.id, node]));
    if (!records.has(slug)) {
      reasonLine.textContent = "此页当前不在知识网络中，暂无局部图。";
      section.classList.add("is-empty");
      return;
    }
    adjacency = new Map(data.nodes.map(node => [node.id, new Set()]));
    edgeList = data.edges.filter(edge => records.has(edge.source) && records.has(edge.target));
    edgeList.forEach(edge => {
      adjacency.get(edge.source).add(edge.target);
      adjacency.get(edge.target).add(edge.source);
    });
    render();
  }).catch(error => {
    reasonLine.textContent = `${error.message}，请刷新页面。`;
  });
})();
