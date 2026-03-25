/**
 * dag_widget.js — anywidget frontend for DagWidget
 *
 * Uses dagre (loaded from CDN) for automatic DAG layout so nodes
 * never overlap regardless of flow complexity. Falls back to a simple
 * vertical stack if dagre fails to load.
 *
 * Renders:
 *   - Rounded rectangle per step node, coloured by status
 *   - Arrows between nodes following self.next() edges
 *   - "foreach" badge on foreach nodes
 *   - Live colour updates when model.status changes
 *   - Click a node → fires selected_step → Python populates step_tasks
 *   - Task detail panel renders below the graph on click
 */

const STATUS_COLORS = {
  pending:   "#f3f4f6",   // grey
  running:   "#fef3c7",   // amber
  completed: "#d1fae5",   // green
  failed:    "#fee2e2",   // red
};

const STATUS_STROKE = {
  pending:   "#d1d5db",
  running:   "#f59e0b",
  completed: "#34d399",
  failed:    "#f87171",
};

const STATUS_TEXT = {
  pending:   "⬜ pending",
  running:   "🔄 running",
  completed: "✅ done",
  failed:    "❌ failed",
};

// ── Layout ────────────────────────────────────────────────────────────────

function loadDagre() {
  return new Promise((resolve, reject) => {
    if (window.dagre) { resolve(window.dagre); return; }
    const s = document.createElement("script");
    s.src = "https://cdnjs.cloudflare.com/ajax/libs/dagre/0.8.5/dagre.min.js";
    s.onload  = () => resolve(window.dagre);
    s.onerror = () => reject(new Error("dagre failed to load"));
    document.head.appendChild(s);
  });
}

const NODE_W = 140;
const NODE_H = 44;
const RANK_SEP = 60;
const NODE_SEP = 40;

async function computeLayout(nodes, edges) {
  try {
    const dagre = await loadDagre();
    const g = new dagre.graphlib.Graph();
    g.setGraph({ rankdir: "TB", ranksep: RANK_SEP, nodesep: NODE_SEP, marginx: 20, marginy: 20 });
    g.setDefaultEdgeLabel(() => ({}));
    nodes.forEach(n => g.setNode(n.id, { width: NODE_W, height: NODE_H, ...n }));
    edges.forEach(e => g.setEdge(e.from, e.to));
    dagre.layout(g);
    return {
      nodes: g.nodes().map(id => ({ ...g.node(id), id })),
      edges: g.edges().map(e => ({ ...g.edge(e), from: e.v, to: e.w })),
      width:  g.graph().width  + 40,
      height: g.graph().height + 40,
    };
  } catch {
    // Fallback: vertical stack, no dagre
    const spaced = nodes.map((n, i) => ({
      ...n, x: NODE_W / 2 + 20, y: NODE_H / 2 + 20 + i * (NODE_H + RANK_SEP)
    }));
    return {
      nodes: spaced,
      edges: edges.map(e => ({
        from: e.from, to: e.to,
        points: []
      })),
      width:  NODE_W + 40,
      height: nodes.length * (NODE_H + RANK_SEP) + 40,
    };
  }
}

// ── SVG helpers ───────────────────────────────────────────────────────────

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
  return el;
}

function arrowhead(svg) {
  const defs  = svgEl("defs");
  const marker = svgEl("marker", {
    id: "arrowhead", markerWidth: "10", markerHeight: "7",
    refX: "9", refY: "3.5", orient: "auto",
  });
  const poly = svgEl("polygon", {
    points: "0 0, 10 3.5, 0 7",
    fill: "#9ca3af",
  });
  marker.appendChild(poly);
  defs.appendChild(marker);
  svg.appendChild(defs);
}

function drawEdge(svg, edge, nodeMap) {
  // dagre gives us points[] for the edge path; use them if available,
  // otherwise draw a straight line between node centres.
  const src = nodeMap[edge.from];
  const dst = nodeMap[edge.to];
  if (!src || !dst) return;

  let d;
  if (edge.points && edge.points.length >= 2) {
    const pts = edge.points;
    d = `M ${pts[0].x} ${pts[0].y} ` +
        pts.slice(1).map(p => `L ${p.x} ${p.y}`).join(" ");
  } else {
    // straight line from bottom of src to top of dst
    const x1 = src.x, y1 = src.y + NODE_H / 2;
    const x2 = dst.x, y2 = dst.y - NODE_H / 2;
    d = `M ${x1} ${y1} L ${x2} ${y2}`;
  }

  const path = svgEl("path", {
    d, fill: "none", stroke: "#9ca3af",
    "stroke-width": "1.5",
    "marker-end": "url(#arrowhead)",
  });
  svg.appendChild(path);
}

function drawNode(svg, node, status, onClick) {
  const g = svgEl("g", {
    class: "dag-node",
    style: "cursor:pointer",
    transform: `translate(${node.x - NODE_W / 2}, ${node.y - NODE_H / 2})`,
  });

  const fill   = STATUS_COLORS[status]  || STATUS_COLORS.pending;
  const stroke = STATUS_STROKE[status]  || STATUS_STROKE.pending;

  // shadow rect (gives slight depth)
  const shadow = svgEl("rect", {
    x: "3", y: "3", width: NODE_W, height: NODE_H,
    rx: "8", ry: "8",
    fill: "rgba(0,0,0,0.06)",
  });

  // main rect
  const rect = svgEl("rect", {
    x: "0", y: "0", width: NODE_W, height: NODE_H,
    rx: "8", ry: "8",
    fill, stroke, "stroke-width": "1.5",
  });

  // step name
  const label = svgEl("text", {
    x: NODE_W / 2, y: NODE_H / 2 - 4,
    "text-anchor": "middle",
    "dominant-baseline": "middle",
    "font-family": "monospace",
    "font-size": "13",
    "font-weight": "600",
    fill: "#1f2937",
  });
  label.textContent = node.id;

  // foreach badge
  if (node.type === "foreach") {
    const badge = svgEl("text", {
      x: NODE_W / 2, y: NODE_H - 9,
      "text-anchor": "middle",
      "font-family": "monospace",
      "font-size": "9",
      fill: "#6b7280",
    });
    badge.textContent = "foreach";
    g.appendChild(badge);
  }

  g.appendChild(shadow);
  g.appendChild(rect);
  g.appendChild(label);
  g.addEventListener("click", () => onClick(node.id));
  svg.appendChild(g);
}

// ── Task detail panel ─────────────────────────────────────────────────────

function renderTaskPanel(container, stepTasks) {
  let panel = container.querySelector(".dag-task-panel");
  if (!panel) {
    panel = document.createElement("div");
    panel.className = "dag-task-panel";
    container.appendChild(panel);
  }

  if (!stepTasks || !stepTasks.step) {
    panel.innerHTML = "";
    return;
  }

  const tasks = stepTasks.tasks || [];
  const rows = tasks.map(t => `
    <tr>
      <td>${t.task_id}</td>
      <td>${t.index ?? "—"}</td>
      <td><span class="dag-dot" style="background:${STATUS_STROKE[t.status] || "#9ca3af"}"></span>${t.status}</td>
      <td>${t.finished_at || "—"}</td>
    </tr>
  `).join("");

  panel.innerHTML = `
    <div class="dag-panel-title">
      <strong>${stepTasks.step}</strong> — ${tasks.length} task${tasks.length !== 1 ? "s" : ""}
    </div>
    ${tasks.length === 0
      ? '<div class="dag-panel-empty">No tasks yet.</div>'
      : `<table class="dag-task-table">
           <thead><tr><th>Task ID</th><th>Index</th><th>Status</th><th>Finished</th></tr></thead>
           <tbody>${rows}</tbody>
         </table>`
    }
  `;
}

// ── Error state ───────────────────────────────────────────────────────────

function renderError(container, message) {
  container.innerHTML = `
    <div style="padding:16px;color:#b91c1c;font-family:monospace;font-size:12px;">
      ⚠ DAG unavailable: ${message}
    </div>`;
}

// ── Main render ───────────────────────────────────────────────────────────

async function render(container, graph, status) {
  // Clear previous SVG but keep task panel if it exists
  const existing = container.querySelector("svg");
  if (existing) existing.remove();

  if (!graph || !graph.nodes || graph.nodes.length === 0) {
    const msg = graph?.error === "end_step_pending"
      ? "flow is still running — graph will appear when the end step completes"
      : (graph?.error || "no graph data");
    renderError(container, msg);
    return;
  }

  const layout = await computeLayout(graph.nodes, graph.edges);
  const nodeMap = Object.fromEntries(layout.nodes.map(n => [n.id, n]));

  const svg = svgEl("svg", {
    class: "dag-svg",
    width:  layout.width,
    height: layout.height,
    viewBox: `0 0 ${layout.width} ${layout.height}`,
  });

  arrowhead(svg);
  layout.edges.forEach(e  => drawEdge(svg, e, nodeMap));
  layout.nodes.forEach(n  => {
    const s = status[n.id] || "pending";
    drawNode(svg, n, s, (stepId) => {
      // fires the traitlets observer on the Python side
      model.set("selected_step", stepId);
      model.save_changes();
    });
  });

  container.insertBefore(svg, container.querySelector(".dag-task-panel"));
}

// ── anywidget lifecycle ───────────────────────────────────────────────────

export function initialize({ model }) {
  // nothing to initialise at the module level
}

export async function render({ model, el }) {
  el.className = "dag-widget-root";

  await render(el, model.get("graph"), model.get("status"));
  renderTaskPanel(el, model.get("step_tasks"));

  // re-render SVG when graph structure changes
  model.on("change:graph", async () => {
    await render(el, model.get("graph"), model.get("status"));
  });

  // update node colours when status changes (don't rebuild entire SVG)
  model.on("change:status", () => {
    const status = model.get("status");
    el.querySelectorAll(".dag-node").forEach(g => {
      // node id is stored as the label text content
      const label = g.querySelector("text");
      if (!label) return;
      const stepId = label.textContent;
      const s = status[stepId] || "pending";
      const rect = g.querySelectorAll("rect")[1]; // second rect = main rect
      if (rect) {
        rect.setAttribute("fill",   STATUS_COLORS[s] || STATUS_COLORS.pending);
        rect.setAttribute("stroke", STATUS_STROKE[s] || STATUS_STROKE.pending);
      }
    });
  });

  // update task panel when Python sends task details
  model.on("change:step_tasks", () => {
    renderTaskPanel(el, model.get("step_tasks"));
  });
}
