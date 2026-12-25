"use strict";

window.bindSystemTools = function ({$, tr, state, api, loadJob, current, uploadVideo, renderNavigation}) {
  const sections = ["config", "models", "cache", "plan", "inspect"];
  const tabs = ["preferences", ...sections];
  const modelKeys = ["vision_model", "llm_model", "tts_engine", "subtitle_model",
    "kokoro_model", "qwen3_model", "indextts_model", "vision_workers", "long_video_overview"];
  const basics = ["content_language", "ui_language", "quality", "output_height", "output_fps",
    "style_preset", "subtitle_size", "tts_speed", "bgm_volume", "cache_enabled"];
  const workspace = $("system-workspace"), panel = $("system-panel"), status = $("system-status");
  const changes = new Map();
  let section, config, focus, version = 0, task, trigger, saving = false;
  const request = (action, body = {}) => api("/api/system/" + action + "?ui_language=" + state.lang,
    {method: "POST", body});
  function node(tag, text, cls) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  }
  function button(text, action, cls = "") {
    const item = node("button", text, "btn " + cls);
    item.type = "button";
    item.onclick = async () => {
      const generation = version;
      item.disabled = true;
      try { await action(); }
      catch (err) { if (generation === version) status.textContent = err.message; }
      finally { item.disabled = false; }
    };
    return item;
  }
  function input(label, value = "") {
    const field = node("input");
    field.type = "text";
    field.placeholder = field.ariaLabel = tr(label);
    field.value = value;
    return field;
  }
  function fieldName(key) {
    for (const prefix of ["sys_key_", "chat_", "tool_"]) {
      const label = tr(prefix + key);
      if (label !== prefix + key) return label;
    }
    return key;
  }
  function markDrafts() {
    $("system-save").hidden = $("system-reset").hidden = !changes.size;
    $("system-save").textContent = tr("sys_review") + " · " + changes.size;
  }
  function stage(key, value) {
    changes.set(key, value);
    markDrafts();
    status.textContent = tr("sys_pending");
    panel.querySelectorAll("[data-key]").forEach(row => {
      if (row.dataset.key === key) row.classList.add("modified");
    });
  }
  async function save(init) {
    const diff = [...changes].map(([key, value]) => {
      const previous = config.fields.find(f => f.key === key).value;
      return fieldName(key) + "   " + previous + " → " + (value ?? tr("sys_restore"));
    });
    if (saving || !window.confirm([tr(init ? "sys_confirm_init" : "sys_confirm"), config.path, ...diff].join("\n"))) return;
    workspace.inert = saving = true;
    try {
      config = await request("save", {init, changes: Object.fromEntries(changes), revision: config.revision, confirm: "save"});
      changes.clear();
      markDrafts();
      $("video-lang").disabled = !!config.fixed_language;
      if (config.fixed_language) $("video-lang").value = "";
      state.importOptions.fixed_language = config.fixed_language;
      if (state.jobId) await loadJob(state.jobId, {keepSelection: true, automatic: true});
      await show(section, focus);
      status.textContent = tr("sys_saved");
    } catch (err) { status.textContent = err.message; }
    finally { workspace.inert = saving = false; }
  }
  function split() {
    const side = node("div", null, "sys-side"), body = node("div", null, "sys-body");
    panel.append(side, body);
    return [side, body];
  }
  function settings(direction, models) {
    const [side, body] = split(), search = input("sys_search"), list = node("div", null, "sys-list");
    side.append(search, list);
    const preferred = models ? modelKeys : [...basics, ...modelKeys];
    const fields = config.fields.filter(f => !models || preferred.includes(f.key));
    const rank = f => preferred.includes(f.key) ? preferred.indexOf(f.key) : 99;
    fields.sort((a, b) => rank(a) - rank(b));
    const match = /^([a-z_0-9]+)(?:(=)(.*)|(!))?$/.exec(direction || "");
    const suggested = fields.find(f => f.key === match?.[1]);
    if (direction && !suggested) status.textContent = tr("sys_unknown");
    if (suggested && !suggested.locked && (match[2] || match[4])) {
      stage(suggested.key, match[4] ? null : match[3]);
    }
    function select(field) {
      const {key, choices, value, owner, locked} = field;
      focus = key;
      list.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.key === key)));
      body.replaceChildren(node("h3", fieldName(key)), node("code", key));
      body.append(node("p", tr("sys_effective") + " · " + String(value || (value === "" ? tr("sys_auto") : value)) +
        "  (" + tr("sys_" + owner) + ")"));
      if (key === "long_video_overview") body.append(node("p", tr("sys_overview_help")));
      const draft = changes.has(key) ? changes.get(key) : value;
      const options = typeof value === "boolean" ? ["true", "false"] : choices;
      const fieldInput = options.length ? node("select") : input("sys_value");
      fieldInput.id = "system-value";
      fieldInput.ariaLabel = fieldName(key);
      for (const option of options) {
        const caption = tr("sys_opt_" + (option || "auto"));
        fieldInput.add(new Option(caption.startsWith("sys_opt_") ? option : caption, option));
      }
      if (typeof value === "number" && !options.length) {
        fieldInput.type = "number";
        fieldInput.step = "any";
        if (field.bounds) [fieldInput.min, fieldInput.max] = field.bounds;
      }
      fieldInput.value = String(draft ?? field.default);
      fieldInput.disabled = locked;
      if (draft === null) body.append(node("p", tr("sys_restoring")));
      fieldInput.oninput = () => stage(key, fieldInput.value);
      body.append(fieldInput);
      if (locked) body.append(node("p", tr(owner === "env" ? "sys_env_lock" : owner === "profile" ? "sys_profile_lock" : "sys_locked")));
      else {
        if (owner === "file") body.append(button(tr("sys_restore"), () => { stage(key, null); select(field); }));
        if (field.bounds) body.append(node("p", tr("sys_range") + " · " + field.bounds.join(" – ")));
      }
      if (!models) body.append(node("p", tr("sys_scope")), node("code", config.path, "sys-path"));
      if (config.revision === "missing") {
        body.append(button(tr("sys_init"), () => {
          if (changes.size) { status.textContent = tr("sys_pending"); return; }
          return save(true);
        }));
      }
      if (!models && config.editor && config.revision !== "missing") {
        body.append(button(tr("sys_editor"), async () => {
          if (changes.size) { status.textContent = tr("sys_pending"); return; }
          await request("editor", {confirm: "editor"});
          status.textContent = tr("sys_external");
        }));
      }
      if (models) renderModels(body, key, fieldInput, locked);
    }
    function draw() {
      const filtered = fields.filter(f => (fieldName(f.key) + " " + f.key).toLowerCase().includes(search.value.toLowerCase()));
      list.replaceChildren();
      for (const field of filtered) {
        const row = button(fieldName(field.key), () => select(field), changes.has(field.key) ? "modified" : "");
        row.dataset.key = field.key;
        list.append(row);
      }
      const chosen = filtered.find(f => f.key === focus) || filtered[0];
      if (chosen) select(chosen);
      else body.replaceChildren(node("p", tr("sys_unknown")));
    }
    focus = suggested?.key || (models ? modelKeys[0] : basics[0]);
    search.oninput = draw;
    draw();
    list.querySelector("[aria-pressed=true]")?.scrollIntoView({block: "nearest"});
  }
  function renderModels(body, key, control, locked) {
    body.append(node("h4", tr("sys_installed")));
    const installed = node("div", tr("sys_loading"), "sys-models");
    body.append(installed);
    request("models").then(({models}) => {
      installed.replaceChildren(node("p", tr(models.length ? "sys_model_hint" : "sys_empty")));
      for (const model of models) {
        const name = model.name + " · " + model.size;
        if (!locked && ["llm_model", "vision_model"].includes(key)) {
          installed.append(button(name, () => { control.value = model.name; stage(key, model.name); }));
        } else installed.append(node("p", name));
      }
    }).catch(err => { installed.textContent = err.message; });
    const name = input("sys_model_name");
    const progress = node("p"), actions = node("div", null, "sys-row");
    const start = button(tr("sys_download"), async () => {
      const model = name.value.trim();
      if (!model || task || !window.confirm(tr("sys_pull_confirm") + "\n" + model)) return;
      task = (await request("download", {name: model, confirm: "download"})).task;
      watch();
    });
    const cancel = button(tr("btn_cancel"), () => request("download-cancel", {task}));
    actions.append(name, start, cancel);
    body.append(node("h4", tr("sys_add_model")), actions, progress);
    async function watch() {
      start.hidden = !!task;
      cancel.hidden = !task;
      if (!task || !progress.isConnected) return;
      progress.textContent = tr("sys_pulling");
      try {
        const result = await request("download-status", {task});
        if (!progress.isConnected) return;
        if (["queued", "running"].includes(result.status)) return setTimeout(watch, 1500);
        task = null;
        await show("models", focus);
        status.textContent = tr(result.status === "done" ? "sys_downloaded" :
          result.status === "canceled" ? "canceled" : "sys_model_error");
      } catch (err) { progress.textContent = err.message; }
    }
    watch();
  }
  function cache(data) {
    const body = node("div", null, "sys-body");
    body.append(node("h3", tr("tool_cache") + " · " + data.size), node("code", data.path),
      node("p", tr(data.enabled ? "sys_enabled" : "sys_disabled")));
    for (const group of data.groups) {
      const row = node("article", null, "sys-row");
      row.append(node("strong", tr("step_" + group.group)), node("span", group.files + " " + tr("sys_files")),
        node("span", group.size));
      body.append(row);
    }
    const clean = button(tr("sys_clean"), async () => {
      if (!window.confirm([tr("sys_clean_confirm"), data.path, data.size].join("\n"))) return;
      await request("clean", {revision: data.revision, confirm: "clean"});
      await show("cache");
      status.textContent = tr("sys_cleaned");
    }, "danger");
    clean.disabled = !data.files;
    body.append(node("p", tr("sys_cache_help")), clean,
      button(tr("sys_refresh"), () => show("cache")), button(tr("sys_cache_switch"), () => show("config", "cache_enabled")));
    panel.append(body);
  }
  function plan() {
    const body = node("div", null, "sys-body"), source = node("select"), results = node("div");
    const entries = current();
    if (entries.length) source.add(new Option(tr("sys_selection") + " · " + entries.length, ""));
    for (const card of state.jobs) {
      source.add(new Option((card.video?.path?.split("/").pop() || card.id) + " · " + card.id, card.id));
    }
    source.ariaLabel = tr("tool_plan");
    const analysis = node("input"), analysisLabel = node("label", null, "sys-row");
    analysis.type = "checkbox";
    analysisLabel.append(analysis, node("span", tr("sys_analysis")));
    source.onchange = analysis.onchange = () => {
      analysisLabel.hidden = !!source.value || !entries.some(item => !item.id);
      results.replaceChildren();
      status.textContent = "";
    };
    source.onchange();
    const run = button(tr("sys_preview"), async () => {
      const selected = source.value ? [{id: source.value}] : entries;
      const generation = version;
      const onlyAnalysis = analysis.checked;
      analysis.disabled = source.disabled = true;
      results.replaceChildren();
      let count = 0;
      for (const item of selected) {
        if (generation !== version || workspace.hidden) return;
        status.textContent = tr("sys_loading") + " " + (++count) + "/" + selected.length;
        const row = node("details");
        row.open = selected.length === 1;
        const summary = node("summary", item.name || item.file?.name || item.id);
        row.append(summary);
        results.append(row);
        try {
          const data = item.id ? await request("plan", {job: item.id}) : await uploadVideo(item.file, onlyAnalysis, true);
          const stages = data.stages.filter(step => step.action === "run");
          summary.textContent += " · " + (stages.length ? stages.map(s => tr("step_" + s.stage)).join(" → ") : tr("sys_ready"));
          row.append(node("p", [data.video.width + " × " + data.video.height, data.video.duration + " s",
            data.models.vlm, data.models.llm, data.models.tts, data.models.asr,
            tr(data.cache.enabled ? "sys_enabled" : "sys_disabled")].join(" · ")));
          for (const step of data.stages) {
            const line = node("article", null, "sys-row");
            line.append(node("strong", tr("step_" + step.stage)), node("span", tr("sys_" + step.action)), node("span", step.note));
            row.append(line);
          }
          const more = node("details");
          more.append(node("summary", tr("sys_detail")), node("pre", JSON.stringify(data, null, 2)));
          row.append(more);
        } catch (err) { summary.textContent += " · " + err.message; }
      }
      analysis.disabled = source.disabled = false;
      if (generation === version) status.textContent = tr("sys_plan_done");
    }, "primary");
    run.disabled = !source.options.length;
    body.append(node("h3", tr("tool_plan")), node("p", tr(run.disabled ? "sys_no_input" : "sys_plan_help")), source, analysisLabel, run, results);
    panel.append(body);
  }
  function inspect(commands, direction) {
    const [side, body] = split(), search = input("sys_find"), list = node("div", null, "sys-list");
    side.append(search, list);
    let active;
    async function select(item) {
      active = item.command;
      status.textContent = "";
      list.querySelectorAll("button").forEach(row => row.setAttribute("aria-pressed", String(row.textContent === active)));
      body.replaceChildren(node("h3", active), node("code", item.id), node("p", item.description));
      const detail = await request("describe", {command: item.command});
      if (active !== item.command) return;
      const schema = node("details"), area = node("textarea"), output = node("pre");
      schema.append(node("summary", tr("sys_schema")), node("pre", JSON.stringify({input: detail.schema, output: detail.output}, null, 2)));
      area.rows = 5;
      area.oninput = () => { status.textContent = output.textContent = ""; };
      area.ariaLabel = tr("sys_inputs");
      area.value = JSON.stringify(detail.examples[0] || {}, null, 2);
      body.append(node("p", item.tags.join(" · ")), schema, node("h4", tr("sys_inputs")), area,
        button(tr("sys_validate"), async () => {
          let inputs;
          const candidate = area.value;
          try { inputs = JSON.parse(candidate); } catch { status.textContent = tr("sys_bad_json"); return; }
          const {validation} = await request("validate", {command: item.command, inputs});
          if (!area.isConnected || area.value !== candidate) return;
          status.textContent = tr(validation.valid ? "sys_valid" : "sys_failed");
          output.textContent = status.textContent + "\n" + JSON.stringify(validation, null, 2);
        }, "primary"), output);
    }
    function draw() {
      list.replaceChildren();
      const hits = commands.filter(item => JSON.stringify(item).toLowerCase().includes(search.value.toLowerCase()));
      for (const item of hits) list.append(button(item.command, () => select(item)));
      if (hits.length) {
        const exact = hits.find(c => c.command === search.value || c.id === search.value);
        list.children[Math.max(0, hits.indexOf(exact))].click();
      }
      else { active = null; body.replaceChildren(node("p", tr("sys_unknown"))); }
    }
    search.value = direction || "";
    search.oninput = draw;
    draw();
  }
  async function show(next, direction = "") {
    if (!tabs.includes(next)) return;
    section = next;
    const active = ++version;
    const preferences = section === "preferences";
    $("user-preferences").hidden = !preferences;
    panel.hidden = preferences;
    $("system-foot").hidden = preferences;
    for (const tab of $("system-tabs").children) tab.setAttribute("aria-pressed", String(tab.dataset.section === section));
    status.textContent = preferences ? "" : tr("sys_loading");
    panel.replaceChildren();
    if (preferences) return;
    try {
      if (["config", "models"].includes(section) && (!config || !changes.size)) {
        const snapshot = await request("config");
        if (active !== version) return;
        config = snapshot;
      }
      const data = ["inspect", "cache"].includes(section) ? await request(section) : null;
      if (active !== version) return;
      status.textContent = "";
      if (section === "config" || section === "models") settings(direction, section === "models");
      if (section === "plan") plan();
      if (section === "cache") cache(data);
      if (section === "inspect") inspect(data.commands, direction);
    } catch (err) { if (active === version) status.textContent = err.message; }
  }
  function open(name, direction = "") {
    if (workspace.hidden) trigger = document.activeElement;
    workspace.hidden = false;
    $("studio").dataset.settings = "open";
    $("system-open").setAttribute("aria-pressed","true");
    renderNavigation();
    $("system-tabs").replaceChildren();
    for (const section of tabs) {
      const tab = button(tr(section === "preferences" ? "user_preferences" : "tool_" + section), () => show(section));
      tab.dataset.section = section;
      $("system-tabs").append(tab);
    }
    $("system-message").placeholder = $("system-message").ariaLabel = tr("sys_prompt");
    markDrafts();
    if (name || !section || section === "plan") show(name || section || "preferences", direction);
    else for (const tab of $("system-tabs").children) {
      tab.setAttribute("aria-pressed", String(tab.dataset.section === section));
    }
  }
  $("system-chat").onsubmit = async event => {
    event.preventDefault();
    const field = $("system-message"), message = field.value.trim();
    if (!message || field.disabled) return;
    const generation = version;
    field.disabled = true;
    status.textContent = tr("chat_thinking");
    try {
      const proposal = await request("chat", {section: section === "preferences" ? "config" : section, focus: section === "preferences" ? "" : focus || "", message});
      if (generation !== version) return;
      field.value = "";
      await show(proposal.section, proposal.direction);
    } catch (err) { if (generation === version) status.textContent = err.message; }
    finally { field.disabled = false; }
  };
  function close(restore = false) {
    if (workspace.hidden !== false) return;
    workspace.hidden = true;
    $("studio").dataset.settings = "";
    $("system-open").setAttribute("aria-pressed","false");
    renderNavigation();
    if (restore) (trigger?.getClientRects().length ? trigger : $("system-open")).focus();
  }
  $("system-open").onclick = () => workspace.hidden ? open() : close(true);
  $("system-close").onclick = () => close(true);
  $("system-message").onkeydown = event => {
    if (!event.isComposing && event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("system-chat").requestSubmit();
    }
  };
  $("system-reset").onclick = () => { changes.clear(); markDrafts(); show(section, focus); };
  $("system-save").onclick = () => save(false);
  return {sections, open, close, localize() { if (!workspace.hidden) open(section); }};
};
