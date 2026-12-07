// 全库星图三维渲染器（默认；?render=canvas / gl 切回二维）：用 vendored 3d-force-graph（内置 three.js r187）
// 负责三维力导向布局、相机与旋转缩放；光点、边、星云与星尘由本文件的自定义着色器各画成一个网格，
// 命中检测、标签、悬停提示与选中光环仍画在 wiki_graph.js 的 2D 叠加层上，交互语义与二维版一致。
// 3d-force-graph 的 UMD 包不导出 THREE，所需的 three 类从库自身创建的对象上取得。
(() => {
  "use strict";
  const registry = window.SecondBrainGraphRenderers = window.SecondBrainGraphRenderers || {};
  const FONT = 'ui-sans-serif, -apple-system, "PingFang SC", "Segoe UI", sans-serif';
  const ADDITIVE = 2, DOUBLE_SIDE = 2;  // THREE.AdditiveBlending / THREE.DoubleSide

  const NODE_VS = `
attribute vec2 corner;
attribute vec3 aColor;
attribute float aSize;
attribute float aAlpha;
uniform vec2 uFade;
varying vec2 vUv;
varying vec3 vColor;
varying float vAlpha;
void main() {
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  mv.xy += corner * aSize;
  gl_Position = projectionMatrix * mv;
  vUv = corner;
  vColor = aColor;
  vAlpha = aAlpha * mix(1.0, 0.3, smoothstep(uFade.x, uFade.y, -mv.z));
}`;
  // 与二维 GL 版相同的光点轮廓：锐利的核 + 较宽的柔光；核心只轻微偏白，保留主题色。
  const NODE_FS = `
varying vec2 vUv;
varying vec3 vColor;
varying float vAlpha;
void main() {
  float d = length(vUv);
  if (d > 1.0 || vAlpha < 0.003) discard;
  float u = d * 4.0;
  float intensity = exp(-u * u * 1.4) * 1.05 + exp(-u * 1.6) * 0.3 * (1.0 - d);
  vec3 col = mix(vColor, vec3(1.0), clamp(exp(-u * u * 6.0) * 0.35, 0.0, 1.0));
  gl_FragColor = vec4(col * intensity * vAlpha, 1.0);
}`;
  // 星云：每个主题成员分布处一团极淡的光。
  const NEBULA_FS = `
varying vec2 vUv;
varying vec3 vColor;
varying float vAlpha;
void main() {
  float d = length(vUv);
  if (d > 1.0) discard;
  gl_FragColor = vec4(vColor * pow(1.0 - d, 1.6) * vAlpha, 1.0);
}`;
  // 边：每条边一个屏幕空间宽度固定的四边形。
  const EDGE_VS = `
attribute vec3 aOther;
attribute vec2 corner;
attribute vec3 aColor;
attribute float aAlpha;
attribute float aWidth;
uniform vec2 uRes;
uniform float uWidth;
uniform vec2 uFade;
varying vec3 vColor;
varying float vAlpha;
varying float vAcross;
varying float vHalf;
void main() {
  float w = uWidth * aWidth;
  vec4 mvA = modelViewMatrix * vec4(position, 1.0);
  vec4 a = projectionMatrix * mvA;
  vec4 b = projectionMatrix * modelViewMatrix * vec4(aOther, 1.0);
  vec2 sa = a.xy / max(a.w, 1e-4) * uRes, sb = b.xy / max(b.w, 1e-4) * uRes;
  vec2 dir = sb - sa;
  dir = length(dir) > 1e-4 ? normalize(dir) : vec2(1.0, 0.0);
  vec2 n = vec2(-dir.y, dir.x) * (corner.x < 0.5 ? 1.0 : -1.0);
  a.xy += n * corner.y * (w * 0.5 + 1.0) / uRes * a.w;
  gl_Position = a;
  vColor = aColor;
  vAlpha = aAlpha * mix(1.0, 0.25, smoothstep(uFade.x, uFade.y, -mvA.z));
  vAcross = corner.y * (w * 0.5 + 1.0);
  vHalf = w * 0.5;
}`;
  const EDGE_FS = `
varying vec3 vColor;
varying float vAlpha;
varying float vAcross;
varying float vHalf;
void main() {
  float aa = 1.0 - smoothstep(vHalf - 0.5, vHalf + 0.5, abs(vAcross));
  gl_FragColor = vec4(vColor * vAlpha * aa, 1.0);
}`;

  registry["3d"] = scene => {
    const ForceGraph3D = window.ForceGraph3D;
    if (typeof ForceGraph3D !== "function") return null;
    const probe = document.createElement("canvas");
    if (!probe.getContext("webgl2") && !probe.getContext("webgl")) return null;

    const {N, E, ES, ET, EK, X, Y, radius, isTopic, nodes, neighbors, host, canvas} = scene;
    const ctx = canvas.getContext("2d");
    const container = document.createElement("div");
    container.className = "graph-sky-3d";
    host.insertBefore(container, canvas);
    canvas.classList.add("graph-sky-overlay", "graph-sky-passive");

    // 布局初值取二维布局的种子（主题环 + 成员落在所属主题附近），z 方向随机铺开，收敛更快、形状稳定。
    const data = {
      nodes: nodes.map((node, i) => {
        const z = (Math.sin(i * 12.9898 + node.id.length * 78.233) * 43758.5453) % 1;
        return {id: node.id, i, x: X[i], y: -Y[i], z: z * 26 * Math.sqrt(N + 1) * 0.4};
      }),
      links: Array.from({length: E}, (_, e) => ({source: nodes[ES[e]].id, target: nodes[ET[e]].id, e})),
    };
    const items = data.nodes;
    const calm = scene.calm();
    const graph = new ForceGraph3D(container, {controlType: "orbit", rendererConfig: {antialias: true, powerPreference: "high-performance"}});
    graph
      .showNavInfo(false)
      .enablePointerInteraction(false)
      .enableNodeDrag(false)
      .linkVisibility(false)
      .d3AlphaMin(0.002)  // 默认 0 会让布局一直算到 cooldownTime；收敛后即停，省电
      .cooldownTime(calm ? 0 : 20000)
      .warmupTicks(calm ? 300 : 0);
    // 取库内置的 three 类：Object3D（场景的父类）与 ShaderMaterial / Mesh / BufferGeometry / BufferAttribute
    // （后处理合成器自带的拷贝通道）。
    const composer = graph.postProcessingComposer();
    const quad = composer.copyPass?._fsQuad?._mesh;
    if (!quad) { graph._destructor(); container.remove(); canvas.classList.remove("graph-sky-overlay", "graph-sky-passive"); return null; }
    const Object3D = Object.getPrototypeOf(graph.scene().constructor);
    const ShaderMaterial = composer.copyPass.material.constructor;
    const Mesh = quad.constructor;
    let BufferGeometry = quad.geometry.constructor;
    if (quad.geometry.type !== "BufferGeometry") BufferGeometry = Object.getPrototypeOf(BufferGeometry);
    const Attribute = quad.geometry.attributes.position.constructor;  // Float32BufferAttribute

    const blank = () => new Object3D();
    graph.nodeThreeObject(blank);
    graph.d3Force("charge").strength(-45);
    // 弱向心力：不连通的主题团不会越漂越远（d3-force-3d 默认只有质心居中）。
    graph.d3Force("gravity", alpha => {
      for (const n of items) { n.vx -= n.x * 0.04 * alpha; n.vy -= n.y * 0.04 * alpha; n.vz -= n.z * 0.04 * alpha; }
    });
    graph.d3Force("link")
      .distance(link => (EK[link.e] ? 46 : 30) + radius[ES[link.e]] + radius[ET[link.e]])
      .strength(link => (EK[link.e] ? 0.7 : 1) / Math.min(neighbors[ES[link.e]].length, neighbors[ET[link.e]].length));

    // ---- 自定义网格 ----
    function quads(count, extra) {
      const geometry = new BufferGeometry();
      const corner = new Float32Array(count * 8), index = new Uint32Array(count * 6);
      for (let k = 0; k < count; k++) {
        corner.set(extra === "edge" ? [0, -1, 0, 1, 1, 1, 1, -1] : [-1, -1, -1, 1, 1, 1, 1, -1], k * 8);
        index.set([0, 1, 2, 0, 2, 3].map(v => v + k * 4), k * 6);
      }
      geometry.setIndex(Array.from(index));
      geometry.setAttribute("corner", new Attribute(corner, 2));
      const attr = (name, size) => {
        const a = new Attribute(new Float32Array(count * 4 * size), size);
        geometry.setAttribute(name, a);
        return a;
      };
      return {geometry, attr};
    }
    const nodeGeo = quads(N, "node");
    const nPos = nodeGeo.attr("position", 3), nColor = nodeGeo.attr("aColor", 3);
    const nSize = nodeGeo.attr("aSize", 1), nAlpha = nodeGeo.attr("aAlpha", 1);
    const edgeGeo = quads(E, "edge");
    const ePos = edgeGeo.attr("position", 3), eOther = edgeGeo.attr("aOther", 3);
    const eColor = edgeGeo.attr("aColor", 3), eAlpha = edgeGeo.attr("aAlpha", 1);
    const eWidth = edgeGeo.attr("aWidth", 1);
    const topicOrder = scene.topicOrder, T = topicOrder.length;
    const topicRank = new Map(topicOrder.map((id, k) => [id, k]));
    const homeRank = Int32Array.from(scene.homeTopic, id => id === null ? -1 : topicRank.get(id));
    const topicIndex = topicOrder.map(id => nodes.findIndex(node => node.id === id));
    const nebulaGeo = quads(T, "node");
    const bPos = nebulaGeo.attr("position", 3), bColor = nebulaGeo.attr("aColor", 3);
    const bSize = nebulaGeo.attr("aSize", 1), bAlpha = nebulaGeo.attr("aAlpha", 1);
    const topicSpread = new Float32Array(T), topicCount = new Float32Array(T);
    // 远处的背景星尘：固定在大球壳上，旋转时提供纵深参照。
    const STARS = 700, starGeo = quads(STARS, "node");
    {
      const sp = starGeo.attr("position", 3), sc = starGeo.attr("aColor", 3);
      const ss = starGeo.attr("aSize", 1), sa = starGeo.attr("aAlpha", 1);
      const shell = 26 * Math.sqrt(N + 1) * 2.6;
      let seed = 7;
      const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
      for (let k = 0; k < STARS; k++) {
        const u = rand() * 2 - 1, phi = rand() * Math.PI * 2, r = shell * (0.8 + rand() * 0.7);
        const q = Math.sqrt(1 - u * u), x = r * q * Math.cos(phi), y = r * u, z = r * q * Math.sin(phi);
        const warm = rand(), size = 1.2 + rand() * rand() * 4, a = 0.15 + rand() * 0.35;
        for (let v = 0; v < 4; v++) {
          const o = k * 4 + v;
          sp.array.set([x, y, z], o * 3);
          sc.array.set(warm < 0.2 ? [1, 0.85, 0.7] : [0.7, 0.8, 1], o * 3);
          ss.array[o] = size; sa.array[o] = a;
        }
      }
    }
    const fade = {value: [0, 1]};
    const res = {value: [1, 1]};
    const material = (vertexShader, fragmentShader, uniforms) => new ShaderMaterial({
      vertexShader, fragmentShader, uniforms, transparent: true, depthWrite: false, depthTest: false, blending: ADDITIVE,
      side: DOUBLE_SIDE,
    });
    const nodeMesh = new Mesh(nodeGeo.geometry, material(NODE_VS, NODE_FS, {uFade: fade}));
    const edgeMesh = new Mesh(edgeGeo.geometry, material(EDGE_VS, EDGE_FS, {uFade: fade, uRes: res, uWidth: {value: 1}}));
    const nebulaMesh = new Mesh(nebulaGeo.geometry, material(NODE_VS, NEBULA_FS, {uFade: fade}));
    const starMesh = new Mesh(starGeo.geometry, material(NODE_VS, NODE_FS, {uFade: {value: [1e9, 2e9]}}));
    [starMesh, nebulaMesh, edgeMesh, nodeMesh].forEach((mesh, order) => {
      mesh.frustumCulled = false;
      mesh.renderOrder = order;
    });
    graph.scene().add(starMesh, nebulaMesh, edgeMesh, nodeMesh);

    // ---- 外观（与二维版同一套规则：悬停点亮邻居、其余变暗；主题筛选点亮成员） ----
    let width = 1, height = 1, dpr = 1, dim = 0, lastLit = null, lastT = performance.now();
    let positionsDirty = true, center = [0, 0, 0], extent = 1;
    function updatePositions() {
      const p = nPos.array;
      let cx = 0, cy = 0, cz = 0;
      for (let i = 0; i < N; i++) {
        const n = items[i], x = n.x || 0, y = n.y || 0, z = n.z || 0;
        cx += x; cy += y; cz += z;
        for (let v = 0; v < 4; v++) { const o = (i * 4 + v) * 3; p[o] = x; p[o + 1] = y; p[o + 2] = z; }
      }
      center = N ? [cx / N, cy / N, cz / N] : [0, 0, 0];
      let far = 1;
      for (let i = 0; i < N; i++) {
        const n = items[i];
        far = Math.max(far, Math.hypot((n.x || 0) - center[0], (n.y || 0) - center[1], (n.z || 0) - center[2]));
      }
      extent = far;
      // 星云：各主题成员的质心与均方根半径。
      const sum = new Float64Array(T * 3);
      topicCount.fill(0); topicSpread.fill(0);
      for (let i = 0; i < N; i++) {
        const k = homeRank[i];
        if (k < 0) continue;
        const n = items[i];
        topicCount[k]++; sum[k * 3] += n.x || 0; sum[k * 3 + 1] += n.y || 0; sum[k * 3 + 2] += n.z || 0;
      }
      for (let k = 0; k < T; k++) if (topicCount[k]) for (let d = 0; d < 3; d++) sum[k * 3 + d] /= topicCount[k];
      for (let i = 0; i < N; i++) {
        const k = homeRank[i];
        if (k < 0) continue;
        const n = items[i];
        topicSpread[k] += ((n.x || 0) - sum[k * 3]) ** 2 + ((n.y || 0) - sum[k * 3 + 1]) ** 2 + ((n.z || 0) - sum[k * 3 + 2]) ** 2;
      }
      for (let k = 0; k < T; k++) {
        const size = topicCount[k] ? Math.sqrt(topicSpread[k] / topicCount[k]) * 1.9 + 20 : 0;
        for (let v = 0; v < 4; v++) {
          bPos.array.set([sum[k * 3], sum[k * 3 + 1], sum[k * 3 + 2]], (k * 4 + v) * 3);
          bSize.array[k * 4 + v] = size;
        }
      }
      bPos.needsUpdate = bSize.needsUpdate = true;
      const a = ePos.array, b = eOther.array;
      for (let e = 0; e < E; e++) {
        const s = items[ES[e]], t = items[ET[e]];
        for (let v = 0; v < 4; v++) {
          const o = (e * 4 + v) * 3, near = v < 2 ? s : t, other = v < 2 ? t : s;
          a[o] = near.x || 0; a[o + 1] = near.y || 0; a[o + 2] = near.z || 0;
          b[o] = other.x || 0; b[o + 1] = other.y || 0; b[o + 2] = other.z || 0;
        }
      }
      nPos.needsUpdate = ePos.needsUpdate = eOther.needsUpdate = true;
      positionsDirty = false;
    }
    function updateLook() {
      const colors = scene.colors, palette = scene.palette, hidden = scene.hidden, lit = scene.lit;
      const focus = scene.litFocus, crowd = N > 700 ? 0.85 : 1;
      const c = nColor.array, s = nSize.array, al = nAlpha.array;
      for (let i = 0; i < N; i++) {
        let a = hidden[i] ? 0 : crowd * (isTopic[i] ? 1 : 0.9);
        let r = radius[i] * 5;
        if (lit && !lit[i]) a *= 1 - dim * 0.82;
        else if (lit && i === focus) r *= 1 + 0.3 * dim;
        else if (lit && focus >= 0) { r *= 1 + 0.12 * dim; a = Math.min(1, a * (1 + 0.15 * dim)); }
        const col = colors[i];
        for (let v = 0; v < 4; v++) {
          const k = i * 4 + v;
          c[k * 3] = col[0] / 255; c[k * 3 + 1] = col[1] / 255; c[k * 3 + 2] = col[2] / 255;
          s[k] = r; al[k] = a;
        }
      }
      const ec = eColor.array, ea = eAlpha.array, ew = eWidth.array;
      for (let e = 0; e < E; e++) {
        const u = ES[e], w = ET[e];
        let a = 0, col = palette.edge, width = 1;
        if (!hidden[u] && !hidden[w]) {
          const base = EK[e] ? 0.06 : 0.16;
          const on = lit && lit[u] && lit[w] && (focus < 0 || u === focus || w === focus);
          col = on && focus >= 0 ? colors[focus] : colors[u] === colors[w] ? colors[u] : palette.edge;
          // 悬停时与焦点相连的边加亮加粗，像一束被激活的神经纤维。
          a = on ? (focus >= 0 ? (EK[e] ? 0.4 : 0.9) : (EK[e] ? 0.14 : 0.36)) * dim + base * (1 - dim)
            : base * (1 - dim * 0.82);
          if (on && focus >= 0) width = 1 + (EK[e] ? 0.4 : 1) * dim;
        }
        for (let v = 0; v < 4; v++) {
          const k = e * 4 + v;
          ec[k * 3] = col[0] / 255; ec[k * 3 + 1] = col[1] / 255; ec[k * 3 + 2] = col[2] / 255;
          ea[k] = a; ew[k] = width;
        }
      }
      nColor.needsUpdate = nSize.needsUpdate = nAlpha.needsUpdate = true;
      const byTopic = scene.colorMode() === "topic";
      for (let k = 0; k < T; k++) {
        const t = topicIndex[k];
        let a = hidden[t] || topicCount[k] < 3 ? 0 : byTopic ? 0.1 : 0.05;
        if (lit && !lit[t]) a *= 1 - dim * 0.7;
        const col = (byTopic ? scene.topicColor(topicOrder[k]) : palette.kind.concept).map(v => v / 255);
        for (let v = 0; v < 4; v++) { bColor.array.set(col, (k * 4 + v) * 3); bAlpha.array[k * 4 + v] = a; }
      }
      bColor.needsUpdate = bAlpha.needsUpdate = true;
      eColor.needsUpdate = eAlpha.needsUpdate = eWidth.needsUpdate = true;
    }
    let lookDirty = true;

    // ---- 投影（命中检测与标签共用） ----
    const SX = new Float32Array(N), SY = new Float32Array(N), SD = new Float32Array(N), SP = new Float32Array(N);
    function project() {
      // 用渲染器本帧已更新的相机矩阵，标签与画面同帧。
      const camera = graph.camera();
      const v = camera.matrixWorldInverse.elements, p = camera.projectionMatrix.elements;
      const focal = p[5] * height / 2;
      for (let i = 0; i < N; i++) {
        const n = items[i], x = n.x || 0, y = n.y || 0, z = n.z || 0;
        const mx = v[0] * x + v[4] * y + v[8] * z + v[12];
        const my = v[1] * x + v[5] * y + v[9] * z + v[13];
        const mz = v[2] * x + v[6] * y + v[10] * z + v[14];
        const depth = -mz;
        SD[i] = depth;
        if (depth <= 1e-3) { SX[i] = SY[i] = -1e6; SP[i] = 0; continue; }
        const cx = p[0] * mx + p[8] * mz, cy = p[5] * my + p[9] * mz;
        SX[i] = (cx / depth * 0.5 + 0.5) * width;
        SY[i] = (0.5 - cy / depth * 0.5) * height;
        SP[i] = focal / depth;  // 每世界单位的像素数
      }
    }
    function hit(px, py) {
      const hidden = scene.hidden;
      let best = -1, bestScore = Infinity;
      for (let i = 0; i < N; i++) {
        if (hidden[i] || SP[i] <= 0) continue;
        const dx = SX[i] - px, dy = SY[i] - py;
        const reach = Math.max(8, radius[i] * SP[i] * 1.3);
        const d = dx * dx + dy * dy;
        if (d > reach * reach) continue;
        // 屏幕距离与远近综合：光标同时落在前后两颗星上时优先近处那颗。
        const near = fade.value[0], far = fade.value[1];
        const depth = Math.min(1, Math.max(0, (SD[i] - near) / Math.max(1, far - near)));
        const score = d / (reach * reach) + 0.35 * depth;
        if (score < bestScore) { best = i; bestScore = score; }
      }
      return best;
    }

    // ---- 2D 叠加层：选中光环、标签、悬停提示 ----
    const measureCache = new Map();
    function measure(text, font) {
      const key = `${font}|${text}`;
      let w = measureCache.get(key);
      if (w === undefined) { ctx.font = font; w = ctx.measureText(text).width; measureCache.set(key, w); }
      return w;
    }
    const clip = (text, max) => text.length > max ? `${text.slice(0, max - 1)}…` : text;
    const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
    const tint = (c, t) => c.map(v => Math.round(v + (255 - v) * t));
    function depthAlpha(i) {
      const d = SD[i], near = fade.value[0], far = fade.value[1];
      const k = Math.min(1, Math.max(0, (d - near) / Math.max(1, far - near)));
      return 1 - 0.6 * k;
    }
    function drawOverlay() {
      const hidden = scene.hidden, lit = scene.lit, focus = scene.litFocus, hover = scene.hover;
      const selected = scene.selected, colors = scene.colors, palette = scene.palette;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      if (selected >= 0 && !hidden[selected] && SP[selected] > 0) {
        ctx.strokeStyle = "rgba(255,255,255,0.85)";
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.arc(SX[selected], SY[selected], Math.max(6, radius[selected] * SP[selected] * 1.6) + 3, 0, Math.PI * 2);
        ctx.stroke();
      }
      // 标签：主题名常驻（按远近排序、互相避让）；悬停时改为焦点及其邻居。
      let order;
      if (focus >= 0) order = [focus, ...neighbors[focus]];
      else order = scene.rank.filter(i => isTopic[i] && (!lit || lit[i]));
      order = order.filter(i => !hidden[i] && i !== hover && SP[i] > 0
        && SX[i] > -50 && SX[i] < width + 50 && SY[i] > -20 && SY[i] < height + 20);
      if (focus < 0) order.sort((a, b) => SD[a] - SD[b]);
      const occupied = [];
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.lineJoin = "round";
      for (const i of order.slice(0, 60)) {
        const strong = i === focus;
        const font = `${isTopic[i] || strong ? 600 : 400} ${isTopic[i] ? 12 : 11}px ${FONT}`;
        const text = clip(nodes[i].label, isTopic[i] ? 22 : 18);
        const w = measure(text, font);
        const x = SX[i], y = SY[i] + Math.max(4, radius[i] * SP[i]) + 5;
        const box = {left: x - w / 2 - 3, right: x + w / 2 + 3, top: y - 2, bottom: y + 15};
        if (!strong && occupied.some(o => box.left < o.right && box.right > o.left && box.top < o.bottom && box.bottom > o.top)) continue;
        occupied.push(box);
        const alpha = strong ? 1 : depthAlpha(i) * (isTopic[i] ? 0.95 : 0.82);
        ctx.font = font;
        ctx.lineWidth = 3;
        ctx.strokeStyle = rgba(palette.shade, 0.85 * alpha);
        ctx.strokeText(text, x, y);
        ctx.fillStyle = rgba(isTopic[i] ? tint(colors[i], 0.45) : palette.label, alpha);
        ctx.fillText(text, x, y);
      }
      if (hover >= 0 && !hidden[hover] && SP[hover] > 0) {
        const node = nodes[hover];
        const title = clip(node.label, 40), sub = scene.kinds[node.type] || node.type;
        const titleFont = `600 13px ${FONT}`, subFont = `400 11px ${FONT}`;
        const w = Math.max(measure(title, titleFont), measure(sub, subFont)) + 20;
        let x = SX[hover] + 14, y = SY[hover] - 46;
        if (x + w > width - 6) x = SX[hover] - 14 - w;
        if (y < 6) y = SY[hover] + 14;
        ctx.fillStyle = rgba(palette.shade, 0.88);
        ctx.strokeStyle = rgba(colors[hover], 0.55);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect ? ctx.roundRect(x, y, w, 40, 7) : ctx.rect(x, y, w, 40);
        ctx.fill();
        ctx.stroke();
        ctx.textAlign = "left";
        ctx.font = titleFont;
        ctx.fillStyle = "rgba(255,255,255,0.96)";
        ctx.fillText(title, x + 10, y + 6);
        ctx.font = subFont;
        ctx.fillStyle = rgba(tint(colors[hover], 0.35), 0.9);
        ctx.fillText(sub, x + 10, y + 23);
      }
    }

    // 每帧在库的渲染循环里（光点网格绘制前）同步缓冲、相机淡出范围与叠加层，标签与画面不会错帧。
    nodeMesh.onBeforeRender = (_renderer, _scene, camera) => {
      const now = performance.now();
      const step = Math.min(0.1, (now - lastT) / 1000);
      lastT = now;
      if (positionsDirty) updatePositions();
      const goal = scene.lit ? 1 : 0;
      if (scene.lit !== lastLit) { lastLit = scene.lit; lookDirty = true; }
      if (Math.abs(dim - goal) > 0.005) {
        dim = calm ? goal : dim + (goal - dim) * Math.min(1, step * 12);
        lookDirty = true;
      }
      if (lookDirty) { lookDirty = false; updateLook(); }
      const dx = camera.position.x - center[0], dy = camera.position.y - center[1], dz = camera.position.z - center[2];
      const dist = Math.hypot(dx, dy, dz);
      fade.value = [Math.max(0, dist - extent * 0.6), dist + extent];
      res.value = [width / 2, height / 2];
      edgeMesh.material.uniforms.uWidth.value = Math.min(1.6, Math.max(0.9, dpr * 0.6));
      project();
      drawOverlay();
      // 以下改动相机，下一帧生效（本帧矩阵已用于绘制与标签）。
      if (autoFit) easeFit(step);
      updateZoomLabel();
      if (controls.autoRotate && now > rotateUntil) updateRotate();
      maybeSleep(goal);
    };

    // ---- 自动适应：布局收敛期间每帧把相机平滑推向「容纳全部节点」的距离，不做分段跳变 ----
    let autoFit = true, fitPrimed = false, engineRunning = true;
    let settle = null;  // 布局收敛前请求的定位（主题 / 节点），收敛后按最终坐标再执行一次
    const halfAngle = camera => {
      const v = camera.fov * Math.PI / 360;
      return Math.min(v, Math.atan(Math.tan(v) * camera.aspect));
    };
    const fitDistance = r => Math.max(60, r / Math.sin(halfAngle(graph.camera())));
    function easeFit(step) {
      const camera = graph.camera(), t = controls.target, p = camera.position;
      const goal = fitDistance(extent + 12);
      let dx = p.x - t.x, dy = p.y - t.y, dz = p.z - t.z;
      const d = Math.hypot(dx, dy, dz) || 1;
      dx /= d; dy /= d; dz /= d;
      const k = !fitPrimed || calm ? 1 : 1 - Math.exp(-step * 2.5);
      fitPrimed = true;
      t.set(t.x + (center[0] - t.x) * k, t.y + (center[1] - t.y) * k, t.z + (center[2] - t.z) * k);
      const nd = d + (goal - d) * k;
      p.set(t.x + dx * nd, t.y + dy * nd, t.z + dz * nd);
      camera.lookAt(t.x, t.y, t.z);
    }
    // 库自带的 zoomToFit 依据节点对象的包围盒，节点是空对象时无效，这里按节点坐标的包围球自己算。
    function fitTo(keep, ms) {
      let cx = 0, cy = 0, cz = 0, count = 0;
      for (const n of items) if (keep(n.i)) { cx += n.x || 0; cy += n.y || 0; cz += n.z || 0; count++; }
      if (!count) return;
      cx /= count; cy /= count; cz /= count;
      let r = 0;
      for (const n of items) if (keep(n.i)) r = Math.max(r, Math.hypot((n.x || 0) - cx, (n.y || 0) - cy, (n.z || 0) - cz) + radius[n.i] * 2);
      const camera = graph.camera(), t = controls.target, p = camera.position;
      const dist = fitDistance(r);
      let dx = p.x - t.x, dy = p.y - t.y, dz = p.z - t.z;
      const len = Math.hypot(dx, dy, dz) || 1;
      dx /= len; dy /= len; dz /= len;
      wake();
      graph.cameraPosition({x: cx + dx * dist, y: cy + dy * dist, z: cz + dz * dist}, {x: cx, y: cy, z: cz}, calm ? 0 : ms);
    }
    // 缩放百分比：以「容纳全部节点」的相机距离为 100%。
    const zoomOutput = document.getElementById("graph-zoom-level");
    let zoomText = "";
    function updateZoomLabel() {
      const camera = graph.camera(), t = controls.target, p = camera.position;
      const d = Math.hypot(p.x - t.x, p.y - t.y, p.z - t.z) || 1;
      const text = `${Math.round(fitDistance(extent + 12) / d * 100)}%`;
      if (text !== zoomText && zoomOutput) { zoomText = text; zoomOutput.textContent = text; }
    }
    graph.onEngineTick(() => { positionsDirty = true; engineRunning = true; });
    graph.onEngineStop(() => {
      positionsDirty = true;
      engineRunning = false;
      if (!autoFit && settle) settle();
      settle = null;
    });

    // ---- 空闲时停止渲染循环：布局已停、不自转、无动画且相机连续若干帧不动 ----
    let sleeping = false, stillFrames = 0, onScreen = true;
    const lastCam = [NaN, NaN, NaN, NaN, NaN, NaN];
    function maybeSleep(goal) {
      const camera = graph.camera(), p = camera.position, t = controls.target;
      const now = [p.x, p.y, p.z, t.x, t.y, t.z];
      const scale = Math.max(1, Math.hypot(p.x - t.x, p.y - t.y, p.z - t.z)) * 1e-5;
      const moved = now.some((v, k) => !(Math.abs(v - lastCam[k]) <= scale));
      now.forEach((v, k) => { lastCam[k] = v; });
      const busy = moved || engineRunning || controls.autoRotate || positionsDirty || Math.abs(dim - goal) > 0.005;
      stillFrames = busy ? 0 : stillFrames + 1;
      if (stillFrames > 12 && !sleeping) {
        sleeping = true;
        // 本回调在库的 rAF 里执行，库会在渲染后再排下一帧；放到微任务里取消那一帧。
        queueMicrotask(() => { if (sleeping) graph.pauseAnimation(); });
      }
    }
    function wake() {
      stillFrames = 0;
      if (!sleeping) return;
      sleeping = false;
      if (!document.hidden && onScreen) graph.resumeAnimation();
    }

    // ---- 相机：缓慢自转；拖拽旋转、滚轮缩放（OrbitControls）；悬停或操作时暂停自转 ----
    const controls = graph.controls();
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.autoRotateSpeed = 0.35;
    // 自转：用户操作后停 4 s 再继续；连续 60 s 没有指针活动则停下，让渲染循环可以休眠，指针回到星图时恢复。
    const ROTATE_FOR = 60000;
    let idleUntil = 0, rotateUntil = performance.now() + ROTATE_FOR;
    const updateRotate = () => {
      const now = performance.now();
      controls.autoRotate = !calm && scene.hover < 0 && now > idleUntil && now < rotateUntil;
      if (controls.autoRotate) wake();
    };
    const activity = () => { rotateUntil = performance.now() + ROTATE_FOR; wake(); };
    controls.addEventListener("start", () => { autoFit = false; settle = null; idleUntil = Infinity; activity(); updateRotate(); });
    controls.addEventListener("end", () => {
      idleUntil = performance.now() + 4000;
      activity();
      setTimeout(updateRotate, 4100);
    });
    updateRotate();
    // 拖拽、滚轮先唤醒循环，OrbitControls 才能在下一帧应用这次输入。
    container.addEventListener("pointerdown", activity, true);
    container.addEventListener("wheel", activity, {capture: true, passive: true});

    // ---- 指针：自己做命中检测（库的射线拾取已关闭），点击打开右侧详情，与二维版一致 ----
    let down = null;
    container.addEventListener("pointerdown", event => { down = {x: event.clientX, y: event.clientY}; });
    container.addEventListener("pointermove", event => {
      if (down && Math.hypot(event.clientX - down.x, event.clientY - down.y) > 4) { scene.setHover(-1); return; }
      if (event.pointerType !== "mouse" || down) return;
      if (!controls.autoRotate && performance.now() > rotateUntil) { activity(); updateRotate(); }
      const rect = container.getBoundingClientRect();
      const i = hit(event.clientX - rect.left, event.clientY - rect.top);
      if (i !== scene.hover) {
        scene.setHover(i);
        container.style.cursor = i >= 0 ? "pointer" : "";
        lookDirty = true;
        wake();
        updateRotate();
      }
    });
    container.addEventListener("pointerup", event => {
      const start = down;
      down = null;
      if (!start || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return;
      const rect = container.getBoundingClientRect();
      const i = hit(event.clientX - rect.left, event.clientY - rect.top);
      if (i >= 0) scene.choose(nodes[i].id);
      else scene.clearSelection();
      lookDirty = true;
      wake();
    });
    container.addEventListener("pointerleave", () => {
      down = null;
      if (scene.hover >= 0) { scene.setHover(-1); lookDirty = true; wake(); updateRotate(); }
    });

    // ---- 不可见时暂停渲染循环 ----
    const syncRunning = () => {
      if (document.hidden || !onScreen) graph.pauseAnimation();
      else if (!sleeping) graph.resumeAnimation();
    };
    const observer = typeof IntersectionObserver !== "undefined"
      ? new IntersectionObserver(entries => { onScreen = entries.some(entry => entry.isIntersecting); syncRunning(); }) : null;
    observer?.observe(host);
    document.addEventListener("visibilitychange", syncRunning);
    const glCanvas = graph.renderer().domElement;
    const lost = event => { event.preventDefault(); scene.fallback("三维渲染上下文丢失"); };
    glCanvas.addEventListener("webglcontextlost", lost);

    // 状态栏操作提示：三维里拖拽是旋转。
    const hint = host.closest(".graph-sky")?.querySelector(".graph-statusbar .meta");
    const hintText = hint?.textContent;
    if (hint) hint.textContent = "悬停点亮相邻页面 · 点击查看详情 · 拖拽旋转 · 滚轮缩放";

    graph.backgroundColor(rgba(scene.palette.shade, 1));
    graph.graphData(data);

    function moveCamera(keep, ms) {
      autoFit = false;
      fitTo(keep, ms);
    }
    return {
      name: "3d",
      label: "",
      separate: true,
      takeover: true,
      resize(w, h, ratio) {
        width = w; height = h; dpr = ratio;
        graph.width(w).height(h);
        wake();
      },
      invalidate() {
        lookDirty = true;
        wake();
        graph.backgroundColor(rgba(scene.palette.shade, 1));
        updateRotate();
      },
      draw() {},
      fit(animate = true) {
        if (!animate && autoFit) return;  // 尺寸变化时由布局过程中的自动适应负责
        moveCamera(i => !scene.hidden[i], animate ? 800 : 0);
      },
      fitSet(set) {
        settle = () => moveCamera(i => set[i] && !scene.hidden[i], 800);
        settle();
      },
      focus(i) {
        autoFit = false;
        wake();
        settle = () => this.focus(i);
        const n = items[i], cam = graph.camera().position;
        const dx = cam.x - n.x, dy = cam.y - n.y, dz = cam.z - n.z;
        const d = Math.hypot(dx, dy, dz) || 1, keep = Math.min(d, 160);
        graph.cameraPosition({x: n.x + dx / d * keep, y: n.y + dy / d * keep, z: n.z + dz / d * keep},
          {x: n.x, y: n.y, z: n.z}, calm ? 0 : 900);
      },
      zoomBy(factor) {
        autoFit = false;
        wake();
        const cam = graph.camera().position, t = controls.target;
        graph.cameraPosition({x: t.x + (cam.x - t.x) / factor, y: t.y + (cam.y - t.y) / factor,
          z: t.z + (cam.z - t.z) / factor}, {x: t.x, y: t.y, z: t.z}, calm ? 0 : 300);
      },
      dispose() {
        observer?.disconnect();
        document.removeEventListener("visibilitychange", syncRunning);
        glCanvas.removeEventListener("webglcontextlost", lost);
        graph.pauseAnimation();
        try { graph._destructor(); } catch (_) { /* 上下文已丢失时忽略 */ }
        container.remove();
        canvas.classList.remove("graph-sky-overlay", "graph-sky-passive");
        if (hint) hint.textContent = hintText;
      },
    };
  };
})();
