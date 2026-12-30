"""Interactive standalone Chinese HTML report & SVG PCB viewer generator (v0.7)."""

from __future__ import annotations

import html
import json
from typing import Any

from .models import AuditResult, ProjectData
from .pcb_svg import build_overlay_scene, build_pcb_scene, safe_json_for_script

PCB_VIEWER_CSS = """
.pcb-card { padding: 18px 20px; }
.pcb-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }
.pcb-header h2 { margin: 0; font-size: 17px; display: flex; align-items: center; gap: 8px; }
.pcb-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.pcb-btn {
  background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
  padding: 5px 11px; border-radius: 8px; cursor: pointer; font-size: 12px; transition: all .15s ease;
}
.pcb-btn:hover { border-color: #4f7cff; background: #1c2c4a; }
.pcb-btn.active { background: #2563eb; border-color: #3b82f6; color: #fff; }
.pcb-controls {
  display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap;
  gap: 10px; padding: 10px 12px; background: var(--panel-2); border: 1px solid var(--border);
  border-radius: 10px; margin-bottom: 12px; font-size: 12px;
}
.layer-toggles { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.layer-chip {
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer; user-select: none;
  padding: 3px 8px; border-radius: 6px; background: rgba(255,255,255,.04); border: 1px solid var(--border);
}
.layer-chip input { margin: 0; accent-color: #3b82f6; }
.swatch { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
.pcb-stage-wrap {
  position: relative; background: #070c16; border: 1px solid var(--border); border-radius: 12px;
  overflow: hidden; height: 500px; user-select: none;
}
.pcb-stage-wrap.drag-over { border-color: #38bdf8; box-shadow: 0 0 0 2px rgba(56,189,248,.35) inset; }
.pcb-svg { width: 100%; height: 100%; display: block; cursor: grab; touch-action: none; }
.pcb-svg:active { cursor: grabbing; }
.pcb-hud {
  position: absolute; left: 12px; bottom: 12px; right: 12px; pointer-events: none;
  display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap;
}
.pcb-inspector {
  pointer-events: auto; background: rgba(11,18,32,.92); backdrop-filter: blur(8px);
  border: 1px solid #334a73; border-radius: 10px; padding: 10px 14px; font-size: 12px;
  max-width: 560px; color: var(--text); box-shadow: 0 8px 24px rgba(0,0,0,.45);
}
.pcb-inspector .ins-title { font-weight: 700; color: #7dd3fc; margin-bottom: 4px; }
.pcb-inspector .ins-meta { color: var(--muted); font-family: Consolas, monospace; font-size: 11px; }
.pcb-legend {
  pointer-events: auto; background: rgba(11,18,32,.88); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 10px; font-size: 11px; color: var(--muted);
  display: flex; gap: 10px; flex-wrap: wrap; align-items: center;
}
.pcb-drop-hint {
  position: absolute; top: 10px; right: 12px; pointer-events: auto;
  background: rgba(18,27,46,.88); border: 1px dashed #3b527c; border-radius: 8px;
  padding: 5px 10px; font-size: 11px; color: #93c5fd; cursor: pointer;
}
.pcb-drop-hint:hover { border-color: #60a5fa; color: #dbeafe; }
.pcb-prim { transition: opacity .15s ease; }
.pcb-prim:hover { filter: brightness(1.35); cursor: pointer; }
.pcb-dimmed { opacity: 0.16 !important; }
@keyframes jlcPulse {
  0%, 100% { stroke-opacity: 1; opacity: 1; }
  50% { stroke-opacity: 0.35; opacity: 0.45; }
}
.pcb-hl-ring {
  fill: rgba(250, 204, 21, 0.14); stroke: #facc15; stroke-width: 3.5; vector-effect: non-scaling-stroke;
  animation: jlcPulse 1.25s ease-in-out infinite; pointer-events: none;
}
.pcb-hl-line {
  stroke: #fde047; stroke-dasharray: 8 5; stroke-width: 2.5; vector-effect: non-scaling-stroke;
  pointer-events: none;
}
tr.finding-row { cursor: pointer; transition: background .12s ease; }
tr.finding-row:hover { background: rgba(59, 130, 246, 0.10); }
tr.finding-row.selected { background: rgba(250, 204, 21, 0.14); outline: 1px solid rgba(250, 204, 21, 0.45); }
tr.finding-row td:nth-child(1), tr.finding-row td:nth-child(2), tr.finding-row td:nth-child(3) { white-space: nowrap; }
tr.finding-row td:nth-child(2) code { white-space: nowrap; }
.locate-pill {
  display: inline-block; margin-left: 6px; padding: 1px 6px; border-radius: 6px; font-size: 11px;
  background: rgba(56,189,248,.16); color: #7dd3fc; border: 1px solid rgba(56,189,248,.35);
}
.diff-badge-add { background: rgba(34,197,94,.18); color: #4ade80; border: 1px solid rgba(34,197,94,.4); }
.diff-badge-rem { background: rgba(239,68,68,.18); color: #f87171; border: 1px solid rgba(239,68,68,.4); }
.diff-badge-mod { background: rgba(245,158,11,.18); color: #fbbf24; border: 1px solid rgba(245,158,11,.4); }
"""

PCB_VIEWER_JS = r"""
(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const LAYER_COLORS = { top: "#ef4444", bottom: "#3b82f6", inner: "#a855f7", multi: "#eab308" };
  const OVERLAY_COLORS = { added: "#22c55e", removed: "#ef4444", modified: "#f59e0b", modified_old: "#fb7185", unchanged: "#475569" };

  function el(tag, attrs, parent) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  // Client-side lightweight EasyEDA Pro V3/V2 parser for offline drag-and-drop preview
  function parseClientPcbText(text, filename) {
    const tracks = [], pads = [], vias = [], outlines = [], components = [], silkscreen = [];
    const lines = text.split(/\r?\n/);
    const copper = new Set([1, 2]);
    for (let i = 15; i <= 46; i++) copper.add(i);
    const addOutline = (x1, y1, x2, y2, sweep) => {
      let d = `M${x1} ${-y1}L${x2} ${-y2}`;
      if (sweep && Math.abs(sweep) > 0 && Math.abs(sweep) < 360) {
        const c = Math.hypot(x2 - x1, y2 - y1);
        const s = Math.sin(Math.abs(sweep) * Math.PI / 360);
        if (c > 1e-5 && Math.abs(s) > 1e-5) {
          const r = (c / (2 * s)).toFixed(3);
          d = `M${x1} ${-y1}A${r} ${r} 0 ${Math.abs(sweep) > 180 ? 1 : 0} ${sweep < 0 ? 1 : 0} ${x2} ${-y2}`;
        }
      }
      outlines.push({ x1, y1: -y1, x2, y2: -y2, d, pcb: "", status: "normal" });
    };
    const decodePath = (path) => {
      if (!Array.isArray(path) || !path.length) return;
      if (path[0] === "R" || path[0] === "RECT") {
        const [x, y, w, h] = path.slice(1, 5).map(Number);
        addOutline(x, y, x + w, y, 0); addOutline(x + w, y, x + w, y - h, 0);
        addOutline(x + w, y - h, x, y - h, 0); addOutline(x, y - h, x, y, 0);
        return;
      }
      let start = null, prev = null;
      for (let i = 0; i < path.length;) {
        const tok = path[i];
        let sweep = 0, pt = null;
        if (tok === "Z" || tok === "CLOSE") { pt = start; i++; }
        else if (tok === "L" || tok === "LINE") { i++; continue; }
        else if (tok === "ARC" || tok === "A") { sweep = Number(path[i + 1]) || 0; pt = [Number(path[i + 2]), Number(path[i + 3])]; i += 4; }
        else if (tok === "M") { start = prev = null; i++; continue; }
        else { pt = [Number(path[i]), Number(path[i + 1])]; i += 2; }
        if (!pt || !Number.isFinite(pt[0]) || !Number.isFinite(pt[1])) break;
        if (!prev) start = pt;
        else if (prev[0] !== pt[0] || prev[1] !== pt[1]) addOutline(prev[0], prev[1], pt[0], pt[1], sweep);
        prev = pt;
      }
    };

    const records = new Map();
    let inPcb = true;
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      if (line.includes("||")) {
        const idx = line.indexOf("||");
        const outerStr = line.slice(0, idx);
        let innerStr = line.slice(idx + 2);
        if (innerStr.endsWith("|")) innerStr = innerStr.slice(0, -1);
        let outer, inner;
        try { outer = JSON.parse(outerStr); } catch { continue; }
        const t = String(outer.type || "").toUpperCase();
        if (t === "DOCHEAD" || t === "DOCTYPE") {
          try { inner = JSON.parse(innerStr); } catch { inner = {}; }
          inPcb = String(inner.docType || "").toUpperCase() === "PCB";
          continue;
        }
        if (!inPcb) continue;
        const key = `${t}:${outer.id || ""}`;
        const tk = Number(outer.ticket || 0);
        if (!innerStr || innerStr === '""' || innerStr === "null") { records.delete(key); continue; }
        try { inner = JSON.parse(innerStr); } catch { continue; }
        const prev = records.get(key);
        if (!prev || tk >= prev.tk) records.set(key, { t, id: String(outer.id || ""), tk, d: inner });
      } else if (line.startsWith("[")) {
        let arr;
        try { arr = JSON.parse(line); } catch { continue; }
        if (!Array.isArray(arr) || !arr.length) continue;
        const t = String(arr[0]).toUpperCase();
        if (t === "LINE" && arr.length >= 9) {
          const isReal = arr.length >= 10 && typeof arr[2] === "number" && typeof arr[3] === "string";
          const net = isReal ? arr[3] : arr[2];
          const layer = Number(isReal ? arr[4] : arr[3]) || 1;
          const [x1, y1, x2, y2, w] = (isReal ? arr.slice(5, 10) : arr.slice(4, 9)).map(Number);
          if (layer === 11) addOutline(x1, y1, x2, y2, 0);
          else if (copper.has(layer)) tracks.push({ id: String(arr[1]), net: String(net || ""), layer, lg: layer === 1 ? "top" : (layer === 2 ? "bottom" : "inner"), w: Math.max(w || 6, 1), raw_w: w || 0, len: Number(Math.hypot(x2 - x1, y2 - y1).toFixed(1)), x1, y1: -y1, x2, y2: -y2, pwr: false, pcb: "", status: "normal" });
        } else if (t === "POLY" && arr.length >= 7) {
          const layer = Number(typeof arr[2] === "number" ? (typeof arr[3] === "string" ? arr[4] : arr[2]) : arr[3]);
          const path = arr.find((x) => Array.isArray(x));
          if (layer === 11 && path) decodePath(path);
        } else if (t === "VIA" && arr.length >= 7) {
          const isReal = arr.length >= 9 && typeof arr[2] === "number" && typeof arr[3] === "string";
          const net = isReal ? arr[3] : arr[2];
          const [cx, cy, drill, diam] = (isReal ? arr.slice(5, 9) : arr.slice(3, 7)).map(Number);
          vias.push({ id: String(arr[1]), net: String(net || ""), cx, cy: -cy, d: Math.max(diam || 24, 4), raw_d: diam || 0, drill: drill || 0, status: "normal" });
        } else if (t === "PAD" && arr.length >= 10) {
          const net = String(arr[3] || ""); const layer = Number(arr[4]) || 1;
          const [cx, cy, w, h] = arr.slice(6, 10).map(Number);
          pads.push({ id: String(arr[1]), net, des: "", num: String(arr[5] || ""), layer, lg: layer === 1 ? "top" : (layer === 2 ? "bottom" : "multi"), cx, cy: -cy, w: Math.max(w || 20, 4), h: Math.max(h || 20, 4), rx: 4, hole: 0, ang: 0, pcb: "", status: "normal" });
        }
      }
    }

    for (const rec of records.values()) {
      const { t, id, d } = rec;
      if ((t === "LINE" || t === "TRACK") && d) {
        const layer = Number(d.layerId ?? d.layer ?? 1);
        const x1 = Number(d.startX), y1 = Number(d.startY), x2 = Number(d.endX), y2 = Number(d.endY);
        if (![x1, y1, x2, y2].every(Number.isFinite)) continue;
        if (layer === 11) { addOutline(x1, y1, x2, y2, 0); continue; }
        if (!copper.has(layer)) continue;
        const w = Number(d.widthMil ?? d.width ?? 10);
        tracks.push({ id, net: String(d.netName ?? d.net ?? ""), layer, lg: layer === 1 ? "top" : (layer === 2 ? "bottom" : "inner"), w: Math.max(w, 1), raw_w: w, len: Number(Math.hypot(x2 - x1, y2 - y1).toFixed(1)), x1, y1: -y1, x2, y2: -y2, pwr: false, pcb: "", status: "normal" });
      } else if (t === "POLY" && Number(d.layerId ?? d.layer ?? 0) === 11) {
        decodePath(d.path || d.points || []);
      } else if (t === "VIA" && d) {
        const cx = Number(d.centerX ?? d.x ?? 0), cy = Number(d.centerY ?? d.y ?? 0);
        const diam = Number(d.viaDiameter ?? d.diameter ?? 24), drill = Number(d.holeDiameter ?? d.drill ?? 12);
        vias.push({ id, net: String(d.netName ?? d.net ?? ""), cx, cy: -cy, d: Math.max(diam, 4), raw_d: diam, drill, status: "normal" });
      } else if (t === "PAD" && d) {
        const dp = d.defaultPad || {}; const hole = d.hole || {};
        const cx = Number(d.centerX ?? d.x ?? 0), cy = Number(d.centerY ?? d.y ?? 0);
        const w = Math.max(Number(dp.width ?? d.width ?? 20), 4), h = Math.max(Number(dp.height ?? d.height ?? 20), 4);
        const layer = Number(d.layerId ?? d.layer ?? 1), holeW = Number(hole.width ?? d.holeDiameter ?? 0);
        const pt = String(dp.padType || "").toUpperCase();
        const rx = pt === "RECT" ? 0 : Math.min(w / 2, h / 2);
        pads.push({ id, net: String(d.netName ?? d.net ?? ""), des: "", num: String(d.num ?? ""), layer, lg: holeW > 0 || layer === 11 || layer === 12 ? "multi" : (layer === 1 ? "top" : (layer === 2 ? "bottom" : "inner")), cx, cy: -cy, w, h, rx, hole: holeW, ang: -Number(d.padAngle ?? 0), pcb: "", status: "normal" });
      } else if (t === "COMPONENT" && d) {
        const x = Number(d.x), y = Number(d.y);
        if (Number.isFinite(x) && Number.isFinite(y)) {
          components.push({ des: String(d.designator || d.name || id), val: String(d.value || ""), fp: String(d.footprint || ""), lcsc: "", x, y: -y, pcb: "", status: "normal" });
        }
      } else if (t === "STRING" && (Number(d.layerId) === 3 || Number(d.layerId) === 4) && d.text) {
        silkscreen.push({ id, layer: Number(d.layerId), x: Number(d.x || 0), y: -Number(d.y || 0), text: String(d.text), size: Math.min(Math.max(Number(d.fontSize || 35), 16), 72) });
      }
    }

    const xs = [], ys = [];
    const pushPt = (x, y, r) => { xs.push(x - r, x + r); ys.push(y - r, y + r); };
    outlines.forEach((s) => { pushPt(s.x1, s.y1, 10); pushPt(s.x2, s.y2, 10); });
    tracks.forEach((t) => { pushPt(t.x1, t.y1, t.w / 2); pushPt(t.x2, t.y2, t.w / 2); });
    vias.forEach((v) => pushPt(v.cx, v.cy, v.d / 2));
    pads.forEach((p) => pushPt(p.cx, p.cy, Math.hypot(p.w, p.h) / 2));
    components.forEach((c) => pushPt(c.x, c.y, 20));
    const minX = xs.length ? Math.min(...xs) : 0, maxX = xs.length ? Math.max(...xs) : 1000;
    const minY = ys.length ? Math.min(...ys) : 0, maxY = ys.length ? Math.max(...ys) : 600;
    const spanX = Math.max(maxX - minX, 120), spanY = Math.max(maxY - minY, 120);
    const pad = Math.max(spanX, spanY) * 0.07 + 20;
    return {
      mode: "audit",
      project_name: filename,
      has_pcb: true,
      viewbox: { x: minX - pad, y: minY - pad, w: spanX + 2 * pad, h: spanY + 2 * pad, board_w_mm: Number((spanX * 0.0254).toFixed(2)), board_h_mm: Number((spanY * 0.0254).toFixed(2)) },
      counts: { tracks: tracks.length, vias: vias.length, pads: pads.length, outlines: outlines.length, components: components.length, silkscreen: silkscreen.length },
      outlines, tracks, vias, pads, components, silkscreen, locators: [],
    };
  }

  class PcbViewer {
    constructor(root, scenes) {
      this.root = root;
      this.scenes = scenes;
      this.activeKey = scenes.overlay && !scenes.audit ? "overlay" : (scenes.audit ? "audit" : "overlay");
      this.overlayFilter = "all"; // all | changes | v1 | v2
      this.svg = root.querySelector("svg.pcb-svg");
      this.stage = root.querySelector(".pcb-stage-wrap");
      this.inspector = root.querySelector(".pcb-inspector");
      this.legendEl = root.querySelector(".pcb-legend");
      this.titleEl = root.querySelector(".pcb-scene-title");
      this.visible = { top: true, bottom: true, inner: true, multi: true, vias: true, outline: true, silk: true, comps: true };
      this.vb = { x: 0, y: 0, w: 1000, h: 600 };
      this.baseVb = { ...this.vb };
      this.panning = false;
      this.panStart = null;
      this.selectedFinding = -1;
      this.bindControls();
      this.render();
    }

    currentScene() {
      return this.scenes[this.activeKey] || this.scenes.audit || this.scenes.overlay;
    }

    loadScenes(scenes) {
      this.scenes = scenes;
      this.activeKey = scenes.overlay && !scenes.audit ? "overlay" : (scenes.audit ? "audit" : "overlay");
      this.overlayFilter = "all";
      this.root.querySelectorAll("[data-scene-tab]").forEach((b) => b.classList.toggle("active", b.dataset.sceneTab === this.activeKey));
      this.root.querySelectorAll("[data-ov-mode]").forEach((b) => b.classList.toggle("active", b.dataset.ovMode === "all"));
      const ovBar = this.root.querySelector(".overlay-modes");
      if (ovBar) ovBar.style.display = this.activeKey === "overlay" ? "flex" : "none";
      this.clearHighlight();
      this.render();
    }

    setScene(key) {
      if (!this.scenes[key]) return;
      this.activeKey = key;
      this.root.querySelectorAll("[data-scene-tab]").forEach((b) => b.classList.toggle("active", b.dataset.sceneTab === key));
      const ovBar = this.root.querySelector(".overlay-modes");
      if (ovBar) ovBar.style.display = key === "overlay" ? "flex" : "none";
      this.clearHighlight();
      this.render();
    }

    setOverlayFilter(mode) {
      this.overlayFilter = mode;
      this.root.querySelectorAll("[data-ov-mode]").forEach((b) => b.classList.toggle("active", b.dataset.ovMode === mode));
      this.render();
    }

    applyViewBox() {
      this.svg.setAttribute("viewBox", `${this.vb.x.toFixed(2)} ${this.vb.y.toFixed(2)} ${this.vb.w.toFixed(2)} ${this.vb.h.toFixed(2)}`);
    }

    fitBoard() {
      this.vb = { ...this.baseVb };
      this.applyViewBox();
    }

    zoomAt(factor, clientX, clientY) {
      const rect = this.svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const rx = (clientX - rect.left) / rect.width;
      const ry = (clientY - rect.top) / rect.height;
      const newW = Math.min(this.baseVb.w * 8, Math.max(this.baseVb.w * 0.04, this.vb.w * factor));
      const newH = newW * (this.vb.h / this.vb.w);
      this.vb.x += (this.vb.w - newW) * rx;
      this.vb.y += (this.vb.h - newH) * ry;
      this.vb.w = newW;
      this.vb.h = newH;
      this.applyViewBox();
    }

    bindControls() {
      this.root.querySelectorAll("[data-scene-tab]").forEach((btn) => {
        btn.addEventListener("click", () => this.setScene(btn.dataset.sceneTab));
      });
      this.root.querySelectorAll("[data-ov-mode]").forEach((btn) => {
        btn.addEventListener("click", () => this.setOverlayFilter(btn.dataset.ovMode));
      });
      this.root.querySelectorAll("input[data-layer]").forEach((cb) => {
        cb.addEventListener("change", () => {
          this.visible[cb.dataset.layer] = cb.checked;
          const grp = this.svg.querySelector(`g[data-layer-group="${cb.dataset.layer}"]`);
          if (grp) grp.style.display = cb.checked ? "" : "none";
        });
      });
      const resetBtn = this.root.querySelector("[data-action='reset']");
      if (resetBtn) resetBtn.addEventListener("click", () => { this.clearHighlight(); this.fitBoard(); });
      const zoomIn = this.root.querySelector("[data-action='zoom-in']");
      if (zoomIn) zoomIn.addEventListener("click", () => {
        const r = this.svg.getBoundingClientRect();
        this.zoomAt(0.75, r.left + r.width / 2, r.top + r.height / 2);
      });
      const zoomOut = this.root.querySelector("[data-action='zoom-out']");
      if (zoomOut) zoomOut.addEventListener("click", () => {
        const r = this.svg.getBoundingClientRect();
        this.zoomAt(1.33, r.left + r.width / 2, r.top + r.height / 2);
      });

      // Pan & Wheel zoom
      this.svg.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.zoomAt(e.deltaY > 0 ? 1.18 : 0.84, e.clientX, e.clientY);
      }, { passive: false });
      this.svg.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        this.panning = true;
        this.panStart = { x: e.clientX, y: e.clientY, vx: this.vb.x, vy: this.vb.y };
        this.svg.setPointerCapture(e.pointerId);
      });
      this.svg.addEventListener("pointermove", (e) => {
        if (!this.panning || !this.panStart) return;
        const rect = this.svg.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const dx = (e.clientX - this.panStart.x) * (this.vb.w / rect.width);
        const dy = (e.clientY - this.panStart.y) * (this.vb.h / rect.height);
        this.vb.x = this.panStart.vx - dx;
        this.vb.y = this.panStart.vy - dy;
        this.applyViewBox();
      });
      const stopPan = () => { this.panning = false; this.panStart = null; };
      this.svg.addEventListener("pointerup", stopPan);
      this.svg.addEventListener("pointercancel", stopPan);

      // Drag-and-drop offline .epcb2 / .epcb file preview right on the canvas
      const fileInput = this.root.querySelector("input.pcb-drop-input");
      const dropHint = this.root.querySelector(".pcb-drop-hint");
      if (dropHint && fileInput) {
        dropHint.addEventListener("click", () => fileInput.click());
        fileInput.addEventListener("change", () => {
          if (fileInput.files && fileInput.files.length) this.handleDroppedFiles(fileInput.files);
        });
      }
      if (this.stage) {
        ["dragenter", "dragover"].forEach((ev) => this.stage.addEventListener(ev, (e) => {
          e.preventDefault(); this.stage.classList.add("drag-over");
        }));
        ["dragleave", "drop"].forEach((ev) => this.stage.addEventListener(ev, (e) => {
          e.preventDefault(); this.stage.classList.remove("drag-over");
        }));
        this.stage.addEventListener("drop", (e) => {
          if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
            this.handleDroppedFiles(e.dataTransfer.files);
          }
        });
      }
    }

    async handleDroppedFiles(fileList) {
      const files = Array.from(fileList);
      const pcbFile = files.find((f) => /\.(epcb2|epcb|epru)$/i.test(f.name)) || files[0];
      if (!pcbFile) return;
      if (/\.(epro|epro2|zip)$/i.test(pcbFile.name)) {
        this.setInspector("提示：检测到压缩归档包", `${pcbFile.name} 为 ZIP 归档；离线静态页请拖入解包后的 .epcb2/.epcb 文件，或运行 jlc-guard serve 启动本地工作台直接拖入 .epro/.epro2 完整审查。`);
        return;
      }
      const text = await pcbFile.text();
      const parsed = parseClientPcbText(text, pcbFile.name);
      this.scenes.audit = parsed;
      this.activeKey = "audit";
      this.clearHighlight();
      this.render();
      this.setInspector(`已离线加载：${pcbFile.name}`, `走线 ${parsed.counts.tracks} · 焊盘 ${parsed.counts.pads} · 过孔 ${parsed.counts.vias} · 板框段 ${parsed.counts.outlines} · 尺寸 ${parsed.viewbox.board_w_mm}×${parsed.viewbox.board_h_mm} mm`);
    }

    setInspector(title, meta) {
      if (!this.inspector) return;
      this.inspector.innerHTML = `<div class="ins-title"></div><div class="ins-meta"></div>`;
      this.inspector.querySelector(".ins-title").textContent = title;
      this.inspector.querySelector(".ins-meta").textContent = meta;
    }

    shouldShowStatus(status) {
      if (this.activeKey !== "overlay") return true;
      if (this.overlayFilter === "all") return true;
      if (this.overlayFilter === "changes") return status !== "unchanged";
      if (this.overlayFilter === "v1") return status === "unchanged" || status === "removed" || status === "modified_old";
      if (this.overlayFilter === "v2") return status === "unchanged" || status === "added" || status === "modified";
      return true;
    }

    strokeColor(lg, status) {
      if (this.activeKey === "overlay") return OVERLAY_COLORS[status] || "#94a3b8";
      return LAYER_COLORS[lg] || "#94a3b8";
    }

    render() {
      const scene = this.currentScene();
      this.svg.innerHTML = "";
      if (!scene) return;
      this.baseVb = { x: scene.viewbox.x, y: scene.viewbox.y, w: scene.viewbox.w, h: scene.viewbox.h };
      this.fitBoard();
      if (this.titleEl) {
        const dim = scene.viewbox.board_w_mm ? ` · 约 ${scene.viewbox.board_w_mm} × ${scene.viewbox.board_h_mm} mm` : "";
        this.titleEl.textContent = scene.mode === "overlay"
          ? `V1 → V2 叠加对比（${scene.old_name} → ${scene.new_name}${dim}）`
          : `PCB 交互审查看板 · ${scene.project_name}${dim}`;
      }
      if (this.legendEl) {
        this.legendEl.innerHTML = scene.mode === "overlay"
          ? '<span class="swatch" style="background:#22c55e"></span>新增 ' +
            '<span class="swatch" style="background:#ef4444"></span>删除 ' +
            '<span class="swatch" style="background:#f59e0b"></span>修改 ' +
            '<span class="swatch" style="background:#475569"></span>未变更'
          : '<span class="swatch" style="background:#ef4444"></span>顶层 ' +
            '<span class="swatch" style="background:#3b82f6"></span>底层 ' +
            '<span class="swatch" style="background:#eab308"></span>通孔焊盘 ' +
            '<span class="swatch" style="background:#cbd5e1"></span>过孔 ' +
            '<span class="swatch" style="background:#facc15"></span>板框';
      }

      // Subtle background grid
      const defs = el("defs", {}, this.svg);
      const gridStep = Math.max(50, Math.round(scene.viewbox.w / 24 / 10) * 10);
      const pat = el("pattern", { id: "pcbGrid", width: gridStep, height: gridStep, patternUnits: "userSpaceOnUse" }, defs);
      el("path", { d: `M ${gridStep} 0 L 0 0 0 ${gridStep}`, fill: "none", stroke: "#132038", "stroke-width": Math.max(0.6, scene.viewbox.w * 0.0008) }, pat);
      el("rect", { x: scene.viewbox.x - scene.viewbox.w * 4, y: scene.viewbox.y - scene.viewbox.h * 4, width: scene.viewbox.w * 9, height: scene.viewbox.h * 9, fill: "url(#pcbGrid)" }, this.svg);

      const gOutline = el("g", { "data-layer-group": "outline" }, this.svg);
      const gBottom = el("g", { "data-layer-group": "bottom" }, this.svg);
      const gInner = el("g", { "data-layer-group": "inner" }, this.svg);
      const gTop = el("g", { "data-layer-group": "top" }, this.svg);
      const gMulti = el("g", { "data-layer-group": "multi" }, this.svg);
      const gVias = el("g", { "data-layer-group": "vias" }, this.svg);
      const gSilk = el("g", { "data-layer-group": "silk" }, this.svg);
      const gComps = el("g", { "data-layer-group": "comps" }, this.svg);
      this.gHighlight = el("g", { "data-layer-group": "highlight" }, this.svg);

      const layerMap = { top: gTop, bottom: gBottom, inner: gInner, multi: gMulti };
      const outlineStroke = Math.max(3, scene.viewbox.w * 0.0022);

      // 1. Board outline
      for (const seg of scene.outlines || []) {
        if (!this.shouldShowStatus(seg.status)) continue;
        const col = this.activeKey === "overlay" ? (seg.status === "unchanged" ? "#a16207" : OVERLAY_COLORS[seg.status]) : "#facc15";
        el("path", {
          d: seg.d, fill: "none", stroke: col, "stroke-width": outlineStroke, "stroke-linecap": "round",
          "stroke-dasharray": seg.status === "removed" ? "14 8" : undefined,
          class: "pcb-prim pcb-outline-seg",
        }, gOutline);
      }

      // 2. Tracks
      for (const t of scene.tracks || []) {
        if (!this.shouldShowStatus(t.status)) continue;
        const parent = layerMap[t.lg] || gTop;
        const col = this.strokeColor(t.lg, t.status);
        const opacity = this.activeKey === "overlay" ? (t.status === "unchanged" ? 0.32 : (t.status === "modified_old" ? 0.45 : 0.95)) : 0.88;
        const line = el("line", {
          x1: t.x1, y1: t.y1, x2: t.x2, y2: t.y2,
          stroke: col, "stroke-width": t.w, "stroke-linecap": "round", "stroke-opacity": opacity,
          "stroke-dasharray": (t.status === "removed" || t.status === "modified_old") ? "10 6" : undefined,
          class: "pcb-prim", "data-kind": "track", "data-pid": t.id, "data-net": t.net, "data-status": t.status,
        }, parent);
        const info = `走线 ${t.id} · 网络 ${t.net || "无"} · L${t.layer} · 线宽 ${t.raw_w} mil · 长 ${t.len} mil${t.diff_note ? " · " + t.diff_note : ""}`;
        line.addEventListener("click", (e) => { e.stopPropagation(); this.inspectPrimitive(line, info, [t.x1, t.y1, t.x2, t.y2]); });
      }

      // 3. Pads
      for (const p of scene.pads || []) {
        if (!this.shouldShowStatus(p.status)) continue;
        const parent = layerMap[p.lg] || gTop;
        const col = this.strokeColor(p.lg, p.status);
        const opacity = this.activeKey === "overlay" ? (p.status === "unchanged" ? 0.30 : (p.status === "modified_old" ? 0.40 : 0.95)) : 0.92;
        const g = el("g", {
          transform: p.ang ? `rotate(${p.ang} ${p.cx} ${p.cy})` : undefined,
          class: "pcb-prim", "data-kind": "pad", "data-pid": p.id, "data-net": p.net, "data-des": p.des, "data-status": p.status,
        }, parent);
        el("rect", {
          x: p.cx - p.w / 2, y: p.cy - p.h / 2, width: p.w, height: p.h, rx: p.rx, ry: p.rx,
          fill: col, "fill-opacity": opacity, stroke: "#0b1220", "stroke-width": Math.min(p.w, p.h) * 0.06,
        }, g);
        if (p.hole > 0) {
          el("circle", { cx: p.cx, cy: p.cy, r: p.hole / 2, fill: "#070c16" }, g);
        }
        const info = `焊盘 ${p.des ? p.des + "." + p.num : p.id} (${p.id}) · 网络 ${p.net || "无"} · L${p.layer} · ${p.w}×${p.h} mil${p.hole ? " · 孔 " + p.hole + " mil" : ""}${p.diff_note ? " · " + p.diff_note : ""}`;
        g.addEventListener("click", (e) => { e.stopPropagation(); this.inspectPrimitive(g, info, [p.cx - p.w / 2, p.cy - p.h / 2, p.cx + p.w / 2, p.cy + p.h / 2]); });
      }

      // 4. Vias
      for (const v of scene.vias || []) {
        if (!this.shouldShowStatus(v.status)) continue;
        const col = this.activeKey === "overlay" ? OVERLAY_COLORS[v.status] : "#cbd5e1";
        const opacity = this.activeKey === "overlay" ? (v.status === "unchanged" ? 0.32 : (v.status === "modified_old" ? 0.45 : 0.96)) : 0.94;
        const g = el("g", {
          class: "pcb-prim", "data-kind": "via", "data-pid": v.id, "data-net": v.net, "data-status": v.status,
        }, gVias);
        el("circle", { cx: v.cx, cy: v.cy, r: v.d / 2, fill: col, "fill-opacity": opacity, stroke: "#0f172a", "stroke-width": 0.8 }, g);
        if (v.drill > 0) {
          el("circle", { cx: v.cx, cy: v.cy, r: Math.min(v.drill / 2, v.d * 0.45), fill: "#070c16" }, g);
        }
        const info = `过孔 ${v.id} · 网络 ${v.net || "无"} · 钻孔 ${v.drill} mil · 外径 ${v.raw_d} mil · (${(v.cx * 0.0254).toFixed(2)}, ${(-v.cy * 0.0254).toFixed(2)}) mm${v.diff_note ? " · " + v.diff_note : ""}`;
        g.addEventListener("click", (e) => { e.stopPropagation(); this.inspectPrimitive(g, info, [v.cx - v.d / 2, v.cy - v.d / 2, v.cx + v.d / 2, v.cy + v.d / 2]); });
      }

      // 5. Silkscreen
      for (const s of scene.silkscreen || []) {
        const txt = el("text", {
          x: s.x, y: s.y, fill: s.layer === 4 ? "#67e8f9" : "#e2e8f0", "fill-opacity": 0.65,
          "font-size": s.size, "font-family": "Consolas, monospace", "dominant-baseline": "middle",
          class: "pcb-prim", "data-kind": "silk", "data-silk-id": s.id,
        }, gSilk);
        txt.textContent = s.text;
      }

      // 6. Placed component markers
      const markerR = Math.max(8, scene.viewbox.w * 0.005);
      for (const c of scene.components || []) {
        if (!this.shouldShowStatus(c.status)) continue;
        const col = this.activeKey === "overlay" ? OVERLAY_COLORS[c.status] : "#38bdf8";
        const g = el("g", { class: "pcb-prim", "data-kind": "comp", "data-des": c.des, "data-status": c.status }, gComps);
        el("line", { x1: c.x - markerR, y1: c.y, x2: c.x + markerR, y2: c.y, stroke: col, "stroke-width": Math.max(1.2, markerR * 0.16), "stroke-opacity": 0.7 }, g);
        el("line", { x1: c.x, y1: c.y - markerR, x2: c.x, y2: c.y + markerR, stroke: col, "stroke-width": Math.max(1.2, markerR * 0.16), "stroke-opacity": 0.7 }, g);
        const label = el("text", {
          x: c.x + markerR * 1.1, y: c.y - markerR * 0.4, fill: col, "fill-opacity": 0.9,
          "font-size": Math.max(18, markerR * 2.1), "font-family": "Consolas, monospace", "font-weight": "600",
        }, g);
        label.textContent = c.des;
        const info = `器件 ${c.des} (${c.val || "无标称值"}) · 封装 ${c.fp || "-"} · LCSC ${c.lcsc || "未填"} · (${(c.x * 0.0254).toFixed(2)}, ${(-c.y * 0.0254).toFixed(2)}) mm`;
        g.addEventListener("click", (e) => { e.stopPropagation(); this.inspectPrimitive(g, info, [c.x - 30, c.y - 30, c.x + 30, c.y + 30]); });
      }

      // Respect current layer visibility checkboxes
      for (const [layer, vis] of Object.entries(this.visible)) {
        const grp = this.svg.querySelector(`g[data-layer-group="${layer}"]`);
        if (grp) grp.style.display = vis ? "" : "none";
      }

      const c = scene.counts || scene.diff_stats || {};
      if (scene.mode === "overlay") {
        this.setInspector("叠加对比已就绪", `新增(绿): ${c.added || 0} · 删除(红): ${c.removed || 0} · 修改(橙): ${c.modified || 0} · 未变: ${c.unchanged || 0} ｜ 滚轮缩放，拖拽平移，点击任意图元查看详情`);
      } else {
        this.setInspector("点击下方问题行自动定位并高亮对应图元", `走线 ${c.tracks || 0} · 焊盘 ${c.pads || 0} · 过孔 ${c.vias || 0} · 板框段 ${c.outlines || 0} · 器件 ${c.components || 0} ｜ 滚轮缩放，拖拽平移`);
      }
    }

    inspectPrimitive(node, info, box) {
      this.clearHighlight();
      this.drawHighlightBoxes([box]);
      // Bidirectional link: highlight matching finding row if this primitive is referenced
      const pid = node.getAttribute("data-pid") || "";
      const des = node.getAttribute("data-des") || "";
      const net = node.getAttribute("data-net") || "";
      const scene = this.currentScene();
      if (scene && Array.isArray(scene.locators)) {
        const hitIdx = scene.locators.findIndex((loc) => (
          (pid && (loc.pids || []).includes(pid)) ||
          (des && (loc.designators || []).includes(des)) ||
          (net && (loc.nets || []).includes(net))
        ));
        if (hitIdx >= 0) {
          const row = document.querySelector(`tr.finding-row[data-finding-index="${hitIdx}"]`);
          if (row) row.classList.add("selected");
        }
      }
      this.setInspector("已选中 PCB 图元", info);
    }

    clearHighlight() {
      if (this.gHighlight) this.gHighlight.innerHTML = "";
      this.svg.querySelectorAll(".pcb-dimmed").forEach((n) => n.classList.remove("pcb-dimmed"));
      document.querySelectorAll("tr.finding-row.selected").forEach((tr) => tr.classList.remove("selected"));
      this.selectedFinding = -1;
    }

    drawHighlightBoxes(boxes, pairPts) {
      if (!this.gHighlight) return;
      this.gHighlight.innerHTML = "";
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const b of boxes) {
        const x1 = Math.min(b[0], b[2]), y1 = Math.min(b[1], b[3]);
        const x2 = Math.max(b[0], b[2]), y2 = Math.max(b[1], b[3]);
        minX = Math.min(minX, x1); minY = Math.min(minY, y1);
        maxX = Math.max(maxX, x2); maxY = Math.max(maxY, y2);
        const pad = Math.max(14, Math.max(x2 - x1, y2 - y1) * 0.16);
        el("rect", {
          x: x1 - pad, y: y1 - pad, width: (x2 - x1) + 2 * pad, height: (y2 - y1) + 2 * pad,
          rx: Math.min(18, pad * 0.6), class: "pcb-hl-ring",
        }, this.gHighlight);
      }
      if (pairPts && pairPts.length === 2) {
        const [a, b] = pairPts;
        el("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: "pcb-hl-line" }, this.gHighlight);
      }
      if (Number.isFinite(minX)) {
        const spanW = Math.max(maxX - minX, this.baseVb.w * 0.18, 120);
        const spanH = Math.max(maxY - minY, this.baseVb.h * 0.18, 120);
        const pad = Math.max(spanW, spanH) * 0.55;
        const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
        const aspect = this.baseVb.w / Math.max(this.baseVb.h, 1);
        let w = spanW + 2 * pad, h = spanH + 2 * pad;
        if (w / h > aspect) h = w / aspect; else w = h * aspect;
        this.vb = { x: cx - w / 2, y: cy - h / 2, w, h };
        this.applyViewBox();
      }
    }

    focusFinding(index, rowEl) {
      if (this.activeKey !== "audit" && this.scenes.audit) this.setScene("audit");
      const scene = this.currentScene();
      if (!scene || !scene.locators || !scene.locators[index]) return;
      const loc = scene.locators[index];
      this.clearHighlight();
      if (rowEl) rowEl.classList.add("selected");
      this.selectedFinding = index;

      const pidSet = new Set(loc.pids || []);
      const desSet = new Set(loc.designators || []);
      const netSet = new Set(loc.nets || []);
      const silkSet = new Set(loc.silk_ids || []);
      const matchedNodes = [];
      const boxes = [];

      this.svg.querySelectorAll(".pcb-prim").forEach((node) => {
        const pid = node.getAttribute("data-pid") || "";
        const des = node.getAttribute("data-des") || "";
        const net = node.getAttribute("data-net") || "";
        const sid = node.getAttribute("data-silk-id") || "";
        const isOutline = node.classList.contains("pcb-outline-seg");
        const hit = (
          (loc.highlight_outline && isOutline) ||
          (pid && pidSet.has(pid)) ||
          (des && desSet.has(des)) ||
          (net && netSet.has(net)) ||
          (sid && silkSet.has(sid))
        );
        if (hit) {
          matchedNodes.push(node);
          try {
            const bb = node.getBBox();
            if (bb && Number.isFinite(bb.x)) boxes.push([bb.x, bb.y, bb.x + bb.width, bb.y + bb.height]);
          } catch {}
        }
      });

      if (matchedNodes.length > 0) {
        const hitSet = new Set(matchedNodes);
        this.svg.querySelectorAll(".pcb-prim").forEach((node) => {
          if (!hitSet.has(node) && !node.classList.contains("pcb-outline-seg")) node.classList.add("pcb-dimmed");
        });
        let pairPts = null;
        if (loc.measure_pair && loc.measure_pair.length === 2) {
          const comps = scene.components || [];
          const p1 = comps.find((c) => c.des === loc.measure_pair[0]);
          const p2 = comps.find((c) => c.des === loc.measure_pair[1]);
          if (p1 && p2) pairPts = [p1, p2];
        }
        this.drawHighlightBoxes(boxes, pairPts);
        this.setInspector(`定位成功：${loc.rule_id} · ${loc.target}（命中 ${matchedNodes.length} 个图元）`, `${loc.title} — ${loc.message}`);
        this.root.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } else {
        this.fitBoard();
        this.setInspector(`无可定位 PCB 图元：${loc.rule_id} · ${loc.target}`, `${loc.title}（该问题属于原理图/未放置器件或当前工程无对应 PCB 坐标）`);
      }
    }
  }

  window.JlcPcbViewer = PcbViewer;
  window.parseClientPcbText = parseClientPcbText;
})();
"""


def _render_pcb_viewer_card(
    audit_scene: dict[str, Any] | None = None,
    overlay_scene: dict[str, Any] | None = None,
    allow_offline_drop: bool = True,
) -> str:
    """Render the interactive SVG PCB Viewer card HTML + JSON scene script."""
    if not audit_scene and not overlay_scene:
        return ""
    scenes_payload: dict[str, Any] = {}
    if audit_scene:
        scenes_payload["audit"] = audit_scene
    if overlay_scene:
        scenes_payload["overlay"] = overlay_scene

    has_both = bool(audit_scene and overlay_scene)
    default_is_overlay = bool(overlay_scene and not audit_scene)
    tab_buttons = ""
    if has_both:
        tab_buttons = """
        <div class="pcb-tabs">
          <button class="pcb-btn active" data-scene-tab="audit">当前 PCB 审查看板</button>
          <button class="pcb-btn" data-scene-tab="overlay">V1 → V2 叠加对比</button>
        </div>"""

    overlay_modes_display = "flex" if default_is_overlay else "none"
    overlay_bar = f"""
      <div class="pcb-tabs overlay-modes" style="display:{overlay_modes_display}">
        <button class="pcb-btn active" data-ov-mode="all">叠加对比</button>
        <button class="pcb-btn" data-ov-mode="changes">仅看变更</button>
        <button class="pcb-btn" data-ov-mode="v1">仅 V1</button>
        <button class="pcb-btn" data-ov-mode="v2">仅 V2</button>
      </div>"""

    drop_html = ""
    if allow_offline_drop:
        drop_html = """
        <div class="pcb-drop-hint" title="支持拖入 .epcb2 / .epcb 文件离线预览">📂 拖入 .epcb2 / .epcb 离线预览</div>
        <input type="file" class="pcb-drop-input" accept=".epcb2,.epcb,.epru,.epro,.epro2,.zip" style="display:none" />"""

    legend_html = (
        '<span class="swatch" style="background:#22c55e"></span>新增 '
        '<span class="swatch" style="background:#ef4444"></span>删除 '
        '<span class="swatch" style="background:#f59e0b"></span>修改 '
        '<span class="swatch" style="background:#475569"></span>未变更'
        if default_is_overlay
        else '<span class="swatch" style="background:#ef4444"></span>顶层 '
        '<span class="swatch" style="background:#3b82f6"></span>底层 '
        '<span class="swatch" style="background:#eab308"></span>通孔焊盘 '
        '<span class="swatch" style="background:#cbd5e1"></span>过孔 '
        '<span class="swatch" style="background:#facc15"></span>板框'
    )

    return f"""
    <section class="card pcb-card" id="pcb-viewer-root">
      <div class="pcb-header">
        <h2 class="pcb-scene-title">PCB 交互审查看板</h2>
        {tab_buttons}
        {overlay_bar}
        <div class="pcb-tabs">
          <button class="pcb-btn" data-action="zoom-in">放大 +</button>
          <button class="pcb-btn" data-action="zoom-out">缩小 -</button>
          <button class="pcb-btn" data-action="reset">重置视图</button>
        </div>
      </div>
      <div class="pcb-controls">
        <div class="layer-toggles">
          <label class="layer-chip"><input type="checkbox" data-layer="top" checked /><span class="swatch" style="background:#ef4444"></span>顶层铜</label>
          <label class="layer-chip"><input type="checkbox" data-layer="bottom" checked /><span class="swatch" style="background:#3b82f6"></span>底层铜</label>
          <label class="layer-chip"><input type="checkbox" data-layer="inner" checked /><span class="swatch" style="background:#a855f7"></span>内层</label>
          <label class="layer-chip"><input type="checkbox" data-layer="multi" checked /><span class="swatch" style="background:#eab308"></span>通孔焊盘</label>
          <label class="layer-chip"><input type="checkbox" data-layer="vias" checked /><span class="swatch" style="background:#cbd5e1"></span>过孔</label>
          <label class="layer-chip"><input type="checkbox" data-layer="outline" checked /><span class="swatch" style="background:#facc15"></span>板框</label>
          <label class="layer-chip"><input type="checkbox" data-layer="silk" checked /><span class="swatch" style="background:#e2e8f0"></span>丝印</label>
          <label class="layer-chip"><input type="checkbox" data-layer="comps" checked /><span class="swatch" style="background:#38bdf8"></span>器件位号</label>
        </div>
      </div>
      <div class="pcb-stage-wrap">
        <svg class="pcb-svg" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="PCB SVG 视图"></svg>
        {drop_html}
        <div class="pcb-hud">
          <div class="pcb-inspector"><div class="ins-title">正在初始化 PCB 视图...</div><div class="ins-meta"></div></div>
          <div class="pcb-legend">{legend_html}</div>
        </div>
      </div>
      <script id="jlc-pcb-scenes" type="application/json">{safe_json_for_script(scenes_payload)}</script>
    </section>"""


def render_audit_html(
    audit: AuditResult,
    fix_plan: dict[str, Any] | None = None,
    analysis_md: str = "",
    agent_trace: list[dict[str, Any]] | None = None,
    *,
    project: ProjectData | None = None,
    baseline_project: ProjectData | None = None,
    diff: dict[str, Any] | None = None,
) -> str:
    """Render an attractive, self-contained interactive HTML audit dashboard with SVG PCB viewer."""
    status_text = "通过打样基础检查" if audit.passed else "存在阻断性问题"
    status_cls = "pass" if audit.passed else "fail"
    score_color = "#10b981" if audit.score >= 85 else ("#f59e0b" if audit.score >= 60 else "#ef4444")

    audit_scene = build_pcb_scene(project, audit) if project is not None else None
    if audit_scene is not None and not audit_scene.get("has_pcb"):
        audit_scene = None
    overlay_scene = (
        build_overlay_scene(baseline_project, project, diff=diff)
        if (project is not None and baseline_project is not None)
        else None
    )
    if overlay_scene is not None and not overlay_scene.get("has_pcb"):
        overlay_scene = None
    locators = audit_scene["locators"] if audit_scene else []

    rows_html = []
    for idx, f in enumerate(audit.findings):
        sev_label = {"critical": "严重", "warning": "警告", "info": "提示"}.get(f.severity, f.severity)
        search_blob = f"{f.rule_id} {f.category} {f.title} {f.message} {f.target} {f.suggestion}".lower()
        can_locate = bool(idx < len(locators) and locators[idx].get("locatable"))
        locate_badge = '<span class="locate-pill">🎯 定位</span>' if can_locate else ""
        click_attr = f' onclick="focusFindingRow({idx}, this)"' if audit_scene else ""
        row_cls = "finding-row" if audit_scene else ""
        rows_html.append(
            f"""
            <tr class="{row_cls}" data-finding-index="{idx}" data-severity="{html.escape(f.severity)}" data-search="{html.escape(search_blob)}"{click_attr}>
              <td><span class="badge badge-{html.escape(f.severity)}">{sev_label}</span></td>
              <td><code>{html.escape(f.rule_id)}</code></td>
              <td>{html.escape(f.category)}</td>
              <td><strong>{html.escape(f.title)}</strong>{locate_badge}<div class="sub">{html.escape(f.message)}</div></td>
              <td><code>{html.escape(f.target)}</code></td>
              <td>{html.escape(f.suggestion)}</td>
            </tr>
            """
        )

    if not rows_html:
        rows_html.append(
            '<tr><td colspan="6" class="empty">没有待处理的 ERC / DFM / BOM / SI-PI 问题。</td></tr>'
        )

    metrics = audit.metrics
    baseline_block = ""
    if metrics.get("baseline_path"):
        baseline_block = f"""
        <section class="card"><h2>Baseline 增量审查</h2>
          <p>基线：<code>{html.escape(str(metrics['baseline_path']))}</code>；
          已抑制 <strong>{metrics.get('baseline_suppressed_count', 0)}</strong> 个既有问题，
          已解决 <strong>{metrics.get('baseline_resolved_count', 0)}</strong> 个问题。</p>
        </section>"""
    waived_block = ""
    if metrics.get("waived_findings"):
        waived_rows = "".join(
            f"<tr><td><code>{html.escape(item['rule_id'])}</code></td><td>{html.escape(item['target'])}</td>"
            f"<td>{html.escape(item['title'])}</td><td>{html.escape(item['source'])}</td>"
            f"<td>{html.escape(item['reason'] or '未注明原因')}</td></tr>"
            for item in metrics["waived_findings"]
        )
        waived_block = f"""
        <section class="card"><h2>已豁免问题（不计分）</h2>
          <table><thead><tr><th>规则</th><th>目标</th><th>问题</th><th>来源</th><th>原因</th></tr></thead>
          <tbody>{waived_rows}</tbody></table>
        </section>"""

    cat_counts: dict[str, int] = {}
    for f in audit.findings:
        cat_counts[f.category] = cat_counts.get(f.category, 0) + 1

    action_count = len(fix_plan["actions"]) if fix_plan else 0
    auto_count = fix_plan.get("automatable_actions", 0) if fix_plan else 0

    pcb_viewer_block = _render_pcb_viewer_card(audit_scene=audit_scene, overlay_scene=overlay_scene)

    analysis_block = ""
    if analysis_md:
        analysis_block = f"""
        <section class="card">
          <h2>AI Agent 审查总结</h2>
          <pre class="analysis">{html.escape(analysis_md)}</pre>
        </section>
        """

    trace_block = ""
    if agent_trace:
        trace_rows = []
        for t in agent_trace:
            trace_rows.append(
                f"""
                <tr>
                  <td>{html.escape(str(t.get('step', '')))}</td>
                  <td><code>{html.escape(str(t.get('tool', '')))}</code></td>
                  <td>{html.escape(str(t.get('thought', '')))}</td>
                  <td><code>{html.escape(str(t.get('observation_summary', '')))}</code></td>
                </tr>
                """
            )
        trace_block = f"""
        <section class="card">
          <h2>Agent 多步推理轨迹（Tool-Calling Trace）</h2>
          <table>
            <thead>
              <tr><th>步骤</th><th>调用工具</th><th>思考依据</th><th>观察摘要</th></tr>
            </thead>
            <tbody>{''.join(trace_rows)}</tbody>
          </table>
        </section>
        """

    acceptance_block = ""
    if fix_plan and fix_plan.get("acceptance_table"):
        acc_rows = []
        for row in fix_plan["acceptance_table"]:
            auto_badge = '<span class="badge badge-info">可自动</span>' if row.get("automatable") else '<span class="badge badge-warning">人工</span>'
            acc_rows.append(
                f"""
                <tr>
                  <td><code>{html.escape(row['action_id'])}</code></td>
                  <td><code>{html.escape(row['rule_id'])}</code></td>
                  <td><code>{html.escape(row['target'])}</code></td>
                  <td>{html.escape(row['expected_goal'])}</td>
                  <td>{html.escape(row['impact_scope'])}</td>
                  <td>{html.escape(row['verification_basis'])}</td>
                  <td>{auto_badge}</td>
                </tr>
                """
            )
        acceptance_block = f"""
        <section class="card">
          <h2>目标验收表（默认 Dry-Run · 可自动补丁 {auto_count} / {action_count}）</h2>
          <table>
            <thead>
              <tr><th>编号</th><th>规则</th><th>目标</th><th>预期目标</th><th>操作影响范围</th><th>检验依据</th><th>执行方式</th></tr>
            </thead>
            <tbody>{''.join(acc_rows)}</tbody>
          </table>
        </section>
        """

    patches_block = ""
    if fix_plan and fix_plan.get("actions"):
        details_list = []
        for action in fix_plan["actions"][:12]:
            details_list.append(
                f"""
                <details class="patch-item">
                  <summary><code>{html.escape(action['action_id'])}</code> · <code>{html.escape(action['rule_id'])}</code> → <code>{html.escape(action['target'])}</code>（风险：{html.escape(action['risk'])}）</summary>
                  <div class="sub">回滚方式：{html.escape(action['rollback_note'])}</div>
                  <pre class="code">{html.escape(action['easyeda_js'])}</pre>
                </details>
                """
            )
        patches_block = f"""
        <section class="card">
          <h2>可审阅 JS 补丁预览（供 <code>easyeda-pro invoke</code> 执行）</h2>
          {''.join(details_list)}
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>jlc-guard 审查报告 · {html.escape(audit.project_name)}</title>
  <style>
    :root {{
      --bg: #0b1220;
      --panel: #121b2e;
      --panel-2: #17233b;
      --text: #e6edf7;
      --muted: #93a4bf;
      --border: #24334f;
      --critical: #ef4444;
      --warning: #f59e0b;
      --info: #38bdf8;
      --pass: #10b981;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #1a2947, var(--bg) 55%);
      color: var(--text); padding: 28px; line-height: 1.55;
    }}
    .container {{ max-width: 1260px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; margin-bottom: 24px; }}
    h1 {{ margin: 0; font-size: 24px; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 6px; }}
    .status {{ padding: 8px 16px; border-radius: 999px; font-weight: 600; font-size: 14px; }}
    .status.pass {{ background: rgba(16,185,129,.18); color: #34d399; border: 1px solid rgba(16,185,129,.4); }}
    .status.fail {{ background: rgba(239,68,68,.18); color: #f87171; border: 1px solid rgba(239,68,68,.4); }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
    .kpi .label {{ color: var(--muted); font-size: 12px; }}
    .kpi .value {{ font-size: 28px; font-weight: 700; margin-top: 4px; }}
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 20px; margin-bottom: 20px; overflow-x: auto; }}
    .card h2 {{ margin: 0 0 14px 0; font-size: 17px; }}
    .toolbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }}
    .filters {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .filters button {{
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      padding: 6px 14px; border-radius: 8px; cursor: pointer; font-size: 13px;
    }}
    .filters button.active {{ background: #2563eb; border-color: #3b82f6; }}
    .search-input {{
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      padding: 7px 12px; border-radius: 8px; font-size: 13px; min-width: 240px;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; font-size: 12px; white-space: nowrap; }}
    .sub {{ color: var(--muted); margin-top: 4px; font-size: 12px; }}
    code {{ background: rgba(255,255,255,.06); padding: 2px 6px; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
    .badge-critical {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .badge-warning {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .badge-info {{ background: rgba(56,189,248,.2); color: #7dd3fc; }}
    .empty {{ text-align: center; color: #34d399; padding: 28px; }}
    .analysis {{ white-space: pre-wrap; margin: 0; font-family: inherit; color: var(--text); background: var(--panel-2); padding: 14px; border-radius: 10px; }}
    .patch-item {{ border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; margin-bottom: 10px; background: var(--panel-2); }}
    .patch-item summary {{ cursor: pointer; font-size: 13px; font-weight: 600; }}
    .code {{ white-space: pre-wrap; background: #0a101d; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-family: Consolas, monospace; font-size: 12px; margin: 8px 0 0 0; overflow-x: auto; }}
    footer {{ color: var(--muted); font-size: 12px; text-align: center; margin-top: 24px; }}
    {PCB_VIEWER_CSS}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>jlc-guard 工程审查报告 · {html.escape(audit.project_name)}</h1>
        <div class="meta">工艺档位：<code>{html.escape(metrics.get('profile', 'standard'))}</code> ｜ 配置文件：{html.escape(metrics.get('config_path') or '内置默认')} ｜ 规则数：{metrics.get('rule_count', 0)} ｜ 已豁免：{metrics.get('waived_count', 0)}</div>
        <div class="meta">路径：{html.escape(audit.source_path)} ｜ 格式：<code>.{html.escape(audit.source_format)}</code> / <code>{html.escape(str(audit.metrics.get('format_dialect', 'v3_log')))}</code> ｜ 解析文件：{audit.metrics.get('files_parsed', 0)} 个</div>
      </div>
      <div class="status {status_cls}">{status_text}</div>
    </header>

    <div class="grid">
      <div class="kpi"><div class="label">工程健康分</div><div class="value" style="color:{score_color}">{audit.score}</div></div>
      <div class="kpi"><div class="label">严重 (Critical)</div><div class="value" style="color:var(--critical)">{audit.summary['critical']}</div></div>
      <div class="kpi"><div class="label">警告 (Warning)</div><div class="value" style="color:var(--warning)">{audit.summary['warning']}</div></div>
      <div class="kpi"><div class="label">提示 (Info)</div><div class="value" style="color:var(--info)">{audit.summary['info']}</div></div>
      <div class="kpi"><div class="label">LCSC 料号覆盖率</div><div class="value">{audit.metrics.get('lcsc_coverage_pct', 0)}%</div></div>
      <div class="kpi"><div class="label">器件 / 网络 / 焊盘</div><div class="value" style="font-size:20px;padding-top:8px">{audit.metrics.get('active_component_count', 0)} / {audit.metrics.get('net_count', 0)} / {audit.metrics.get('pad_count', 0)}</div></div>
    </div>

    {pcb_viewer_block}
    {analysis_block}
    {trace_block}

    <section class="card">
      <h2>问题清单与修复建议{'（点击任意问题行自动定位高亮 PCB 图元）' if audit_scene else ''}</h2>
      <div class="toolbar">
        <div class="filters">
          <button class="active" onclick="setSeverity('all', this)">全部 ({len(audit.findings)})</button>
          <button onclick="setSeverity('critical', this)">严重 ({audit.summary['critical']})</button>
          <button onclick="setSeverity('warning', this)">警告 ({audit.summary['warning']})</button>
          <button onclick="setSeverity('info', this)">提示 ({audit.summary['info']})</button>
        </div>
        <input type="text" class="search-input" id="search-box" placeholder="搜索规则、位号、网络或关键词..." oninput="applyFilters()" />
      </div>
      <table>
        <thead>
          <tr><th>级别</th><th>规则</th><th>类别</th><th>问题描述</th><th>目标对象</th><th>建议动作</th></tr>
        </thead>
        <tbody id="findings-body">
          {''.join(rows_html)}
        </tbody>
      </table>
    </section>

    {waived_block}
    {baseline_block}
    {acceptance_block}
    {patches_block}

    <footer>
      由 <strong>jlc-guard</strong> 自动生成 · #嘉立创EDA AI生态热身赛 · 类别统计：{html.escape(json.dumps(cat_counts, ensure_ascii=False))}
    </footer>
  </div>
  <script>
    {PCB_VIEWER_JS}
    let pcbViewer = null;
    const sceneEl = document.getElementById('jlc-pcb-scenes');
    const rootEl = document.getElementById('pcb-viewer-root');
    if (sceneEl && rootEl && window.JlcPcbViewer) {{
      try {{
        pcbViewer = new window.JlcPcbViewer(rootEl, JSON.parse(sceneEl.textContent));
      }} catch (err) {{
        console.error('PCB viewer init failed:', err);
      }}
    }}
    function focusFindingRow(idx, tr) {{
      if (pcbViewer) pcbViewer.focusFinding(idx, tr);
    }}
    let currentSev = 'all';
    function setSeverity(sev, btn) {{
      currentSev = sev;
      document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      applyFilters();
    }}
    function applyFilters() {{
      const q = (document.getElementById('search-box').value || '').trim().toLowerCase();
      document.querySelectorAll('#findings-body tr[data-severity]').forEach(tr => {{
        const matchSev = (currentSev === 'all' || tr.dataset.severity === currentSev);
        const matchQ = (!q || (tr.dataset.search || '').includes(q));
        tr.style.display = (matchSev && matchQ) ? '' : 'none';
      }});
    }}
  </script>
</body>
</html>
"""


def render_diff_html(
    old_project: ProjectData,
    new_project: ProjectData,
    diff: dict[str, Any],
) -> str:
    """Render a standalone interactive V1 -> V2 Overlay PCB Diff HTML dashboard."""
    overlay_scene = build_overlay_scene(old_project, new_project, diff=diff)
    s = diff["summary"]
    ov_stats = overlay_scene["diff_stats"]
    viewer_block = _render_pcb_viewer_card(overlay_scene=overlay_scene, allow_offline_drop=False)

    comp_rows: list[str] = []
    for c in diff["components"]["added"]:
        comp_rows.append(
            f'<tr><td><span class="badge diff-badge-add">新增</span></td><td><code>{html.escape(c["designator"])}</code></td>'
            f'<td>{html.escape(c.get("value") or "-")} | {html.escape(c.get("footprint") or "-")} | LCSC: <code>{html.escape(c.get("lcsc_part") or "未填")}</code></td></tr>'
        )
    for c in diff["components"]["removed"]:
        comp_rows.append(
            f'<tr><td><span class="badge diff-badge-rem">删除</span></td><td><code>{html.escape(c["designator"])}</code></td>'
            f'<td>{html.escape(c.get("value") or "-")} | {html.escape(c.get("footprint") or "-")}</td></tr>'
        )
    for item in diff["components"]["modified"]:
        changes = "，".join(f"{k}: {v['before']} → {v['after']}" for k, v in item["changes"].items())
        comp_rows.append(
            f'<tr><td><span class="badge diff-badge-mod">修改</span></td><td><code>{html.escape(item["designator"])}</code></td>'
            f'<td>{html.escape(changes)}</td></tr>'
        )
    if not comp_rows:
        comp_rows.append('<tr><td colspan="3" class="empty">无器件增删改变更。</td></tr>')

    prim_rows: list[str] = []
    for item in diff["tracks"]["modified"]:
        changes = "，".join(f"{k}: {v['before']} → {v['after']}" for k, v in item["changes"].items())
        prim_rows.append(f'<tr><td><span class="badge diff-badge-mod">走线修改</span></td><td><code>{html.escape(item["primitive_id"])}</code></td><td>{html.escape(changes)}</td></tr>')
    for item in diff["vias"]["modified"]:
        changes = "，".join(f"{k}: {v['before']} → {v['after']}" for k, v in item["changes"].items())
        prim_rows.append(f'<tr><td><span class="badge diff-badge-mod">过孔修改</span></td><td><code>{html.escape(item["primitive_id"])}</code></td><td>{html.escape(changes)}</td></tr>')
    for tid in diff["tracks"]["added"]:
        prim_rows.append(f'<tr><td><span class="badge diff-badge-add">新增走线</span></td><td><code>{html.escape(tid)}</code></td><td>V2 新增铜箔走线</td></tr>')
    for tid in diff["tracks"]["removed"]:
        prim_rows.append(f'<tr><td><span class="badge diff-badge-rem">删除走线</span></td><td><code>{html.escape(tid)}</code></td><td>V1 走线已移除</td></tr>')
    for vid in diff["vias"]["added"]:
        prim_rows.append(f'<tr><td><span class="badge diff-badge-add">新增过孔</span></td><td><code>{html.escape(vid)}</code></td><td>V2 新增过孔</td></tr>')
    for vid in diff["vias"]["removed"]:
        prim_rows.append(f'<tr><td><span class="badge diff-badge-rem">删除过孔</span></td><td><code>{html.escape(vid)}</code></td><td>V1 过孔已移除</td></tr>')
    if not prim_rows:
        prim_rows.append('<tr><td colspan="3" class="empty">无走线或过孔几何变更。</td></tr>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>jlc-guard V1 → V2 叠加对比 · {html.escape(old_project.name)} → {html.escape(new_project.name)}</title>
  <style>
    :root {{
      --bg: #0b1220; --panel: #121b2e; --panel-2: #17233b; --text: #e6edf7; --muted: #93a4bf; --border: #24334f;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #1a2947, var(--bg) 55%);
      color: var(--text); padding: 28px; line-height: 1.55;
    }}
    .container {{ max-width: 1260px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; margin-bottom: 22px; }}
    h1 {{ margin: 0; font-size: 23px; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 6px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; margin-bottom: 20px; }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 15px 18px; }}
    .kpi .label {{ color: var(--muted); font-size: 12px; }}
    .kpi .value {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 20px; margin-bottom: 20px; overflow-x: auto; }}
    .card h2 {{ margin: 0 0 14px 0; font-size: 17px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-size: 12px; }}
    code {{ background: rgba(255,255,255,.06); padding: 2px 6px; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
    .empty {{ text-align: center; color: #34d399; padding: 24px; }}
    footer {{ color: var(--muted); font-size: 12px; text-align: center; margin-top: 24px; }}
    {PCB_VIEWER_CSS}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>jlc-guard V1 → V2 叠加对比看板 · {html.escape(old_project.name)} → {html.escape(new_project.name)}</h1>
        <div class="meta">基线：{html.escape(old_project.source_path)} ｜ 目标：{html.escape(new_project.source_path)}</div>
      </div>
    </header>
    <div class="grid">
      <div class="kpi"><div class="label">新增图元（绿）</div><div class="value" style="color:#4ade80">+{ov_stats['added']}</div></div>
      <div class="kpi"><div class="label">删除图元（红）</div><div class="value" style="color:#f87171">-{ov_stats['removed']}</div></div>
      <div class="kpi"><div class="label">修改图元（橙）</div><div class="value" style="color:#fbbf24">~{ov_stats['modified']}</div></div>
      <div class="kpi"><div class="label">器件增/删/改</div><div class="value" style="font-size:20px;padding-top:6px">+{s['components_added']} / -{s['components_removed']} / ~{s['components_modified']}</div></div>
      <div class="kpi"><div class="label">网络增/删/改</div><div class="value" style="font-size:20px;padding-top:6px">+{s['nets_added']} / -{s['nets_removed']} / ~{s['nets_modified']}</div></div>
    </div>
    {viewer_block}
    <section class="card">
      <h2>器件变更清单</h2>
      <table><thead><tr><th>类型</th><th>位号</th><th>变更详情</th></tr></thead><tbody>{''.join(comp_rows)}</tbody></table>
    </section>
    <section class="card">
      <h2>走线与过孔变更清单</h2>
      <table><thead><tr><th>类型</th><th>图元 ID</th><th>变更详情</th></tr></thead><tbody>{''.join(prim_rows)}</tbody></table>
    </section>
    <footer>由 <strong>jlc-guard</strong> V1 → V2 可视化叠加对比引擎自动生成 · #嘉立创EDA AI生态热身赛</footer>
  </div>
  <script>
    {PCB_VIEWER_JS}
    const sceneEl = document.getElementById('jlc-pcb-scenes');
    const rootEl = document.getElementById('pcb-viewer-root');
    if (sceneEl && rootEl && window.JlcPcbViewer) {{
      new window.JlcPcbViewer(rootEl, JSON.parse(sceneEl.textContent));
    }}
  </script>
</body>
</html>
"""
