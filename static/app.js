/* TaskPulse Frontend — interacts with zero-dependency Python REST API */

const state = {
  tasks: [],
  allTasks: [],
  stats: null,
  plan: null,
  ds: null,
  activeTab: "tasks",
  searchQuery: "",
  triePrefix: "",
  editingId: null,
};

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function toast(message, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  $("toastStack").appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function fmtDeadline(iso, hoursLeft) {
  const d = new Date(iso);
  const short = d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  if (hoursLeft === undefined || hoursLeft === null) return short;
  if (hoursLeft < 0) {
    const absH = Math.abs(hoursLeft);
    return absH >= 24 ? `${Math.round(absH / 24)}d overdue (${short})` : `${absH.toFixed(1)}h overdue (${short})`;
  }
  if (hoursLeft < 24) return `in ${hoursLeft.toFixed(1)}h (${short})`;
  return `in ${Math.round(hoursLeft / 24)}d (${short})`;
}

function toLocalDatetimeInput(iso) {
  const d = iso ? new Date(iso) : new Date(Date.now() + 24 * 3600 * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/* ---------------- Data Loading ---------------- */
async function refreshAll() {
  const params = new URLSearchParams({
    status: $("filterStatus").value,
    category: $("filterCategory").value,
    priority: $("filterPriority").value,
    sort: $("sortBy").value,
    ready_only: $("filterReadyOnly").checked ? "true" : "false",
  });
  if (state.searchQuery.trim()) params.set("q", state.searchQuery.trim());

  const [filteredRes, allRes, planRes, dsRes] = await Promise.all([
    api(`/api/tasks?${params.toString()}`),
    api(`/api/tasks?sort=urgency`),
    api(`/api/schedule/plan`),
    api(`/api/ds/snapshot?trie_prefix=${encodeURIComponent(state.triePrefix)}`),
  ]);

  state.tasks = filteredRes.tasks;
  state.allTasks = allRes.tasks;
  state.stats = filteredRes.stats;
  state.plan = planRes;
  state.ds = dsRes;

  renderHeaderState();
  renderKPIs();
  renderTasksTab();
  renderScheduleTab();
  renderHistoryTab();
  renderDSTab();
}

/* ---------------- Header & KPIs ---------------- */
function renderHeaderState() {
  const s = state.stats;
  if (!s) return;
  $("btnUndo").disabled = !s.can_undo;
  $("btnRedo").disabled = !s.can_redo;
  $("btnDeleteAll").disabled = s.total_tasks === 0;
  $("btnHistoryUndo").disabled = !s.can_undo;
  $("btnHistoryRedo").disabled = !s.can_redo;
  $("undoBadge").textContent = s.undo_count;
  $("redoBadge").textContent = s.redo_count;
}

function renderKPIs() {
  const s = state.stats;
  if (!s) return;
  const top = s.next_best;
  const cards = [
    { label: "All tasks", value: s.total_tasks, sub: `${s.todo} to do · ${s.in_progress} in progress · ${s.completed} done`, cls: "" },
    { label: "Ready to start", value: s.ready, sub: `${s.blocked} waiting for other tasks`, cls: "kpi-green" },
    { label: "Late / due today", value: `${s.overdue}/${s.due_today}`, sub: s.overdue > 0 ? "Needs attention" : "On track", cls: s.overdue > 0 ? "kpi-rose" : "kpi-amber" },
    { label: "Suggested next", value: top ? top.id : "—", sub: top ? top.title : "No tasks ready", cls: "kpi-cyan" },
    { label: "In your task queue", value: s.queue_size, sub: "Waiting to be started", cls: "" },
  ];
  $("kpiStrip").innerHTML = cards
    .map(
      (c) => `
      <div class="kpi-card ${c.cls}">
        <span class="kpi-label">${esc(c.label)}</span>
        <span class="kpi-value">${esc(c.value)}</span>
        <span class="kpi-sub" title="${esc(c.sub)}">${esc(c.sub)}</span>
      </div>`
    )
    .join("");
}

/* ---------------- Tab 1: Tasks ---------------- */
function renderTasksTab() {
  const top = state.stats?.next_best;
  const banner = $("nextBestBanner");
  if (top) {
    banner.innerHTML = `
      <div>
        <div class="spotlight-eyebrow">⚡ Suggested next task</div>
        <div class="spotlight-title">${esc(top.id)} — ${esc(top.title)}</div>
        <div class="spotlight-meta">Importance P${top.priority} · ${esc(fmtDeadline(top.deadline, top.hours_left))} · about ${top.estimated_minutes} min</div>
      </div>
      <div class="btn-group">
        ${top.in_queue ? `<span class="chip chip-queue">In your task queue</span>` : `<button class="btn btn-secondary btn-sm" onclick="enqueueOne('${esc(top.id)}')">+ Add to queue</button>`}
        <button class="btn btn-primary btn-sm" onclick="completeTask('${esc(top.id)}')">✓ Mark Done</button>
      </div>`;
  } else {
    banner.innerHTML = `
      <div>
        <div class="spotlight-eyebrow">All Caught Up</div>
        <div class="spotlight-title">No tasks are ready to start.</div>
        <div class="spotlight-meta">Add a task or finish the tasks that are holding others up.</div>
      </div>`;
  }

  $("taskResultCount").textContent = `${state.tasks.length} shown`;
  const list = $("taskList");
  if (!state.tasks.length) {
    list.innerHTML = `<div class="empty-state">No tasks match your search or filters.</div>`;
    return;
  }

  list.innerHTML = state.tasks
    .map((t) => {
      const stateClass = t.status === "completed"
        ? "completed"
        : t.urgency_band === "overdue"
        ? "overdue"
        : !t.is_ready
        ? "blocked"
        : t.status === "in_progress"
        ? "in_progress"
        : "";
      return `
        <article class="task-card ${stateClass}">
          <div>
            <div class="task-head">
              <span class="task-id">${esc(t.id)}</span>
              <h3 class="task-title">${esc(t.title)}</h3>
              <span class="chip chip-p${t.priority}">P${t.priority}</span>
              <span class="chip chip-cat">${esc(t.category)}</span>
              ${t.status === "completed"
                ? `<span class="chip chip-done">Completed</span>`
                : t.is_ready
                ? `<span class="chip chip-ready">Ready</span>`
                : `<span class="chip chip-blocked">Waiting for ${esc(t.blocking_prerequisites.join(", "))}</span>`}
              ${t.urgency_band === "overdue" && t.status !== "completed" ? `<span class="chip chip-overdue">Overdue</span>` : ""}
              ${t.in_queue ? `<span class="chip chip-queue">Queued</span>` : ""}
            </div>
            ${t.description ? `<p class="task-desc">${esc(t.description)}</p>` : ""}
            <div class="task-chips">
              <span class="chip chip-tag">🕒 ${esc(fmtDeadline(t.deadline, t.hours_left))}</span>
              <span class="chip chip-tag">⏱ ${t.estimated_minutes}m</span>
              ${t.prerequisites.length ? `<span class="chip chip-tag">Do these first: ${esc(t.prerequisites.join(", "))}</span>` : ""}
              ${t.tags.map((tag) => `<span class="chip chip-tag">#${esc(tag)}</span>`).join("")}
            </div>
          </div>
          <div class="task-side">
            <div class="score-pill" title="Suggested order considers importance, due date, time needed, and tasks that must be finished first.">${t.status === "completed" ? "DONE" : "Suggested"}</div>
            <div class="task-actions">
              ${t.status !== "completed"
                ? `<button class="btn btn-secondary btn-sm" onclick="completeTask('${esc(t.id)}')" title="Complete">✓ Done</button>
                   ${!t.in_queue && t.is_ready ? `<button class="btn btn-ghost btn-sm" onclick="enqueueOne('${esc(t.id)}')" title="Add to your task queue">Queue</button>` : ""}`
                : `<button class="btn btn-ghost btn-sm" onclick="reopenTask('${esc(t.id)}')">Reopen</button>`}
              <button class="btn btn-ghost btn-sm" onclick="openEditModal('${esc(t.id)}')">Edit</button>
              <button class="btn btn-danger btn-sm" onclick="deleteTask('${esc(t.id)}')">Del</button>
            </div>
          </div>
        </article>`;
    })
    .join("");
}

/* ---------------- Tab 2: Task plan ---------------- */
function renderScheduleTab() {
  const q = state.ds?.circular_queue;
  if (q) {
    $("queueSlotsView").innerHTML = q.slots
      .map(
        (s) => `
        <div class="q-slot ${s.key ? "filled" : ""}">
          <div class="q-slot-idx">
            <span>Place ${s.index + 1}</span>
            <span>
              ${s.is_head ? `<span class="q-ptr q-ptr-head">Next</span>` : ""}
              ${s.is_tail ? `<span class="q-ptr q-ptr-tail">Last</span>` : ""}
            </span>
          </div>
          <div class="q-slot-val" title="${esc(s.label || "empty")}">${s.key ? `${esc(s.key)}` : "—"}</div>
        </div>`
      )
      .join("");
    $("queueItemsView").innerHTML = q.detailed_items.length
      ? q.detailed_items
          .map((t, i) => `<span class="queue-chip">${i + 1}. ${esc(t.id)} · ${esc(t.title)}</span>`)
          .join("")
      : `<span class="muted">No tasks added yet. Add ready tasks to decide what to start next.</span>`;
  }

  // Task dependency diagram
  const dag = state.ds?.dependency_dag;
  if (dag) renderDagSvg(dag);

  // Suggested task order
  const p = state.plan;
  if (p) {
    $("planSummary").textContent = `${p.plan.length} tasks · about ${p.total_minutes} min total · ${p.at_risk_count} may be late`;
    $("planTimeline").innerHTML = p.plan.length
      ? p.plan
          .map(
            (item) => `
            <div class="plan-row ${item.at_risk ? "at-risk" : ""}">
              <div class="plan-step">${item.step}</div>
              <div class="plan-info">
                <div class="plan-title">${esc(item.id)} · ${esc(item.title)}</div>
                <div class="plan-meta">Importance P${item.priority} · about ${item.estimated_minutes} min · ${esc(fmtDeadline(item.deadline, item.hours_left))}${item.at_risk ? " · ⚠ May be late" : ""}</div>
              </div>
              <span class="chip ${item.is_ready ? "chip-ready" : "chip-blocked"}">${item.is_ready ? "Ready" : "Waiting"}</span>
            </div>`
          )
          .join("")
      : `<div class="empty-state">All tasks completed!</div>`;

    const bucketDefs = [
      ["overdue", "Overdue", "#f43f5e"],
      ["today", "Due in the next day", "#f59e0b"],
      ["soon", "Due in 1–3 days", "#6366f1"],
      ["this_week", "Due this week", "#06b6d4"],
      ["later", "Due later", "#8b9bb4"],
    ];
    $("deadlineBuckets").innerHTML = bucketDefs
      .map(([key, label, color]) => {
        const items = p.deadline_buckets[key] || [];
        return `
          <div class="bucket-col">
            <h3 style="color:${color}"><span>${label}</span><span>${items.length}</span></h3>
            ${items.length
              ? items.map((t) => `<div class="bucket-item"><span class="mono">${esc(t.id)}</span> · ${esc(t.title)}</div>`).join("")
              : `<div class="muted">None</div>`}
          </div>`;
      })
      .join("");
  }
}

function renderDagSvg(dag) {
  const wrap = $("dagSvgWrap");
  if (!dag.nodes.length) {
    wrap.innerHTML = `<div class="empty-state">No task connections to show.</div>`;
    return;
  }

  // Compute topological layers (longest path from root)
  const preds = {};
  const nexts = {};
  dag.nodes.forEach((n) => {
    preds[n.id] = [];
    nexts[n.id] = [];
  });
  dag.edges.forEach((e) => {
    preds[e.to]?.push(e.from);
    nexts[e.from]?.push(e.to);
  });

  const depth = {};
  const calcDepth = (id, seen = new Set()) => {
    if (depth[id] !== undefined) return depth[id];
    if (seen.has(id)) return 0;
    seen.add(id);
    const p = preds[id] || [];
    depth[id] = p.length ? 1 + Math.max(...p.map((x) => calcDepth(x, seen))) : 0;
    return depth[id];
  };
  dag.nodes.forEach((n) => calcDepth(n.id));

  const layers = {};
  dag.nodes.forEach((n) => {
    const d = depth[n.id] || 0;
    (layers[d] ||= []).push(n);
  });

  const colW = 165, rowH = 66, nodeW = 128, nodeH = 44, padX = 20, padY = 20;
  const maxLayer = Math.max(...Object.keys(layers).map(Number));
  const maxRows = Math.max(...Object.values(layers).map((arr) => arr.length));
  const width = Math.max(460, (maxLayer + 1) * colW + padX);
  const height = Math.max(200, maxRows * rowH + padY * 2);

  const pos = {};
  Object.entries(layers).forEach(([layerStr, nodes]) => {
    const col = Number(layerStr);
    nodes.sort((a, b) => a.id.localeCompare(b.id));
    const offsetY = (height - nodes.length * rowH) / 2;
    nodes.forEach((n, r) => {
      pos[n.id] = { x: padX + col * colW, y: offsetY + r * rowH + 8 };
    });
  });

  const colorFor = (st) =>
    st === "completed" ? { fill: "#1e293b", stroke: "#64748b", text: "#94a3b8" }
    : st === "blocked" ? { fill: "rgba(245,158,11,0.12)", stroke: "#f59e0b", text: "#fde68a" }
    : { fill: "rgba(16,185,129,0.12)", stroke: "#10b981", text: "#a7f3d0" };

  const edgesSvg = dag.edges
    .map((e) => {
      const a = pos[e.from], b = pos[e.to];
      if (!a || !b) return "";
      const x1 = a.x + nodeW, y1 = a.y + nodeH / 2;
      const x2 = b.x - 4, y2 = b.y + nodeH / 2;
      const mx = (x1 + x2) / 2;
      return `<path d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}" fill="none" stroke="#475569" stroke-width="1.8" marker-end="url(#arrow)" />`;
    })
    .join("");

  const nodesSvg = dag.nodes
    .map((n) => {
      const p = pos[n.id];
      const c = colorFor(n.state);
      const short = n.label.length > 15 ? n.label.slice(0, 14) + "…" : n.label;
      return `
        <g>
          <title>${esc(n.id)}: ${esc(n.label)} (${n.state})</title>
          <rect x="${p.x}" y="${p.y}" width="${nodeW}" height="${nodeH}" rx="8" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.5" />
          <text x="${p.x + 10}" y="${p.y + 17}" fill="${c.text}" font-family="var(--mono)" font-size="11" font-weight="700">${esc(n.id)}</text>
          <text x="${p.x + 10}" y="${p.y + 33}" fill="#e6edf7" font-size="10.5">${esc(short)}</text>
        </g>`;
    })
    .join("");

  wrap.innerHTML = `
    <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b" />
        </marker>
      </defs>
      ${edgesSvg}
      ${nodesSvg}
    </svg>`;
}

/* ---------------- Tab 3: Changes ---------------- */
function renderHistoryTab() {
  const h = state.ds?.history_dll;
  if (!h) return;
  $("historyMeta").textContent = `${h.size} saved changes · ${h.undo_count} can be undone · ${h.redo_count} can be redone`;
  const container = $("dllVisualizer");
  if (!h.nodes.length) {
    container.innerHTML = `<div class="empty-state">No changes yet.</div>`;
    return;
  }

  // Render newest at top while preserving pointer labels
  const nodes = [...h.nodes].reverse();
  container.innerHTML = nodes
    .map(
      (n, i) => `
      <div class="dll-row">
        <div class="dll-connector">
          <div class="dll-line" style="visibility:${i === 0 ? "hidden" : "visible"}"></div>
          <span>↕</span>
          <div class="dll-line" style="visibility:${i === nodes.length - 1 ? "hidden" : "visible"}"></div>
        </div>
        <div class="dll-node ${n.is_cursor ? "cursor" : ""} ${n.is_undone ? "undone" : ""}">
          <div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <span class="dll-action">${esc(n.action)}</span>
              <span class="mono muted">#${n.index} · ${esc(n.entry_id)}</span>
              ${n.is_cursor ? `<span class="dll-ptr-badge">Current</span>` : ""}
              ${n.index === 0 ? `<span class="chip chip-tag">Oldest</span>` : ""}
              ${n.index === h.size - 1 ? `<span class="chip chip-tag">Newest</span>` : ""}
              ${n.is_undone ? `<span class="chip chip-blocked">Undone</span>` : ""}
            </div>
            <div style="margin-top:4px;font-weight:500">${esc(n.summary)}</div>
          </div>
          <div class="mono muted" style="font-size:11px">${new Date(n.timestamp).toLocaleTimeString()}</div>
        </div>
      </div>`
    )
    .join("");
}

/* ---------------- Tab 4: How it works ---------------- */
function renderDSTab() {
  const ds = state.ds;
  if (!ds) return;

  // Task priority order
  const heap = ds.min_heap;
  $("heapMeta").textContent = `${heap.size} unfinished task(s), ordered so the most urgent comes first`;
  renderHeapSvg(heap);
  $("heapArrayStrip").innerHTML = heap.nodes
    .map(
      (n) => `
      <div class="arr-cell ${n.index === 0 ? "root" : ""}">
        <div class="arr-idx">[${n.index}]</div>
        <div style="font-weight:700">${esc(n.key)}</div>
        <div style="color:var(--cyan)">${n.score.toFixed(1)}</div>
      </div>`
    )
    .join("");

  // Quick task lookup
  const hm = ds.hash_map;
  $("hashMeta").textContent = `${hm.size} tasks stored so they can be found by name or ID`;
  const pct = Math.min(100, Math.round((hm.load_factor / hm.max_load_factor) * 100));
  $("hashLoadBar").innerHTML = `
    <div style="display:flex;justify-content:space-between;font-size:11.5px;font-family:var(--mono)">
      <span>Storage used</span>
      <span class="muted">${pct}%</span>
    </div>
    <div class="meter-track"><div class="meter-fill" style="width:${pct}%"></div></div>`;
  $("hashBucketsGrid").innerHTML = hm.buckets
    .map(
      (b) => `
      <div class="bucket-box ${b.chain.length > 1 ? "collision" : ""}">
        <div class="bucket-hdr"><span>Group ${b.index + 1}</span><span>${b.chain.length ? `${b.chain.length} task(s)` : "Empty"}</span></div>
        <div>${b.chain.length ? b.chain.map((c) => `<span class="bucket-node" title="${esc(c.label)}">${esc(c.key)}</span>`).join("") : `<span class="muted">∅</span>`}</div>
      </div>`
    )
    .join("");

  // Search words
  const tr = ds.prefix_trie;
  $("trieMeta").textContent = `Searchable words from ${tr.indexed_tasks} tasks${tr.truncated ? " (showing a sample)" : ""}`;
  $("trieTreeView").innerHTML = tr.tree ? renderTrieNode(tr.tree, 0) : `<span class="muted">No words found starting with "${esc(tr.prefix)}".</span>`;

  // Explain the app's task-organizing tools in plain language.
  const explanations = {
    "Indexed Binary Min-Heap": ["Task priority order", "Puts the task to do next at the top", "Quick to find; quick to reorder", "Tasks"],
    "Chained Hash Map": ["Quick task lookup", "Finds a task by its ID", "Quick to find, change, or remove", "Tasks"],
    "Doubly Linked List": ["Change history", "Keeps changes so they can be undone or redone", "Quick to save or undo", "Saved changes"],
    "Circular Array Queue": ["Task queue", "Keeps ready tasks in the order you added them", "Quick to add or start next", "Queued tasks"],
    "Prefix Trie": ["Search words", "Finds task titles and tags as you type", "Quick to search", "Words in task titles and tags"],
    "Directed Acyclic Graph": ["Task connections", "Keeps track of tasks that need to be done first", "Checks task order", "Tasks and connections"],
  };
  $("complexityBody").innerHTML = ds.complexity_matrix
    .map(
      (r) => {
        const [name, purpose, speed, space] = explanations[r.structure] || [r.structure, r.purpose, r.key_ops, r.space];
        return `
      <tr>
        <td style="font-weight:600">${esc(name)}</td>
        <td class="muted">${esc(purpose)}</td>
        <td>${esc(speed)}</td>
        <td>${esc(space)}</td>
      </tr>`;
      }
    )
    .join("");
}

function renderHeapSvg(heap) {
  const wrap = $("heapSvgWrap");
  if (!heap.nodes.length) {
    wrap.innerHTML = `<div class="empty-state">No unfinished tasks to show.</div>`;
    return;
  }
  const n = heap.nodes.length;
  const heightLevels = Math.floor(Math.log2(n)) + 1;
  const width = Math.max(580, Math.pow(2, heightLevels - 1) * 92);
  const levelH = 74;
  const height = heightLevels * levelH + 26;

  const coords = heap.nodes.map((_, i) => {
    const level = Math.floor(Math.log2(i + 1));
    const idxInLevel = i - (Math.pow(2, level) - 1);
    const totalInLevel = Math.pow(2, level);
    const x = ((idxInLevel + 0.5) / totalInLevel) * width;
    const y = 34 + level * levelH;
    return { x, y };
  });

  const edges = heap.nodes
    .map((node, i) => {
      let s = "";
      if (node.left !== null) {
        s += `<line x1="${coords[i].x}" y1="${coords[i].y}" x2="${coords[node.left].x}" y2="${coords[node.left].y}" stroke="#334155" stroke-width="1.8" />`;
      }
      if (node.right !== null) {
        s += `<line x1="${coords[i].x}" y1="${coords[i].y}" x2="${coords[node.right].x}" y2="${coords[node.right].y}" stroke="#334155" stroke-width="1.8" />`;
      }
      return s;
    })
    .join("");

  const nodes = heap.nodes
    .map((node, i) => {
      const c = coords[i];
      const isRoot = i === 0;
      return `
        <g>
          <title>${esc(node.key)}: ${esc(node.label)} (score ${node.score})</title>
          <circle cx="${c.x}" cy="${c.y}" r="24" fill="${isRoot ? "rgba(6,182,212,0.22)" : "#182032"}" stroke="${isRoot ? "#06b6d4" : "#6366f1"}" stroke-width="${isRoot ? 2.4 : 1.5}" />
          <text x="${c.x}" y="${c.y - 3}" text-anchor="middle" fill="#e6edf7" font-family="var(--mono)" font-size="10.5" font-weight="700">${esc(node.key)}</text>
          <text x="${c.x}" y="${c.y + 11}" text-anchor="middle" fill="${isRoot ? "#67e8f9" : "#94a3b8"}" font-family="var(--mono)" font-size="9.5">${node.score.toFixed(1)}</text>
        </g>`;
    })
    .join("");

  wrap.innerHTML = `<svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">${edges}${nodes}</svg>`;
}

function renderTrieNode(node, depth) {
  const badge = node.is_end ? ` <span class="trie-end">● (${node.task_count})</span>` : "";
  const children = node.children && node.children.length
    ? `<div class="trie-branch">${node.children.map((ch) => renderTrieNode(ch, depth + 1)).join("")}</div>`
    : "";
  return `<div><span class="trie-node-label">${esc(node.char)}${badge}</span>${children}</div>`;
}

/* ---------------- Actions ---------------- */
async function completeTask(id) {
  try {
    await api(`/api/tasks/${encodeURIComponent(id)}/complete`, { method: "POST" });
    toast(`Completed ${id}`, "success");
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function reopenTask(id) {
  try {
    await api(`/api/tasks/${encodeURIComponent(id)}/reopen`, { method: "POST" });
    toast(`Reopened ${id}`);
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function deleteTask(id) {
  if (!confirm(`Delete task ${id}? You can restore it anytime with Undo.`)) return;
  try {
    await api(`/api/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast(`Deleted ${id} (Undo available)`);
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function enqueueOne(id) {
  try {
    await api(`/api/tasks/${encodeURIComponent(id)}/enqueue`, { method: "POST" });
    toast(`Added ${id} to your task queue`, "success");
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function doUndo() {
  try {
    const res = await api("/api/undo", { method: "POST" });
    toast(res.message, res.ok ? "info" : "error");
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function doRedo() {
  try {
    const res = await api("/api/redo", { method: "POST" });
    toast(res.message, res.ok ? "info" : "error");
    await refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
}

/* ---------------- Modal ---------------- */
function openNewModal() {
  state.editingId = null;
  $("modalTitle").textContent = "New Task";
  $("fieldTaskId").value = "";
  $("fieldTitle").value = "";
  $("fieldDesc").value = "";
  $("fieldPriority").value = "3";
  $("fieldCategory").value = "Personal";
  $("fieldMinutes").value = "30";
  $("fieldDeadline").value = toLocalDatetimeInput();
  $("fieldStatus").value = "todo";
  $("fieldTags").value = "";
  $("modalError").classList.add("hidden");
  renderPrereqChecklist([], null);
  $("taskModal").classList.remove("hidden");
  $("fieldTitle").focus();
}

function openEditModal(id) {
  const t = state.allTasks.find((x) => x.id === id);
  if (!t) return;
  state.editingId = id;
  $("modalTitle").textContent = `Edit ${id}`;
  $("fieldTaskId").value = id;
  $("fieldTitle").value = t.title;
  $("fieldDesc").value = t.description || "";
  $("fieldPriority").value = String(t.priority);
  $("fieldCategory").value = t.category;
  $("fieldMinutes").value = String(t.estimated_minutes);
  $("fieldDeadline").value = toLocalDatetimeInput(t.deadline);
  $("fieldStatus").value = t.status;
  $("fieldTags").value = (t.tags || []).join(", ");
  $("modalError").classList.add("hidden");
  renderPrereqChecklist(t.prerequisites || [], id);
  $("taskModal").classList.remove("hidden");
}

function renderPrereqChecklist(selected, excludeId) {
  const opts = state.allTasks.filter((t) => t.id !== excludeId);
  $("prereqChecklist").innerHTML = opts.length
    ? opts
        .map(
          (t) => `
          <label class="prereq-opt" title="${esc(t.title)}">
            <input type="checkbox" name="prereq" value="${esc(t.id)}" ${selected.includes(t.id) ? "checked" : ""} />
            <span class="mono">${esc(t.id)}</span>
            <span>${esc(t.title)}</span>
          </label>`
        )
        .join("")
    : `<span class="muted">No other tasks yet.</span>`;
}

function closeModal() {
  $("taskModal").classList.add("hidden");
}

/* ---------------- Autocomplete ---------------- */
let searchTimer = null;
async function handleSearchInput(e) {
  const val = e.target.value;
  state.searchQuery = val;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const menu = $("autocompleteMenu");
    if (val.trim()) {
      try {
        const res = await api(`/api/search?q=${encodeURIComponent(val)}`);
        if (res.suggestions.length) {
          menu.innerHTML = res.suggestions
            .map(
              (s) => `
              <div class="auto-item" data-term="${esc(s.term)}">
                <span class="auto-term">${esc(s.term)}</span>
                <span class="auto-count">${s.count} task(s)</span>
              </div>`
            )
            .join("");
          menu.classList.remove("hidden");
          menu.querySelectorAll(".auto-item").forEach((el) => {
            el.addEventListener("mousedown", () => {
              $("globalSearch").value = el.dataset.term;
              state.searchQuery = el.dataset.term;
              menu.classList.add("hidden");
              refreshAll();
            });
          });
        } else {
          menu.classList.add("hidden");
        }
      } catch {
        menu.classList.add("hidden");
      }
    } else {
      menu.classList.add("hidden");
    }
    await refreshAll();
  }, 150);
}

/* ---------------- Event Wiring ---------------- */
function bindEvents() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      state.activeTab = btn.dataset.tab;
      $(`tab-${state.activeTab}`).classList.add("active");
    });
  });

  $("globalSearch").addEventListener("input", handleSearchInput);
  $("globalSearch").addEventListener("blur", () => setTimeout(() => $("autocompleteMenu").classList.add("hidden"), 150));

  ["filterStatus", "filterCategory", "filterPriority", "sortBy", "filterReadyOnly"].forEach((id) => {
    $(id).addEventListener("change", refreshAll);
  });

  $("triePrefixInput").addEventListener("input", (e) => {
    state.triePrefix = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refreshAll, 150);
  });

  $("btnUndo").addEventListener("click", doUndo);
  $("btnRedo").addEventListener("click", doRedo);
  $("btnHistoryUndo").addEventListener("click", doUndo);
  $("btnHistoryRedo").addEventListener("click", doRedo);

  $("btnResetDemo").addEventListener("click", async () => {
    if (!confirm("Reset all tasks back to the sample dataset?")) return;
    await api("/api/seed/reset", { method: "POST" });
    toast("Sample dataset restored", "success");
    await refreshAll();
  });

  $("btnDeleteAll").addEventListener("click", async () => {
    const count = state.stats?.total_tasks || 0;
    if (!count || !confirm(`Delete all ${count} tasks? Undo restores recent deletions one task at a time.`)) return;
    try {
      const res = await api("/api/tasks", { method: "DELETE" });
      toast(`Deleted ${res.deleted_count} tasks`, "success");
      await refreshAll();
    } catch (e) {
      toast(e.message, "error");
    }
  });

  $("btnEnqueueReady").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/enqueue-ready", { method: "POST", body: JSON.stringify({ count: 3 }) });
      toast(res.enqueued.length ? `Added to your task queue: ${res.enqueued.join(", ")}` : "No more ready tasks to add", "success");
      await refreshAll();
    } catch (e) {
      toast(e.message, "error");
    }
  });

  $("btnDequeueStart").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/dequeue", { method: "POST" });
      toast(res.message, res.ok ? "success" : "info");
      await refreshAll();
    } catch (e) {
      toast(e.message, "error");
    }
  });

  $("btnNewTask").addEventListener("click", openNewModal);
  $("btnCloseModal").addEventListener("click", closeModal);
  $("btnCancelModal").addEventListener("click", closeModal);
  $("taskModal").addEventListener("click", (e) => {
    if (e.target === $("taskModal")) closeModal();
  });

  $("taskForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("modalError");
    errEl.classList.add("hidden");

    const localDt = $("fieldDeadline").value;
    const isoDeadline = localDt ? new Date(localDt).toISOString() : new Date(Date.now() + 86400000).toISOString();
    const prereqs = [...document.querySelectorAll('input[name="prereq"]:checked')].map((el) => el.value);
    const payload = {
      title: $("fieldTitle").value.trim(),
      description: $("fieldDesc").value.trim(),
      priority: Number($("fieldPriority").value),
      category: $("fieldCategory").value,
      estimated_minutes: Number($("fieldMinutes").value),
      deadline: isoDeadline,
      status: $("fieldStatus").value,
      tags: $("fieldTags").value.split(",").map((s) => s.trim()).filter(Boolean),
      prerequisites: prereqs,
    };

    try {
      if (state.editingId) {
        await api(`/api/tasks/${encodeURIComponent(state.editingId)}`, { method: "PUT", body: JSON.stringify(payload) });
        toast(`Updated ${state.editingId}`, "success");
      } else {
        const res = await api("/api/tasks", { method: "POST", body: JSON.stringify(payload) });
        toast(`Created ${res.task.id}`, "success");
      }
      closeModal();
      await refreshAll();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
      e.preventDefault();
      if (state.stats?.can_undo) doUndo();
    } else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === "y" || (e.key.toLowerCase() === "z" && e.shiftKey))) {
      e.preventDefault();
      if (state.stats?.can_redo) doRedo();
    } else if (e.key === "Escape") {
      closeModal();
    }
  });
}

bindEvents();
refreshAll().catch((err) => toast(`Failed to load: ${err.message}`, "error"));
