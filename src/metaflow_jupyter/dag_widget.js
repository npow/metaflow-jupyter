const NS = "http://www.w3.org/2000/svg";

const COLORS = {
  pending:   { fill: "#f8fafc", stroke: "#94a3b8", text: "#64748b" },
  running:   { fill: "#dbeafe", stroke: "#3b82f6", text: "#1d4ed8" },
  completed: { fill: "#dcfce7", stroke: "#22c55e", text: "#15803d" },
  failed:    { fill: "#fee2e2", stroke: "#ef4444", text: "#b91c1c" },
};

const TYPE_LABEL = { foreach: "fan-out", split: "branch", join: "merge" };

function svgEl(tag, attrs) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, String(v));
  return el;
}

function buildDefs(svg) {
  const defs = svgEl("defs");
  const marker = svgEl("marker", {
    id: "mf-arrow", viewBox: "0 0 10 10",
    refX: "8", refY: "5", markerWidth: "6", markerHeight: "6",
    orient: "auto-start-reverse",
  });
  marker.appendChild(svgEl("path", {
    d: "M2 1L8 5L2 9", fill: "none", stroke: "#94a3b8",
    "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round",
  }));
  defs.appendChild(marker);
  svg.appendChild(defs);
}

function drawEdge(svg, src, tgt) {
  const x1 = src.x + src.width / 2,  y1 = src.y + src.height;
  const x2 = tgt.x + tgt.width / 2,  y2 = tgt.y;
  const cy = (y1 + y2) / 2;
  svg.appendChild(svgEl("path", {
    d: `M${x1},${y1} C${x1},${cy} ${x2},${cy} ${x2},${y2}`,
    fill: "none", stroke: "#94a3b8", "stroke-width": "1.5",
    "marker-end": "url(#mf-arrow)",
  }));
}

function drawNode(svg, node, nodeStatus, selectedId, onSelect) {
  const c = COLORS[nodeStatus] || COLORS.pending;
  const { x, y, width: w, height: h, id, label, type } = node;
  const isSelected = id === selectedId;

  const g = svgEl("g", { style: "cursor:pointer" });
  g.setAttribute("transform", `translate(${x},${y})`);

  if (type === "foreach") {
    g.appendChild(svgEl("rect", {
      x: 4, y: 4, width: w, height: h, rx: 8,
      fill: c.fill, stroke: c.stroke, "stroke-width": "1", opacity: "0.45",
    }));
    g.appendChild(svgEl("rect", {
      x: 2, y: 2, width: w, height: h, rx: 8,
      fill: c.fill, stroke: c.stroke, "stroke-width": "1", opacity: "0.70",
    }));
  }

  const rect = svgEl("rect", {
    x: 0, y: 0, width: w, height: h, rx: 8,
    fill: c.fill,
    stroke: isSelected ? "#6366f1" : c.stroke,
    "stroke-width": isSelected ? "2.5" : (type === "foreach" ? "2" : "1.5"),
  });
  g.appendChild(rect);

  const txt = svgEl("text", {
    x: w / 2, y: h / 2,
    "text-anchor": "middle", "dominant-baseline": "central",
    fill: c.text, "font-size": "12",
    "font-family": "ui-monospace, SFMono-Regular, monospace", "font-weight": "500",
  });
  txt.textContent = label;
  g.appendChild(txt);

  if (TYPE_LABEL[type]) {
    const bt = svgEl("text", {
      x: w / 2, y: h + 13,
      "text-anchor": "middle", "dominant-baseline": "hanging",
      fill: "#94a3b8", "font-size": "9",
      "font-family": "ui-sans-serif, system-ui, sans-serif",
    });
    bt.textContent = TYPE_LABEL[type];
    g.appendChild(bt);
  }

  g.addEventListener("mouseenter", () => {
    if (id !== selectedId) rect.setAttribute("stroke-width", "2.5");
  });
  g.addEventListener("mouseleave", () => {
    if (id !== selectedId) {
      rect.setAttribute("stroke-width", type === "foreach" ? "2" : "1.5");
    }
  });
  g.addEventListener("click", () => onSelect(id));
  svg.appendChild(g);
}

function computeViewBox(nodes) {
  if (!nodes.length) return { w: 400, h: 200 };
  let maxX = 0, maxY = 0;
  for (const n of nodes) {
    maxX = Math.max(maxX, n.x + n.width);
    maxY = Math.max(maxY, n.y + n.height + 24);
  }
  return { w: maxX + 60, h: maxY + 40 };
}

function renderLegend(el) {
  const div = document.createElement("div");
  div.style.cssText = "display:flex;flex-wrap:wrap;gap:10px;margin-top:8px;padding:0 4px;";
  for (const [s, c] of Object.entries(COLORS)) {
    const item = document.createElement("span");
    item.style.cssText = "display:inline-flex;align-items:center;gap:4px;font-size:11px;color:#64748b;font-family:ui-sans-serif,system-ui,sans-serif;";
    const dot = document.createElement("span");
    dot.style.cssText = `display:inline-block;width:10px;height:10px;border-radius:3px;background:${c.fill};border:1.5px solid ${c.stroke};flex-shrink:0;`;
    item.appendChild(dot);
    item.appendChild(document.createTextNode(s));
    div.appendChild(item);
  }
  el.appendChild(div);
}

function renderDetail(el, nodeId, nodes) {
  const old = el.querySelector(".mf-dag-detail");
  if (old) old.remove();
  if (!nodeId) return;
  const node = nodes.find(n => n.id === nodeId);
  if (!node) return;

  const panel = document.createElement("div");
  panel.className = "mf-dag-detail";
  panel.style.cssText = [
    "margin-top:10px", "padding:10px 14px", "border-radius:8px",
    "border:1px solid #e2e8f0", "background:#f8fafc",
    "font-size:12px", "font-family:ui-monospace,SFMono-Regular,monospace",
    "color:#475569",
  ].join(";");

  const rows = [["step", node.id], ["type", node.type]];
  if (node.foreach_param) rows.push(["foreach param", node.foreach_param]);

  panel.innerHTML = rows
    .map(([k, v]) =>
      `<div><span style="color:#94a3b8">${k}:&nbsp;</span>` +
      `<span style="color:#1e293b;font-weight:500">${v}</span></div>`
    )
    .join("");
  el.appendChild(panel);
}

export function render({ model, el }) {
  el.style.fontFamily = "ui-sans-serif, system-ui, sans-serif";

  function draw() {
    const nodes    = model.get("nodes")         || [];
    const edges    = model.get("edges")         || [];
    const status   = model.get("status")        || {};
    const selected = model.get("selected_node") || "";

    el.innerHTML = "";

    if (!nodes.length) {
      const msg = document.createElement("div");
      msg.style.cssText = "padding:20px;color:#94a3b8;font-size:13px;";
      msg.textContent = "No flow graph to display.";
      el.appendChild(msg);
      return;
    }

    const nodeMap = Object.fromEntries(nodes.map(n => [n.id, n]));
    const { w, h } = computeViewBox(nodes);

    const svg = svgEl("svg", {
      width: "100%",
      viewBox: `0 0 ${w} ${h}`,
      style: "display:block;max-width:100%;overflow:visible;",
    });

    buildDefs(svg);

    for (const edge of edges) {
      const src = nodeMap[edge.source], tgt = nodeMap[edge.target];
      if (src && tgt) drawEdge(svg, src, tgt);
    }

    for (const node of nodes) {
      drawNode(svg, node, status[node.id] || "pending", selected, (id) => {
        const curr = model.get("selected_node");
        model.set("selected_node", curr === id ? "" : id);
        model.save_changes();
      });
    }

    el.appendChild(svg);
    renderLegend(el);
    renderDetail(el, selected, nodes);
  }

  model.on("change:nodes",         draw);
  model.on("change:edges",         draw);
  model.on("change:status",        draw);
  model.on("change:selected_node", draw);

  draw();

  return () => {
    model.off("change:nodes",         draw);
    model.off("change:edges",         draw);
    model.off("change:status",        draw);
    model.off("change:selected_node", draw);
  };
}
