/* The desktop host owns installation and process lifetime. Setup uses the same Studio API as Settings. */
window.bindDesktop = function ({$, tr, state, api, switchImport, closeVoices, closeSettings}) {
  const checks = $("setup-checks"), status = $("setup-status"), start = $("setup-start");
  let current = null, pending = false, task = "";
  const request = (action, body = {}) => api("/api/system/" + action + "?ui_language=" + state.lang,
    {method:"POST", body});
  const notify = message => window.webkit?.messageHandlers.desktop.postMessage(message);
  function row(title, detail, ready, action, onclick) {
    const item = document.createElement("div"), summary = document.createElement("div");
    const name = document.createElement("strong"), hint = document.createElement("p");
    item.className = "setup-row";
    name.textContent = title;
    hint.textContent = detail;
    summary.append(name, hint);
    item.append(summary);
    if (ready || action) {
      const control = document.createElement(ready ? "span" : "button");
      control.className = ready ? "ready" : "btn";
      control.textContent = tr(ready ? "doctor_ok" : action);
      if (!ready) control.onclick = onclick;
      item.append(control);
    }
    checks.append(item);
  }
  function render() {
    checks.replaceChildren();
    const {
      online, models, engine, missing, can_use_system_voice: canSwitch,
      memory_gb: memoryGb, recommended, disk_free_gb: diskFreeGb,
      platform_supported: platformOk = true, vision_workers: workers,
    } = current;
    const rec = recommended || {
      tier: "compact", supported: true,
      vision_model: "qwen3-vl:4b-instruct", llm_model: "qwen3.5:9b",
      vision_workers: 1, min_disk_gb: 15,
    };
    const memSupported = rec.supported !== false;
    const diskLow = diskFreeGb !== null && diskFreeGb !== undefined && diskFreeGb < rec.min_disk_gb;
    const hwLabel = memoryGb !== null && memoryGb !== undefined
      ? memoryGb + " GB RAM" + (diskFreeGb !== null && diskFreeGb !== undefined ? " · " + diskFreeGb + " GB free" : "")
      : tr("setup_tools_ok");
    if (!platformOk) {
      row(tr("setup_hardware"), tr("setup_platform_unsupported"), false);
    } else if (!memSupported) {
      row(tr("setup_hardware"), hwLabel + " · " + tr("setup_memory_insufficient"), false);
    } else if (diskLow) {
      row(tr("setup_hardware"), hwLabel + " · " + tr("setup_disk_low").replace("{gb}", String(rec.min_disk_gb)), false);
    } else {
      row(tr("setup_hardware"), hwLabel + " · " + tr("setup_tier_" + rec.tier), true);
    }
    row(tr("setup_tools"), missing.join(" · ") || tr("setup_tools_ok"), !missing.length);
    row("Ollama", tr(online ? "setup_local" : "setup_ollama"), online, "setup_open", () => {
      notify({ollama:true});
      status.textContent = tr("setup_recheck");
    });
    const recChanges = {
      vision_model: rec.vision_model,
      llm_model: rec.llm_model,
      vision_workers: String(rec.vision_workers),
    };
    const matchesRec = models.every(model => model.name === recChanges[model.key])
      && String(workers) === String(rec.vision_workers);
    if (memSupported && current.can_use_light && !matchesRec) {
      const tip = rec.vision_model + " + " + rec.llm_model + " · workers=" + rec.vision_workers;
      row(tr("setup_light"), tip, false, "setup_use_light", () => save(recChanges, "setup_light_confirm"));
    }
    for (const model of models) {
      const allowDownload = online && memSupported && platformOk && !diskLow;
      row(tr("sys_key_" + model.key), model.name, model.ready, allowDownload && "sys_download", () => download(model.name));
    }
    const systemVoice = engine === "say";
    row(tr("setup_voice"), systemVoice ? tr("setup_say") : engine + " · " + tr("setup_voice_tip"),
      systemVoice, canSwitch && "setup_use_say", () => save({tts_engine:"say"}, "setup_say_confirm"));
    start.disabled = !platformOk || !memSupported || !online || missing.length > 0 || !models.every(model => model.ready);
    $("setup-library").disabled = missing.length > 0;
    $("setup-library").hidden = !start.disabled;
  }
  async function check() {
    if (pending) return;
    pending = true;
    start.disabled = $("setup-retry").disabled = true;
    checks.replaceChildren();
    status.textContent = tr("doctor_checking");
    try {
      current = await request("setup");
      render();
      status.textContent = tr(start.disabled ? "setup_incomplete" : "setup_ready");
    } catch (error) {
      status.textContent = error.message;
    } finally {
      pending = $("setup-retry").disabled = false;
    }
  }
  async function save(changes, prompt) {
    if (pending || !window.confirm(tr(prompt))) return;
    pending = true;
    try {
      await request("save", {revision:current.revision, changes, confirm:"save"});
      pending = false;
      await check();
    } catch (error) {
      status.textContent = error.message;
    } finally { pending = false; }
  }
  async function download(name) {
    if (pending || task || !window.confirm(tr("sys_pull_confirm") + "\n" + name)) return;
    pending = true;
    start.disabled = $("setup-library").disabled = true;
    try {
      task = (await request("download", {name, confirm:"download"})).task;
      checks.replaceChildren();
      row(name, tr("setup_downloading"), false, "btn_cancel", () => request("download-cancel", {task}));
      status.textContent = tr("setup_download_note");
      while (task) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        const result = await request("download-status", {task});
        if (["running", "queued"].includes(result.status)) continue;
        task = "";
        pending = false;
        await check();
        if (result.status !== "done") status.textContent = tr(result.status === "canceled" ? "canceled" : "sys_model_error");
      }
    } catch (error) {
      task = "";
      render();
      status.textContent = error.message;
    } finally { pending = false; }
  }
  function close() {
    $("studio").dataset.setup = "";
    $("setup-page").hidden = true;
    if ($("studio").dataset.mode === "ai") {
      $("studio").dataset.aiShell = "on";
      const ai = $("ai-studio");
      if (ai) ai.hidden = false;
    }
    notify({started:true});
  }
  function open() {
    closeVoices();
    closeSettings();
    for (const id of ["project-video","video-player","cat-video"]) $(id).pause();
    $("studio").dataset.setup = "open";
    $("setup-page").hidden = false;
    check();
  }
  $("desktop-setup").hidden = false;
  $("desktop-setup").onclick = open;
  $("setup-retry").onclick = check;
  $("setup-close").onclick = close;
  if ($("setup-dismiss")) $("setup-dismiss").onclick = close;
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("studio").dataset.setup === "open") close();
  });
  $("setup-library").onclick = () => {
    close();
    $("catalog-open").click();
    $("cat-choose").dataset.quickJoin = "true";
    $("cat-choose").click();
  };
  start.onclick = () => {
    close();
    if ($("studio").dataset.mode === "ai") return;
    switchImport(false);
    $("video-file").click();
  };
  return {open};
};
