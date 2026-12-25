"use strict";

// Both workspaces keep their own forms mounted while the rail changes size.
window.bindStudioRail = function ({$, tr, onExpand}) {
  const grip = $("rail-grip");
  const preference = "reachreel.rail.width";
  let preferred, dragOrigin;
  try { preferred = Number(localStorage.getItem(preference)); } catch {}
  const maximum = () => Math.max(312, Math.min(660, Math.floor(window.innerWidth * 0.46)));
  function resize(width) {
    const max = maximum();
    const value = Math.max(312, Math.min(max, Math.round(width || preferred || Math.min(460, window.innerWidth * 0.3))));
    $("guided").style.setProperty("--rail-width", value + "px");
    grip.setAttribute("aria-valuemin", "312");
    grip.setAttribute("aria-valuemax", String(max));
    grip.setAttribute("aria-valuenow", String(value));
    if (width != null) preferred = value;
  }
  function save() {
    try { localStorage.setItem(preference, String(preferred || 0)); } catch {}
  }
  grip.onpointerdown = event => {
    if (event.button !== 0) return;
    dragOrigin = {x: event.clientX, width: Number(grip.getAttribute("aria-valuenow"))};
    grip.setPointerCapture(event.pointerId);
  };
  grip.onpointermove = event => {
    if (dragOrigin && grip.hasPointerCapture(event.pointerId)) {
      resize(dragOrigin.width + dragOrigin.x - event.clientX);
    }
  };
  grip.onlostpointercapture = () => {
    dragOrigin = null;
    save();
  };
  grip.ondblclick = () => { preferred = 0; resize(); save(); };
  grip.onkeydown = event => {
    const width = Number(grip.getAttribute("aria-valuenow"));
    const next = {ArrowLeft:width + 16, ArrowRight:width - 16, Home:312, End:maximum()}[event.key];
    if (!next) return;
    event.preventDefault();
    resize(next);
    save();
  };
  window.addEventListener("resize", () => resize());
  resize();

  const rail = $("right-rail"), split = $("rail-split"), tasks = $("task-panel");
  const aiTitle = $("assistant-heading"), taskTitle = $("tasks-open");
  const storageKey = "reachreel.rail.split";
  let mode = "ai", ratio = 54;
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (["ai", "tasks", "split"].includes(saved?.mode)) mode = saved.mode;
    if (Number.isFinite(saved?.ratio)) ratio = Math.min(80, Math.max(20, saved.ratio));
  } catch {}
  // The creation conversation must stay visible even if Pro last maximized Tasks.
  let workspace = "pro";
  const layouts = {
    conversation: {mode:"ai", ratio:54},
    ai: {mode:"ai", ratio:54},
    pro: {mode, ratio},
  };
  function persist() {
    if (workspace !== "pro") return;
    try { localStorage.setItem(storageKey, JSON.stringify({mode, ratio})); } catch {}
  }
  function localize() {
    grip.ariaLabel = grip.title = tr("rail_resize");
    split.ariaLabel = split.title = tr("rail_height");
    for (const [id, section] of [["ai-size","ai"],["task-size","tasks"]]) {
      const button = $(id);
      button.title = button.ariaLabel = tr(mode === section ? "rail_restore" : "rail_max_" + section);
      button.textContent = mode === section ? "⊟" : "⛶";
    }
  }
  function layout(next, notify = true) {
    const wasHidden = tasks.hidden;
    mode = rail.dataset.mode = workspace === "conversation" && next === "tasks" ? "split" : next;
    rail.style.setProperty("--ai-height", ratio + "%");
    tasks.hidden = mode === "ai";
    $("focus-tasks").setAttribute?.("aria-expanded", String(!tasks.hidden));
    aiTitle.setAttribute("aria-expanded", String(mode !== "tasks"));
    taskTitle.setAttribute("aria-expanded", String(!tasks.hidden));
    split.setAttribute("aria-valuemin", "0");
    split.setAttribute("aria-valuemax", "100");
    split.setAttribute("aria-valuenow", String(mode === "ai" ? 100 : mode === "tasks" ? 0 : ratio));
    localize();
    if (notify && wasHidden && !tasks.hidden) onExpand();
  }
  function choose(next) {
    layout(next);
    persist();
  }
  aiTitle.onclick = () => choose(mode === "tasks" ? "split" : "tasks");
  taskTitle.onclick = () => choose(mode === "ai" ? "split" : "ai");
  $("ai-size").onclick = () => choose(mode === "ai" ? "split" : "ai");
  $("task-size").onclick = () => choose(mode === "tasks" ? "split" : "tasks");
  function adjust(value) {
    if (value <= 10) return layout("tasks");
    if (value >= 90) return layout("ai");
    ratio = Math.max(20, Math.min(80, Math.round(value)));
    layout("split");
  }
  split.onpointerdown = event => {
    if (event.button === 0) split.setPointerCapture(event.pointerId);
  };
  split.onpointermove = event => {
    if (!split.hasPointerCapture(event.pointerId)) return;
    const bounds = rail.getBoundingClientRect();
    adjust(100 * (event.clientY - bounds.top - 8) / Math.max(1, bounds.height - 16));
  };
  split.onlostpointercapture = persist;
  split.ondblclick = () => { ratio = 54; choose("split"); };
  split.onkeydown = event => {
    const value = Number(split.getAttribute("aria-valuenow"));
    const next = {ArrowUp: mode === "ai" ? ratio : value - 10,
      ArrowDown: mode === "tasks" ? ratio : value + 10, Home:0, End:100}[event.key];
    if (next == null) return;
    event.preventDefault();
    adjust(next);
    persist();
  };
  layout(mode, false);
  return {
    localize,
    setWorkspace(next) {
      if (workspace === next) return;
      layouts[workspace] = {mode, ratio};
      workspace = next;
      ratio = layouts[next].ratio;
      layout(layouts[next].mode);
    },
    showTasks() { if (tasks.hidden) choose("split"); },
    collapseTasks() { choose("ai"); },
  };
};
