// 全库星图 WebGL2 渲染器（原型，?render=gl）：二维布局不变，用实例化四边形画光点与边，
// 再做多级降采样 bloom 辉光后处理。交互、标签与光环仍由 wiki_graph.js 的 2D 叠加层负责。
// 手写 WebGL2，不依赖第三方库；浏览器不支持时 wiki_graph.js 自动回退到 Canvas。
(() => {
  "use strict";
  const registry = window.SecondBrainGraphRenderers = window.SecondBrainGraphRenderers || {};

  const FULLSCREEN_VS = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;
  const SKY_FS = `#version 300 es
precision highp float;
uniform vec2 uSize;
uniform float uDpr;
uniform vec3 uInner, uOuter;
uniform sampler2D uDust0, uDust1;
uniform vec2 uTile, uOff0, uOff1, uDustAlpha;
out vec4 outColor;
vec3 over(vec3 base, vec4 dust, float alpha) {
  float a = dust.a * alpha;
  return base * (1.0 - a) + dust.rgb * a;
}
void main() {
  vec2 p = vec2(gl_FragCoord.x, uSize.y * uDpr - gl_FragCoord.y) / uDpr;
  float t = clamp(length(p - vec2(0.5, 0.45) * uSize) / (length(uSize) * 0.62), 0.0, 1.0);
  vec3 c = mix(uInner, uOuter, t);
  c = over(c, texture(uDust0, (p - uOff0) / uTile.x), uDustAlpha.x);
  c = over(c, texture(uDust1, (p - uOff1) / uTile.y), uDustAlpha.y);
  outColor = vec4(c, 1.0);
}`;
  // 光点与星云：每个实例一个四边形；kind 0 = 光点（半宽 = 4 个节点半径），1 = 星云。
  const SPRITE_VS = `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec4 aPos;
layout(location = 2) in vec4 aColor;
uniform vec2 uSize;
out vec2 vUv;
out vec4 vColor;
flat out float vKind;
void main() {
  vec2 p = aPos.xy + aCorner * aPos.z;
  gl_Position = vec4(p.x / uSize.x * 2.0 - 1.0, 1.0 - p.y / uSize.y * 2.0, 0.0, 1.0);
  vUv = aCorner;
  vColor = aColor;
  vKind = aPos.w;
}`;
  const SPRITE_FS = `#version 300 es
precision highp float;
in vec2 vUv;
in vec4 vColor;
flat in float vKind;
out vec4 outColor;
void main() {
  float d = length(vUv);
  if (d > 1.0) discard;
  vec3 col = vColor.rgb;
  float intensity;
  if (vKind < 0.5) {
    float u = d * 4.0;
    intensity = exp(-u * u * 1.4) * 1.05 + exp(-u * 1.6) * 0.3 * (1.0 - d);
    col = mix(col, vec3(1.0), clamp(exp(-u * u * 6.0) * 0.35, 0.0, 1.0));
  } else {
    intensity = pow(1.0 - d, 1.3);
  }
  outColor = vec4(col * intensity * vColor.a, 0.0);
}`;
  const EDGE_VS = `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec4 aSeg;
layout(location = 2) in vec4 aColor;
layout(location = 3) in float aWidth;
uniform vec2 uSize;
uniform float uDpr;
out vec4 vColor;
out float vAcross;
out float vHalf;
void main() {
  vec2 a = aSeg.xy, b = aSeg.zw, dir = b - a;
  float len = length(dir);
  dir = len > 0.0 ? dir / len : vec2(1.0, 0.0);
  vec2 n = vec2(-dir.y, dir.x);
  float w = max(aWidth, 1.0 / uDpr);
  float halfWidth = w * 0.5 + 1.0 / uDpr;
  vec2 p = mix(a, b, aCorner.x) + n * aCorner.y * halfWidth;
  gl_Position = vec4(p.x / uSize.x * 2.0 - 1.0, 1.0 - p.y / uSize.y * 2.0, 0.0, 1.0);
  vColor = vec4(aColor.rgb, aColor.a * min(1.0, aWidth / w));
  vAcross = aCorner.y * halfWidth;
  vHalf = w * 0.5;
}`;
  const EDGE_FS = `#version 300 es
precision highp float;
uniform float uDpr;
in vec4 vColor;
in float vAcross;
in float vHalf;
out vec4 outColor;
void main() {
  float aa = 1.0 - smoothstep(vHalf - 0.5 / uDpr, vHalf + 0.5 / uDpr, abs(vAcross));
  float a = vColor.a * aa;
  outColor = vec4(vColor.rgb * a, a);
}`;
  // 13 点降采样（首级带软阈值）与 3×3 tent 升采样，即常见的多级 bloom。
  const DOWN_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uSrc;
uniform vec2 uTexel;
uniform float uThreshold, uKnee, uFirst;
out vec4 outColor;
vec3 s(float x, float y) { return texture(uSrc, vUv + vec2(x, y) * uTexel).rgb; }
void main() {
  vec3 r = s(0.0, 0.0) * 0.125
    + (s(-2.0, 2.0) + s(2.0, 2.0) + s(-2.0, -2.0) + s(2.0, -2.0)) * 0.03125
    + (s(0.0, 2.0) + s(-2.0, 0.0) + s(2.0, 0.0) + s(0.0, -2.0)) * 0.0625
    + (s(-1.0, 1.0) + s(1.0, 1.0) + s(-1.0, -1.0) + s(1.0, -1.0)) * 0.125;
  if (uFirst > 0.5) {
    float br = max(r.r, max(r.g, r.b));
    float soft = clamp(br - uThreshold + uKnee, 0.0, 2.0 * uKnee);
    soft = soft * soft / (4.0 * uKnee + 1e-4);
    r *= max(soft, br - uThreshold) / max(br, 1e-4);
  }
  outColor = vec4(r, 1.0);
}`;
  const UP_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uSrc;
uniform vec2 uTexel;
out vec4 outColor;
vec3 s(float x, float y) { return texture(uSrc, vUv + vec2(x, y) * uTexel).rgb; }
void main() {
  vec3 r = s(-1.0, 1.0) + s(1.0, 1.0) + s(-1.0, -1.0) + s(1.0, -1.0)
    + (s(0.0, 1.0) + s(-1.0, 0.0) + s(1.0, 0.0) + s(0.0, -1.0)) * 2.0 + s(0.0, 0.0) * 4.0;
  outColor = vec4(r / 16.0, 1.0);
}`;
  // 合成：场景 + bloom；按最亮通道整体缩放（保色相）柔和压缩超过 0.82 的部分，
  // 避免逐通道压缩把高亮节点推成白色；只在极亮处轻微偏白。
  const COMPOSITE_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uScene, uBloom;
uniform float uStrength;
out vec4 outColor;
vec3 softClip(vec3 c) {
  const float k = 0.82;
  float m = max(c.r, max(c.g, c.b));
  if (m <= k) return c;
  float over = m - k;
  float mapped = k + (1.0 - k) * (1.0 - exp(-over / (1.0 - k)));
  vec3 hue = c * (mapped / m);
  return mix(hue, vec3(mapped), clamp(over * 0.12, 0.0, 0.25));
}
void main() {
  vec3 c = texture(uScene, vUv).rgb + texture(uBloom, vUv).rgb * uStrength;
  outColor = vec4(softClip(c), 1.0);
}`;

  registry.gl = scene => {
    const glCanvas = document.createElement("canvas");
    glCanvas.className = "graph-sky-gl";
    glCanvas.setAttribute("aria-hidden", "true");
    const gl = glCanvas.getContext("webgl2", {antialias: false, alpha: false, depth: false,
      stencil: false, premultipliedAlpha: false, powerPreference: "high-performance"});
    if (!gl) return null;
    const hdr = Boolean(gl.getExtension("EXT_color_buffer_float"));

    function program(vs, fs) {
      const p = gl.createProgram();
      for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
        const shader = gl.createShader(type);
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
        gl.attachShader(p, shader);
      }
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      const uniforms = {};
      const count = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
      for (let i = 0; i < count; i++) {
        const name = gl.getActiveUniform(p, i).name;
        uniforms[name] = gl.getUniformLocation(p, name);
      }
      return {p, u: uniforms};
    }
    const sky = program(FULLSCREEN_VS, SKY_FS);
    const sprites = program(SPRITE_VS, SPRITE_FS);
    const lines = program(EDGE_VS, EDGE_FS);
    const down = program(FULLSCREEN_VS, DOWN_FS);
    const up = program(FULLSCREEN_VS, UP_FS);
    const composite = program(FULLSCREEN_VS, COMPOSITE_FS);

    // 实例化几何：光点 8 个 float（x, y, 半宽, kind, r, g, b, a），边 9 个（x1, y1, x2, y2, r, g, b, a, 宽）。
    function instanced(corners, layout) {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      const cornerBuffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, cornerBuffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(corners), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      const stride = layout.reduce((sum, size) => sum + size, 0);
      let offset = 0;
      layout.forEach((size, i) => {
        gl.enableVertexAttribArray(i + 1);
        gl.vertexAttribPointer(i + 1, size, gl.FLOAT, false, stride * 4, offset * 4);
        gl.vertexAttribDivisor(i + 1, 1);
        offset += size;
      });
      gl.bindVertexArray(null);
      return {vao, buffer, stride, data: new Float32Array(0), capacity: 0};
    }
    const quad = [-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1];
    const spriteGeo = instanced(quad, [4, 4]);
    const edgeGeo = instanced([0, -1, 1, -1, 0, 1, 0, 1, 1, -1, 1, 1], [4, 4, 1]);
    function reserve(geo, count) {
      if (geo.data.length < count * geo.stride) geo.data = new Float32Array(Math.ceil(count * 1.5) * geo.stride);
      return geo.data;
    }
    function upload(geo, count) {
      gl.bindBuffer(gl.ARRAY_BUFFER, geo.buffer);
      const bytes = count * geo.stride * 4;
      if (geo.capacity < bytes) {
        geo.capacity = geo.data.byteLength;
        gl.bufferData(gl.ARRAY_BUFFER, geo.capacity, gl.DYNAMIC_DRAW);
      }
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, geo.data, 0, count * geo.stride);
    }

    function target(w, h) {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, hdr ? gl.RGBA16F : gl.RGBA8, w, h, 0, gl.RGBA,
        hdr ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const fbo = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
      return {texture, fbo, w, h};
    }
    let main = null, mips = [];
    function freeTargets() {
      for (const t of [main, ...mips]) {
        if (!t) continue;
        gl.deleteTexture(t.texture);
        gl.deleteFramebuffer(t.fbo);
      }
      main = null;
      mips = [];
    }

    const dustTextures = [null, null];
    let dustSource = null;
    function syncDust() {
      const tiles = scene.dust;
      if (tiles === dustSource) return;
      dustSource = tiles;
      tiles.forEach((tile, i) => {
        if (!dustTextures[i]) dustTextures[i] = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, dustTextures[i]);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, tile);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
      });
    }

    let lost = false;
    glCanvas.addEventListener("webglcontextlost", event => {
      event.preventDefault();
      lost = true;
      scene.fallback("WebGL 上下文丢失");
    });
    scene.host.insertBefore(glCanvas, scene.canvas);
    scene.canvas.classList.add("graph-sky-overlay");

    const toUnit = c => [c[0] / 255, c[1] / 255, c[2] / 255];
    const fullscreen = () => gl.drawArrays(gl.TRIANGLES, 0, 3);
    function bindTexture(unit, texture, uniform) {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.uniform1i(uniform, unit);
    }

    return {
      name: "gl",
      label: `WebGL 辉光原型${hdr ? "" : "（无浮点缓冲，辉光较弱）"}`,
      separate: true,
      resize(w, h, dpr) {
        glCanvas.width = Math.round(w * dpr);
        glCanvas.height = Math.round(h * dpr);
        glCanvas.style.width = `${w}px`;
        glCanvas.style.height = `${h}px`;
        if (lost) return;
        freeTargets();
        main = target(glCanvas.width, glCanvas.height);
        let mw = glCanvas.width, mh = glCanvas.height;
        for (let level = 0; level < 6; level++) {
          mw = Math.max(1, mw >> 1);
          mh = Math.max(1, mh >> 1);
          if (mw < 8 || mh < 8) break;
          mips.push(target(mw, mh));
        }
      },
      draw(t, still) {
        if (lost || !main) return;
        const {N, E, ES, ET, DX, DY, rank, hidden, radius, isTopic, width, height, dpr, view, palette, colors} = scene;
        syncDust();
        gl.bindFramebuffer(gl.FRAMEBUFFER, main.fbo);
        gl.viewport(0, 0, main.w, main.h);
        gl.disable(gl.BLEND);

        // 夜空与星尘（与 Canvas 版相同的配色和视差）
        gl.useProgram(sky.p);
        gl.uniform2f(sky.u.uSize, width, height);
        gl.uniform1f(sky.u.uDpr, dpr);
        gl.uniform3fv(sky.u.uInner, toUnit(palette.shade.map((v, i) => v + ([40, 52, 110][i] - v) * 0.32)));
        gl.uniform3fv(sky.u.uOuter, toUnit(palette.shade));
        const tiles = scene.dust;
        const sizes = tiles.map(tile => tile.width / dpr);
        const offset = (size, depth, v) => ((v * depth) % size + size) % size;
        gl.uniform2f(sky.u.uTile, sizes[0], sizes[1]);
        gl.uniform2f(sky.u.uOff0, offset(sizes[0], 0.08, view.x), offset(sizes[0], 0.08, view.y));
        gl.uniform2f(sky.u.uOff1, offset(sizes[1], 0.22, view.x), offset(sizes[1], 0.22, view.y));
        gl.uniform2f(sky.u.uDustAlpha, still ? 0.8 : 0.72 + 0.08 * Math.sin(t * 0.4),
          still ? 0.8 : 0.72 + 0.08 * Math.sin(t * 0.4 + 2));
        bindTexture(0, dustTextures[0], sky.u.uDust0);
        bindTexture(1, dustTextures[1], sky.u.uDust1);
        fullscreen();

        // 边：预乘 alpha 混合
        const zoom = view.zoom, line = scene.lineWidth();
        let data = reserve(edgeGeo, E), count = 0;
        for (let e = 0; e < E; e++) {
          const style = scene.edgeLook(e);
          if (!style || style.alpha < 0.004) continue;
          const s = ES[e], d = ET[e], o = count * 9;
          data[o] = DX[s] * zoom + view.x; data[o + 1] = DY[s] * zoom + view.y;
          data[o + 2] = DX[d] * zoom + view.x; data[o + 3] = DY[d] * zoom + view.y;
          data[o + 4] = style.color[0] / 255; data[o + 5] = style.color[1] / 255; data[o + 6] = style.color[2] / 255;
          data[o + 7] = style.alpha; data[o + 8] = line * style.width;
          count++;
        }
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        if (count) {
          upload(edgeGeo, count);
          gl.useProgram(lines.p);
          gl.uniform2f(lines.u.uSize, width, height);
          gl.uniform1f(lines.u.uDpr, dpr);
          gl.bindVertexArray(edgeGeo.vao);
          gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, count);
        }

        // 星云、光点与脉冲：加色混合
        const clouds = scene.nebulae();
        const pulses = still ? [] : scene.livePulses(t);
        data = reserve(spriteGeo, clouds.length + N + pulses.length * 4);
        count = 0;
        const push = (x, y, half, kind, color, a) => {
          const o = count * 8;
          data[o] = x; data[o + 1] = y; data[o + 2] = half; data[o + 3] = kind;
          data[o + 4] = color[0] / 255; data[o + 5] = color[1] / 255; data[o + 6] = color[2] / 255; data[o + 7] = a;
          count++;
        };
        for (const cloud of clouds) push(cloud.x, cloud.y, cloud.r, 1, cloud.color, cloud.strength);
        const sizeScale = Math.pow(zoom, 0.62);
        for (let o = N - 1; o >= 0; o--) {
          const i = rank[o];
          if (hidden[i]) continue;
          const x = DX[i] * zoom + view.x, y = DY[i] * zoom + view.y;
          const reach = Math.max(0.9, radius[i] * sizeScale) * 5;
          if (x < -reach || y < -reach || x > width + reach || y > height + reach) continue;
          const {r, a} = scene.nodeLook(i, t, still, sizeScale);
          push(x, y, r * 4, 0, colors[i], isTopic[i] ? Math.min(1, a * 1.1) : a);
        }
        const pr = Math.max(1.1, 1.5 * sizeScale);
        for (const {from, to, progress, a} of pulses) {
          for (let k = 0; k < 4; k++) {
            const q = Math.max(0, progress - k * 0.025);
            const x0 = DX[from] * zoom + view.x, y0 = DY[from] * zoom + view.y;
            const x1 = DX[to] * zoom + view.x, y1 = DY[to] * zoom + view.y;
            push(x0 + (x1 - x0) * q, y0 + (y1 - y0) * q, pr * 4 * (1 - k * 0.15), 0, colors[from], a * (1 - k * 0.24));
          }
        }
        gl.blendFunc(gl.ONE, gl.ONE);
        if (count) {
          upload(spriteGeo, count);
          gl.useProgram(sprites.p);
          gl.uniform2f(sprites.u.uSize, width, height);
          gl.bindVertexArray(spriteGeo.vao);
          gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, count);
        }
        gl.bindVertexArray(null);

        // Bloom：逐级降采样，再逐级 tent 升采样叠加回上一级
        gl.disable(gl.BLEND);
        gl.useProgram(down.p);
        gl.uniform1f(down.u.uThreshold, 0.22);
        gl.uniform1f(down.u.uKnee, 0.14);
        let source = main;
        mips.forEach((mip, level) => {
          gl.bindFramebuffer(gl.FRAMEBUFFER, mip.fbo);
          gl.viewport(0, 0, mip.w, mip.h);
          gl.uniform1f(down.u.uFirst, level === 0 ? 1 : 0);
          gl.uniform2f(down.u.uTexel, 1 / source.w, 1 / source.h);
          bindTexture(0, source.texture, down.u.uSrc);
          fullscreen();
          source = mip;
        });
        gl.useProgram(up.p);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE);
        for (let level = mips.length - 1; level > 0; level--) {
          const from = mips[level], to = mips[level - 1];
          gl.bindFramebuffer(gl.FRAMEBUFFER, to.fbo);
          gl.viewport(0, 0, to.w, to.h);
          gl.uniform2f(up.u.uTexel, 1 / from.w, 1 / from.h);
          bindTexture(0, from.texture, up.u.uSrc);
          fullscreen();
        }
        gl.disable(gl.BLEND);

        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, glCanvas.width, glCanvas.height);
        gl.useProgram(composite.p);
        bindTexture(0, main.texture, composite.u.uScene);
        bindTexture(1, mips.length ? mips[0].texture : main.texture, composite.u.uBloom);
        // 密集大图本身更亮，降低辉光强度以免糊成一片。
        gl.uniform1f(composite.u.uStrength, mips.length ? (N > 700 ? 0.6 : 0.75) : 0);
        fullscreen();
      },
      dispose() {
        freeTargets();
        glCanvas.remove();
        scene.canvas.classList.remove("graph-sky-overlay");
        gl.getExtension("WEBGL_lose_context")?.loseContext();
      },
    };
  };
})();
