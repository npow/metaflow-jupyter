const NODE_W = 140;
const NODE_H = 44;
const H_GAP = 80;
const V_GAP = 24;

function computeLayout(nodes, edges) {
  if (!nodes.length) return {};

  const out = {};
  const inDegree = {};
  for (const n of nodes) {
    out[n.id] = [];
    inDegree[n.id] = 0;
  }
  for (const e of edges) {
    out[e.from].push(e.to);
    inDegree[e.to] = (inDegree[e.to] ?? 0) + 1;
  }

  const layer = {};
  const roots = nodes.filter(n => inDegree[n.id] === 0).map(n => n.id);
  if (!roots.length) roots.push(nodes[0].id);

  const queue = roots.map(id => ({ id, l: 0 }));
  while (queue.length) {
    const { id, l } = queue.shift();
    if (layer[id] === undefined || layer[id] < l) {
      layer[id] = l;
      for (const nxt of (out[id] ?? [])) {
        queue.push({ id: nxt, l: l + 1 });
      }
    }
  }

  const byLayer = {};
  for (const [id, l] of Object.entries(layer)) {
    (byLayer[l] = byLayer[l] ?? []).push(id);
  }

  const pos = {};
  for (const [l, ids] of Object.entries(byLayer)) {
    const col = Number(l);
    const count = ids.length;
    ids.forEach((id, i) => {
      pos[id] = {
        x: col * (NODE_W + H_GAP),
        y: i * (NODE_H + V_GAP) - ((count - 1) * (NODE_H + V_GAP)) / 2,
      };
    });
  }

  return pos;
}

const STATUS_COLOR = {
  pending:   "#9ca3af",
  running:   "#3b82f6",
  completed: "#22c55e",
  failed:    "#ef4444",
};

const TYPE_BADGE = {
  "split-foreach":  "⟳",
  "split-static":   "⑂",
  "join":           "⊕",
  "start":          "▶",
  "end":            "⏹",
};

function svgNS(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function arrowMarker() {
  const defs = svgNS("defs");
  const marker = svgNS("marker", {
    id: "arrow", markerWidth: "8", markerHeight: "8",
    refX: "6", refY: "3", orient: "auto",
  });
  const path = svgNS("path", { d: "M0,0 L0,6 L8,3 z", fill: "#6b7280" });
  marker.appendChild(path);
  defs.appendChild(marker);
  return defs;
}

function renderEdge(fromPos, toPos) {
  const x1 = fromPos.x + NODE_W;
  const y1 = fromPos.y + NODE_H / 2;
  const x2 = toPos.x;
  const y2 = toPos.y + NODE_H / 2;
  const cx = (x1 + x2) / 2;

  return svgNS("path", {
    d: `M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}`,
    fill: "none",
    stroke: "#6b7280",
    "stroke-width": "1.5",
    "marker-end": "url(#arrow)",
  });
}

function renderNode(node, pos, statusMap, onClick) {
  const { id, type } = node;
  const status = statusMap[id] ?? "pending";
  const color = STATUS_COLOR[status] ?? STATUS_COLOR.pending;
  const badge = TYPE_BADGE[type] ?? "";
  const isForeach = type === "split-foreach";

  const g = svgNS("g", {
    class: "dag-node",
    transform: `translate(${pos.x},${pos.y})`,
    style: "cursor:pointer",
    "data-node": id,
  });

  if (isForeach) {
    g.appendChild(svgNS("rect", {
      x: "-4", y: "-4", rx: "10", ry: "10",
      width: NODE_W + 8, height: NODE_H + 8,
      fill: "none", stroke: color, "stroke-width": "2",
    }));
  }

  g.appendChild(svgNS("rect", {
    rx: "8", ry: "8",
    width: NODE_W, height: NODE_H,
    fill: color,
  }));

  const label = svgNS("text", {
    x: NODE_W / 2, y: NODE_H / 2 + 5,
    "text-anchor": "middle",
    fill: "white",
    "font-size": "13",
    "font-family": "monospace",
    "pointer-events": "none",
  });
  label.textContent = badge ? `${badge} ${id}` : id;
  g.appendChild(label);

  g.addEventListener("click", () => onClick(id));
  return g;
}

function renderTaskPanel(stepTasks, container) {
  let panel = container.querySelector(".dag-task-panel");
  if (!panel) {
    panel = document.createElement("div");
    panel.className = "dag-task-panel";
    container.appendChild(panel);
  }

  if (!stepTasks || !stepTasks.step) {
    panel.style.display = "none";
    return;
  }

  panel.style.display = "block";
  const { step, tasks } = stepTasks;

  let html = `<div class="dag-panel-title">Step: <strong>${step}</strong></div>`;
  if (!tasks || !tasks.length) {
    html += `<div class="dag-panel-empty">No tasks yet.</div>`;
  } else {
    html += `<table class="dag-task-table">
      <thead><tr><th>Task</th><th>Index</th><th>Status</th><th>Finished</th></tr></thead>
      <tbody>`;
    for (const t of tasks) {
      const dot = `<span class="dag-dot" style="background:${STATUS_COLOR[t.status] ?? "#9ca3af"}"></span>`;
      html += `<tr>
        <td>${t.task_id}</td>
        <td>${t.index ?? "—"}</td>
        <td>${dot}${t.status}</td>
        <td>${t.finished_at ?? "—"}</td>
      </tr>`;
    }
    html += `</tbody></table>`;
  }
  panel.innerHTML = html;
}

function _drawDag(model, container) {
  const { nodes, edges } = model.get("graph") ?? { nodes: [], edges: [] };
  const statusMap = model.get("status") ?? {};

  container.innerHTML = "";

  if (!nodes.length) {
    container.textContent = "No DAG data.";
    return;
  }

  const pos = computeLayout(nodes, edges);

  const xs = Object.values(pos).map(p => p.x);
  const ys = Object.values(pos).map(p => p.y);
  const minY = Math.min(...ys);
  const maxX = Math.max(...xs) + NODE_W;
  const maxY = Math.max(...ys) + NODE_H;
  const padX = 20, padY = 40;
  const svgW = maxX + padX * 2;
  const svgH = maxY - minY + padY * 2;

  const svg = svgNS("svg", {
    width: svgW, height: svgH,
    viewBox: `${-padX} ${minY - padY} ${svgW} ${svgH}`,
    class: "dag-svg",
  });

  svg.appendChild(arrowMarker());

  for (const e of edges) {
    if (pos[e.from] && pos[e.to]) {
      svg.appendChild(renderEdge(pos[e.from], pos[e.to]));
    }
  }

  for (const node of nodes) {
    if (!pos[node.id]) continue;
    svg.appendChild(
      renderNode(node, pos[node.id], statusMap, (id) => {
        model.set("selected_step", id);
        model.save_changes();
      })
    );
  }

  container.appendChild(svg);
  renderTaskPanel(model.get("step_tasks"), container);
}

export function render({ model, el }) {
  el.classList.add("dag-widget-root");

  const redraw = () => _drawDag(model, el);

  model.on("change:graph", redraw);
  model.on("change:status", () => {
    const svg = el.querySelector(".dag-svg");
    if (!svg) { redraw(); return; }
    const statusMap = model.get("status") ?? {};
    svg.querySelectorAll(".dag-node").forEach(g => {
      const id = g.getAttribute("data-node");
      const status = statusMap[id] ?? "pending";
      const color = STATUS_COLOR[status] ?? STATUS_COLOR.pending;
      const rects = g.querySelectorAll("rect");
      if (rects.length > 1) {
        rects[0].setAttribute("stroke", color);
        rects[rects.length - 1].setAttribute("fill", color);
      } else if (rects.length === 1) {
        rects[0].setAttribute("fill", color);
      }
    });
  });
  model.on("change:step_tasks", () => renderTaskPanel(model.get("step_tasks"), el));

  redraw();
}
