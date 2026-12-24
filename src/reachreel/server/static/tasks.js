// The queue is a view of Studio's durable projects. Only selections are local.
window.bindStudioTasks = function ({$, tr, state, api, jobStatus, loadJob, renderJobSelector, openProject, formatTime, busy, dirty}) {
  const guide = $("start-guide"), dialog = $("tasks-dialog"), status = $("task-status");
  const pref = "reachreel.guide.hidden";
  let dismissed = false;
  try { dismissed = localStorage.getItem(pref) === "1"; } catch {}
  function welcome(started) {
    $("guide-welcome").hidden = started || dismissed || !!state.jobs.length;
  }
  $("guide-open").onclick = () => guide.showModal();
  $("guide-close").onclick = () => guide.close();
  $("guide-dismiss").onclick = () => {
    dismissed = true;
    welcome();
    try { localStorage.setItem(pref, "1"); } catch {}
  };
  $("guide-pick").onclick = () => {
    $("review-first").checked = true;
    $("review-first").dispatchEvent(new Event("change"));
    $("pick-single").click();
  };
  for (const [from, to] of Object.entries({
    "guide-single":"new-btn", "guide-batch":"quick-batch", "guide-library":"catalog-open",
    "guide-check":"doctor-open", "task-check":"doctor-open",
  })) $(from).onclick = () => {
    (from === "task-check" ? dialog : guide).close();
    $(to).click();
  };

  const selected = new Map();
  const groups = ["all", "active", "retry", "review", "ready"];
  let filter = "all", timer, generation = 0, sending = false, visible = [];
  const name = job => job.video?.path?.split("/").pop() || job.id;
  const group = job => {
    if (job.runtime_state !== "idle") return "active";
    if (["failed", "canceled", "interrupted"].includes(job.task?.outcome)) return "retry";
    return jobStatus(job) === "ready" ? "ready" : "review";
  };
  function hint(job) {
    if (!job.video?.exists) return tr("task_missing");
    const qa = (job.status || job).qa;
    if (qa?.status === "fail" && !qa.stale) return tr("task_qa");
    if (job.task?.outcome === "canceled" && job.task.revision) return tr("task_stopped");
    if (job.task?.scope === "manual") return tr("task_manual");
    const stage = job.task?.stage || (job.status || job).pending_stages?.[0];
    if (["vlm","profile","script","tts"].includes(stage)) return tr("task_models");
    if (stage === "subtitles") return tr("task_subtitles");
    if (stage === "render" || stage === "mix") return tr("task_disk");
    return tr("retry_tip");
  }
  const eligible = job => !!job.task?.revision && group(job) === "retry";
  const stamp = job => job.task?.run_id + "/" + job.task?.revision;
  const chosen = () => visible.filter(job => eligible(job) && selected.get(job.id) === stamp(job));
  function updateActions() {
    const items = chosen(), count = visible.filter(eligible).length;
    $("task-all").disabled = sending || !count;
    $("task-all").checked = count && items.length === count;
    $("task-all").indeterminate = !!items.length && items.length < count;
    $("task-retry").textContent = tr("task_retry") + " · " + items.length;
    $("task-retry").disabled = sending || !items.length;
    $("task-timing").hidden = !items.some(job => job.pending_stages.includes("subtitles")
      && job.task.scope === "production");
    if ($("task-timing").hidden) $("task-segments").checked = false;
  }
  function choose(job, checked) {
    if (checked) selected.set(job.id, stamp(job));
    else selected.delete(job.id);
  }
  function button(label, onClick) {
    const el = document.createElement("button");
    el.className = "btn compact";
    el.textContent = label;
    el.onclick = onClick;
    el.disabled = sending;
    return el;
  }
  function draw() {
    const query = $("task-search").value.trim().toLowerCase();
    const jobs = state.jobs.filter(j => [name(j), j.id, tr(jobStatus(j))].some(v => v.toLowerCase().includes(query)));
    visible = jobs.filter(j => filter === "all" || group(j) === filter);
    const tabs = $("task-filter"), rows = $("task-rows"), scroll = rows.scrollTop;
    const focus = dialog.contains(document.activeElement) && document.activeElement.dataset.taskKey;
    tabs.replaceChildren();
    for (const key of groups) {
      const count = key === "all" ? jobs.length : jobs.filter(j => group(j) === key).length;
      const tab = button(tr("tasks_" + key) + "  " + count, () => {
        filter = key;
        selected.clear();
        draw();
      });
      tab.dataset.taskKey = key;
      tab.setAttribute("aria-pressed", String(filter === key));
      tabs.append(tab);
    }
    rows.replaceChildren();
    if (!visible.length) rows.textContent = tr(state.jobs.length ? "no_matches" : "empty_projects");
    for (const job of visible) {
      const row = document.createElement("div"), text = document.createElement("div");
      const title = document.createElement("strong"), note = document.createElement("small");
      row.className = "task-row";
      row.dataset.group = group(job);
      const box = document.createElement("input");
      box.type = "checkbox";
      box.ariaLabel = name(job);
      box.dataset.taskKey = "pick-" + job.id;
      box.disabled = sending || !eligible(job);
      box.checked = eligible(job) && selected.get(job.id) === stamp(job);
      box.onchange = () => { choose(job, box.checked); updateActions(); };
      title.textContent = name(job);
      const stage = job.active_stage || (group(job) === "retry" ? job.task.stage : job.pending_stages?.[0]);
      const step = stage && tr("step_" + stage);
      note.textContent = [job.id, step && !step.startsWith("step_") ? step : "",
        job.queue?.elapsed ? tr("task_elapsed") + " " + formatTime(job.queue.elapsed).split(".")[0] : "",
        group(job) === "retry" ? hint(job) : group(job) === "ready" && job.narration_status ? tr("task_silent") : ""]
        .filter(Boolean).join(" · ");
      text.append(title, note);
      const badge = document.createElement("span");
      badge.textContent = tr(jobStatus(job)) + (job.queue?.position ? " #" + job.queue.position : "");
      const visit = button(tr("task_view"), async () => {
        if (busy()) { status.textContent = tr("importing"); return; }
        dialog.close();
        if ($("studio").dataset.catalog === "open") $("library-toggle").click();
        await openProject(job.id);
      });
      visit.dataset.taskKey = "view-" + job.id;
      row.append(box, text, badge, visit);
      if (group(job) === "active" && !job.queue?.canceling) {
        const cancel = button(tr("btn_cancel"), () => submit([job], true));
        cancel.dataset.taskKey = "stop-" + job.id;
        row.append(cancel);
      }
      rows.append(row);
    }
    rows.scrollTop = scroll;
    if (focus) [...dialog.querySelectorAll("[data-task-key]")].find(el => el.dataset.taskKey === focus)?.focus({preventScroll:true});
    updateActions();
  }
  async function refresh() {
    if (!dialog.open || sending) return;
    const version = ++generation;
    clearTimeout(timer);
    try {
      const {jobs} = await api("/api/jobs");
      if (generation !== version) return;
      state.jobs = jobs;
      renderJobSelector();
      draw();
    } catch (error) {
      if (generation === version) status.textContent = error.message;
    } finally {
      if (generation === version && dialog.open) timer = setTimeout(refresh, 4000);
    }
  }
  async function submit(items, cancel) {
    if (sending || !items.length) return;
    if (!cancel && items.some(j => j.id === state.jobId && dirty())) {
      status.textContent = tr("task_dirty");
      return;
    }
    const segments = $("task-segments").checked;
    const summary = items.map(j => name(j) + " · " + j.id + (cancel ? "" : " · " + tr("task_" + j.task.scope)));
    if (!window.confirm([tr(cancel ? "task_cancel" : "task_confirm"), ...summary].join("\n"))) return;
    sending = true;
    generation++;
    clearTimeout(timer);
    draw();
    const errors = [];
    let count = 0;
    for (const job of items) {
      const body = cancel ? {run_id:job.active_run_id} : {
        stages:"resume", revision:job.task.revision, run_id:job.task.run_id,
        ...(segments && job.task.scope === "production" ? {asr:"none"} : {}),
      };
      try {
        const result = await api("/api/jobs/" + encodeURIComponent(job.id) + (cancel ? "/cancel" : "/stages"),
          {method:"POST", body});
        if (!(cancel ? result.canceled : result.queued)) throw new Error(tr("task_changed"));
        selected.delete(job.id);
        count++;
        if (job.id === state.jobId) await loadJob(job.id, {automatic:true, keepSelection:true});
      } catch (error) { errors.push(name(job) + " · " + error.message); }
    }
    status.textContent = [tr(cancel ? "cancel_requested" : "task_submitted") + " · " + count, ...errors].join("\n");
    sending = false;
    draw();
    refresh();
  }
  function open(target, scope) {
    if (sending) return;
    filter = groups.includes(scope) ? scope : "all";
    selected.clear();
    $("task-search").placeholder = $("task-search").ariaLabel = tr("project_search");
    $("task-search").value = target || "";
    $("task-segments").checked = false;
    const current = target && state.jobs.find(job => job.id === target);
    if (current && eligible(current)) choose(current, true);
    status.textContent = tr("task_intro");
    draw();
    dialog.showModal();
    refresh();
  }
  $("tasks-open").onclick = () => open();
  $("recover-task").onclick = () => open(state.jobId);
  $("tasks-close").onclick = () => dialog.close();
  dialog.onclose = () => { clearTimeout(timer); generation++; };
  $("task-refresh").onclick = refresh;
  $("task-search").oninput = () => { selected.clear(); draw(); };
  $("task-all").onchange = () => {
    visible.filter(eligible).forEach(job => choose(job, $("task-all").checked));
    draw();
  };
  $("task-retry").onclick = () => submit(chosen(), false);
  return {open, hint, welcome};
};
