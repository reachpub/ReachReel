"use strict";

// Both the assistant and the project menu open the same review before a write.
window.bindStudioTools = function ({$, tr, state, api, authedUrl, loadJob, showProfiles, openVoices, closeVoices,
                                    loadProfiles, selectPanel, showSidebar, hasDraft}) {
  const steps = ["vlm", "script", "tts", "subtitles", "translate", "youtube", "mix", "render", "qa", "cuts", "scene_evidence", "post", "licenses"];
  const panels = {script: "segment", tts: "segment", subtitles: "subtitles", mix: "mix", render: "mix", qa: "qa"};
  const nav = $("tool-nav");
  const visible = () => $("desk").dataset.panel === "production";
  let previous = "library", wasOpen = false, generation = 0;
  let step, project, revision, pending = false, submitting = false;
  const el = (tag, text) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
  };
  function button(label, handler) {
    const node = el("button", tr(label));
    node.className = "btn";
    node.type = "button";
    node.onclick = handler;
    return node;
  }
  function preview(file) {
    return authedUrl("/api/jobs/" + encodeURIComponent(project) + "/preview/" + file);
  }
  function download(name, value) {
    const link = el("a");
    link.download = name;
    link.href = URL.createObjectURL(new Blob([value], {type: "text/plain;charset=utf-8"}));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  }
  function renderCuts(root, cuts) {
    const chosen = new Set();
    const apply = button("tool_apply", () => {
      if (chosen.size && window.confirm(tr("tool_confirm"))) queue("cut_apply", [...chosen]);
    });
    apply.disabled = true;
    for (const warning of cuts.warnings || []) root.append(el("p", warning));
    if (!cuts.items.length) root.append(el("p", tr("tool_no_cuts")));
    for (const item of cuts.items) {
      const card = el("article"), label = el("label"), check = el("input");
      check.type = "checkbox";
      check.onchange = () => {
        if (check.checked) chosen.add(item.id);
        else chosen.delete(item.id);
        apply.disabled = !chosen.size;
      };
      label.append(check, el("span", item.start + " – " + item.end + " s · " + tr("tool_" + item.reason)));
      card.append(label);
      if (item.evidence) {
        const pair = el("div");
        pair.className = "voice-grid";
        for (const side of ["before", "after"]) {
          const pane = el("div", tr("tool_" + side)), video = el("video");
          video.src = preview(item.evidence + "/" + side + ".mp4");
          video.controls = true;
          video.preload = "metadata";
          pane.append(video);
          pair.append(pane);
        }
        card.append(pair);
      } else card.append(button("tool_evidence", () => queue("cut_evidence", [item.id])));
      root.append(card);
    }
    if (cuts.items.length) root.append(apply);
  }
  function renderPost(root, post) {
    const image = el("img"), cover = el("a", tr("tool_cover"));
    cover.className = "btn";
    cover.href = image.src = preview(post.cover);
    cover.download = "cover.jpg";
    image.alt = tr("tool_cover");
    const title = el("input"), body = el("textarea");
    title.type = "text";
    title.value = post.titles[0];
    body.value = post.description;
    body.rows = 5;
    const choices = el("div");
    for (const text of post.titles) {
      const choice = button("tool_post", () => { title.value = text; });
      choice.textContent = text;
      choices.append(choice);
    }
    const label = el("label", tr("tool_title")), description = el("label", tr("tool_body"));
    label.append(title);
    description.append(body);
    root.append(image, cover, choices, label, description,
      button("tool_download", () => download("post.txt", title.value + "\n\n" + body.value)));
  }
  function results() {
    const root = $("tool-result"), {tools, qa, status} = state.job;
    root.replaceChildren();
    if (tools.unavailable && ["licenses", "cuts", "post"].includes(step)) root.append(el("p", tr("tool_invalid")));
    if (tools[step + "_stale"]) root.append(el("p", tr("tool_stale")));
    if (step === "cuts" && tools.cuts) renderCuts(root, tools.cuts);
    if (step === "post" && tools.post) renderPost(root, tools.post);
    if (step === "licenses" && tools.licenses) {
      root.append(button("tool_download", () => download("licenses.md", tools.licenses)), el("pre", tools.licenses));
    }
    if (["translate", "youtube", "subtitles", "render"].includes(step)) {
      const files = status.artifacts?.subtitles && state.job.subtitles?.length && !status.pending_stages.includes("subtitles")
        ? ["subtitles.srt", ...(tools.translations || [])] : [];
      if (step === "youtube" && state.job.final_url && !state.job.settings.burn_subtitles &&
          !status.pending_stages.includes("render")) {
        const video = el("a", tr("youtube_video"));
        video.href = authedUrl(state.job.final_url);
        video.download = status.artifacts.output.split("/").pop();
        video.className = "btn primary";
        root.append(video);
      }
      for (const file of files) {
        const link = el("a", file);
        link.className = "btn";
        link.download = file;
        link.href = preview(file);
        root.append(link);
      }
    }
    if (step === "scene_evidence") {
      for (const id of tools.evidence || []) {
        const link = el("a", tr("tool_download_zip") + " · " + tr("tool_scene_label") + " " + id);
        link.className = "btn";
        link.href = preview("scene-" + id + ".zip");
        link.download = "scene-" + id + ".zip";
        root.append(link);
      }
    }
    if (step === "qa") {
      if (status.qa?.stale || !qa?.checks?.length) root.append(el("p", tr("qa_pending")));
      else for (const row of qa.checks) {
        const item = el("article"), badge = el("strong", row.status);
        badge.className = "qa-" + row.status;
        item.append(badge, el("span", " · " + row.id), el("p", row.message));
        root.append(item);
      }
    }
  }
  function localize() {
    if (!project || project !== state.jobId) return;
    nav.replaceChildren();
    for (const name of steps) {
      const status = state.job.status.stages?.find(s => s.stage === name)?.status;
      const label = tr("tool_" + name) + (status ? " · " + tr("tool_status_" + status) : "");
      nav.add(new Option(label, name));
    }
    $("tool-run").textContent = tr(step === "youtube" ? "youtube_run" : "tool_run");
    nav.value = step;
    $("tool-hint").textContent = tr("tool_hint_" + step);
    const inputs = {script: ["vlm"], tts: ["script"], subtitles: ["tts"], mix: ["tts"],
      translate: ["subtitles"], youtube: ["tts", "mix"], render: ["mix", "subtitles"], qa: ["render"], cuts: ["vlm"], scene_evidence: ["vlm"], post: ["vlm"]};
    const needs = (inputs[step] || []).filter(input =>
      state.job.status.stages?.some(s => s.stage === input && s.status !== "ok"));
    $("tool-needs").textContent = needs.length
      ? tr("tool_needs") + " · " + needs.map(input => tr("tool_" + input)).join(" / ") : "";
  }
  function choose(action, direction = "") {
    step = action;
    localize();
    $("tool-note").textContent = "";
    $("tool-scene-row").hidden = step !== "scene_evidence";
    if (step === "scene_evidence") {
      const scene = $("tool-scene");
      scene.replaceChildren();
      for (const item of state.job.evidence_scenes || []) {
        scene.add(new Option("#" + item.id + " · " + item.start.toFixed(2) + " s", String(item.id)));
      }
      if (direction) scene.value = direction;
    }
    $("tool-refresh-row").hidden = step !== "vlm";
    $("tool-brief-row").hidden = !["script", "post"].includes(step);
    $("tool-brief").value = direction;
    $("tool-speech").hidden = step !== "tts";
    $("tool-profile").replaceChildren(new Option(tr("tool_default"), ""));
    for (const p of $("voice-profile").options) {
      if (p.value) $("tool-profile").add(new Option(p.textContent, p.value));
    }
    $("tool-speed").value = "";
    $("tool-translation").hidden = step !== "translate";
    $("tool-language").value = direction || "en";
    $("tool-mode-row").hidden = step !== "render";
    $("tool-mode").value = "";
    $("tool-youtube").hidden = step !== "youtube";
    $("youtube-tags").value = direction || "en, ja";
    const rebuild = $("youtube-regenerate");
    rebuild.checked = !!state.job.status.pending_stages?.includes("subtitles") || !state.job.subtitles?.length;
    rebuild.onchange = () => {
      $("tool-timing-row").hidden = step !== "subtitles" && !(step === "youtube" && rebuild.checked);
    };
    rebuild.onchange();
    $("tool-strict-row").hidden = step !== "qa";
    $("tool-timing").value = $("asr-select").value === "none" ? "segments" : "speech";
    $("tool-strict").checked = $("tool-refresh").checked = false;
    $("tool-adjust").hidden = !panels[step];
    if (panels[step]) $("tool-adjust").textContent = tr("tool_adjust") + " · " + tr("tab_" + panels[step]);
    $("tool-body").scrollTop = 0;
    results();
  }
  function update(running, fresh = false) {
    if (!project) return;
    if (state.jobId !== project) {
      generation++;
      project = null;
      pending = submitting = false;
      $("tool-result").replaceChildren();
      return;
    }
    const locked = running || submitting || (pending && !fresh);
    $("tool-run").disabled = locked || (step === "scene_evidence" && !$("tool-scene").value);
    $("tool-cancel").hidden = !running;
    $("tool-nav").inert = $("tool-inputs").inert = $("tool-result").inert = locked;
    const note = $("tool-note");
    if (locked) note.textContent = tr("tool_running");
    else if (pending && fresh) {
      pending = false;
      revision = state.job.tools.revision;
      const event = state.job.events.at(-1);
      const targets = $("youtube-tags").value;
      choose(step, step === "scene_evidence" ? $("tool-scene").value : "");
      if (step === "youtube") $("youtube-tags").value = targets;
      const empty = step === "script" && state.job.status.narration_status;
      note.textContent = event?.status === "done" ? tr(empty ? "task_silent_choice" : "tool_done") :
        (event?.error || tr(event?.status === "canceled" ? "canceled" : "tool_invalid"));
    } else if (revision !== state.job.tools.revision) {
      note.textContent = tr("tool_changed");
      $("tool-run").disabled = true;
      nav.inert = $("tool-inputs").inert = $("tool-result").inert = true;
    }
  }
  async function queue(action, selection) {
    const note = $("tool-note");
    if (!visible() || project !== state.jobId || submitting || state.job.runtime_state !== "idle") return;
    if (revision !== state.job.tools.revision) return update(false);
    if (hasDraft()) { note.textContent = tr("tool_draft"); note.scrollIntoView(); return; }
    const body = {action, revision};
    if (selection) Object.assign(body, {selection, cut_revision: state.job.tools.cuts.revision});
    if (step === "scene_evidence") body.scene = Number($("tool-scene").value);
    if (step === "vlm") body.refresh = $("tool-refresh").checked;
    if (step === "qa") body.strict = $("tool-strict").checked;
    if (step === "translate") body.direction = $("tool-language").value.trim();
    if (step === "render" && $("tool-mode").value) body.subtitle_mode = $("tool-mode").value;
    if (step === "youtube") {
      body.targets = $("youtube-tags").value.split(/[,，\s]+/).filter(Boolean);
      body.regenerate = $("youtube-regenerate").checked;
      if (!window.confirm([tr("youtube_confirm"), body.regenerate ? tr("youtube_regenerate") : "",
        ...body.targets.map(tag => "subtitles." + tag + ".srt")].filter(Boolean).join("\n"))) return;
    }
    if (step === "subtitles" || step === "youtube") body.timing = $("tool-timing").value;
    if (step === "script" || step === "post") body.direction = $("tool-brief").value;
    if (step === "tts") {
      if (!$("tool-speed").reportValidity()) return;
      if ($("tool-profile").value === "!") {
        note.textContent = tr("tool_unknown_voice");
        return;
      }
      if ($("tool-speed").value) body.speed = $("tool-speed").valueAsNumber;
      if ($("tool-profile").value) body.profile = $("tool-profile").value;
    }
    const id = project, request = generation;
    $("tool-body").scrollTop = 0;
    submitting = true;
    update(false);
    try {
      await api("/api/jobs/" + encodeURIComponent(id) + "/tools", {method: "POST", body});
      if (state.jobId !== id || request !== generation) return;
      pending = true;
      submitting = false;
      await loadJob(id, {keepSelection: true, automatic: true});
    } catch (err) {
      if (request !== generation) return;
      pending = false;
      note.textContent = err.message;
    } finally {
      if (request === generation) {
        submitting = false;
        update(state.job?.runtime_state !== "idle");
      }
    }
  }
  function open(action, direction = "", expected, options = {}) {
    if (action === "voices") return showProfiles();
    if (action === "voice_design") return design(direction);
    if (!state.job?.tools || $("studio").dataset.view === "start") return;
    closeVoices();
    if (!visible()) {
      previous = $("desk").dataset.panel;
      wasOpen = $("desk").dataset.sidebar === "open";
      selectPanel("production");
    }
    if (submitting || (!action && project === state.jobId && revision === state.job.tools.revision)) {
      update(state.job.runtime_state !== "idle");
      return;
    }
    generation++;
    project = state.jobId;
    revision = expected || state.job.tools.revision;
    pending = state.job.runtime_state !== "idle";
    const next = state.job.status.pending_stages?.[0];
    choose(action === "report" ? "qa" : action || (steps.includes(next) ? next : "vlm"), direction);
    $("tool-speed").value = options.speed ?? "";
    $("tool-strict").checked = !!options.strict;
    $("tool-refresh").checked = !!options.refresh;
    if (options.timing) $("tool-timing").value = options.timing;
    if (options.subtitle_mode) $("tool-mode").value = options.subtitle_mode;
    if (options.profile) {
      $("tool-profile").value = options.profile;
      if (!$("tool-profile").value) {
        $("tool-profile").add(new Option(tr("tool_unknown_voice"), "!"));
        $("tool-profile").value = "!";
      }
    }
    update(pending);
  }
  function hide() {
    for (const video of $("tool-result").querySelectorAll("video")) video.pause();
  }
  function close() {
    selectPanel(previous === "tools");
    showSidebar(wasOpen || $("studio").dataset.mode === "pro");
    $("tools-open").focus();
  }
  nav.onchange = () => { choose(nav.value); update(state.job.runtime_state !== "idle"); };
  $("tools-open").onclick = () => visible() ? close() : open();
  $("show-production").onclick = () => open();
  $("tools-close").onclick = close;
  $("tool-run").onclick = () => queue(step);
  $("tool-cancel").onclick = () => $("cancel-btn").click();
  $("tool-adjust").onclick = () => {
    selectPanel(true);
    document.querySelector('.tab-btn[data-tab="' + panels[step] + '"]').click();
  };

  const voices = "/api/voice-profiles/";
  let task = null, designing = false;
  function design(direction = "") {
    if (!designing && (direction || !$("design-prompt").value)) {
      $("design-prompt").value = direction;
      $("design-status").textContent = "";
      $("design-lang").value = state.lang.startsWith("zh") ? "zh" : "en";
    }
    openVoices("voice-design");
  }
  $("profiles-design").onclick = () => design();
  $("design-close").onclick = showProfiles;
  $("design-form").onsubmit = async event => {
    event.preventDefault();
    if (designing) return;
    designing = true;
    const status = $("design-status"), name = $("design-name").value;
    const body = {name, design: $("design-prompt").value.trim(), sample_text: $("design-sample").value.trim(),
      voice_engine: $("design-engine").value, content_language: $("design-lang").value,
      speed: $("design-speed").valueAsNumber, pitch: $("design-pitch").valueAsNumber};
    const controls = $("design-form").querySelectorAll("input,select,textarea,#design-submit");
    controls.forEach(control => { control.disabled = true; });
    status.textContent = tr("voice_saving");
    try {
      const response = await api(voices + "design", {method: "POST", body});
      task = voices + "tasks/" + response.task;
      $("design-cancel").hidden = false;
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 1100));
        const result = await api(task);
        if (["running", "queued"].includes(result.status)) continue;
        if (result.status === "done") {
          await loadProfiles();
          status.textContent = tr("tool_done");
          if (!$("voice-workspace").hidden && !$("voice-design").hidden) details(name);
        } else status.textContent = tr(result.status === "canceled" ? "canceled" : "design_failed");
        break;
      }
    } catch (err) { status.textContent = err.message; }
    finally {
      designing = false;
      task = null;
      controls.forEach(control => { control.disabled = false; });
      $("design-cancel").hidden = true;
    }
  };
  $("design-cancel").onclick = async () => {
    try { await api(task + "/cancel", {method: "POST", body: {}}); }
    catch (err) { $("design-status").textContent = err.message; }
  };
  const view = $("voice-details"), audio = $("voice-reference"), remove = $("voice-delete");
  const comparison = $("voice-compare-audio"), pin = $("voice-pin");
  let detailsRequest = 0, pinnedName = "";
  function clearComparison() {
    pinnedName = "";
    comparison.pause();
    comparison.removeAttribute("src");
    comparison.load();
    $("voice-compare").hidden = true;
  }
  $("voice-compare-clear").onclick = clearComparison;
  audio.onplay = () => comparison.pause();
  comparison.onplay = () => audio.pause();
  $("voice-details-close").onclick = () => {
    detailsRequest++;
    view.hidden = true;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    $("voice-details-title").textContent = "";
    $("profiles-create").focus();
  };
  async function details(name) {
    const request = ++detailsRequest;
    const url = voices + encodeURIComponent(name), input = $("voice-confirm"), error = $("voice-details-error");
    $("voice-details-title").textContent = name;
    $("voice-data").textContent = input.value = error.textContent = "";
    $("voice-danger").open = false;
    $("voice-danger").hidden = audio.hidden = remove.disabled = pin.hidden = true;
    input.disabled = false;
    audio.pause();
    audio.removeAttribute("src");
    openVoices("voice-details");
    try {
      const {profile, revision, audio: available} = await api(url);
      if (request !== detailsRequest) return;
      $("voice-data").textContent = [profile.engine, profile.content_language, profile.source,
        tr("voice_speed") + " " + (profile.speed ?? 1), tr("voice_pitch") + " " + (profile.pitch ?? 0),
        profile.instruct].filter(Boolean).join(" · ");
      audio.hidden = pin.hidden = !available;
      if (available) audio.src = authedUrl(url + "/preview/reference.wav");
      pin.onclick = () => {
        comparison.pause();
        comparison.src = audio.src;
        pinnedName = name;
        $("voice-compare-name").textContent = name;
        $("voice-compare").hidden = false;
      };
      $("voice-danger").hidden = false;
      input.oninput = () => { remove.disabled = input.value !== name; };
      remove.onclick = async () => {
        remove.disabled = input.disabled = true;
        try {
          await api(url + "/delete", {method: "POST", body: {revision, confirm_name: input.value}});
          if (pinnedName === name) clearComparison();
          if (request === detailsRequest) $("voice-details-close").click();
          await loadProfiles();
        } catch (err) {
          if (request === detailsRequest) error.textContent = err.message;
        } finally {
          if (request === detailsRequest) {
            input.disabled = false;
            input.oninput();
          }
        }
      };
    } catch (err) {
      if (request === detailsRequest) error.textContent = err.message;
    }
  }
  return {open, update, localize, hide, detailButton: name => button("voice_details", () => details(name))};
};
