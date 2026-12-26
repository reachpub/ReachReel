/* ReachReel Studio frontend (zero external dependencies) */
(() => {
  "use strict";

  const I18N = {
    en: {
      auth_title: "Connect to ReachReel Studio",
      auth_desc: "Paste the session token printed by reachreel studio (or ~/.reachreel/token).",
      auth_connect: "Connect",
      btn_reveal: "Reveal",
      btn_undo: "Undo",
      btn_apply: "Apply & Render",
      btn_cancel: "Cancel",
      preview_final: "Final Output",
      preview_source: "Source Video",
      player_empty: "No video available yet. Run render or switch to Source Video.",
      live_sub_overlay: "Live Subtitle Preview",
      timeline_title: "Timeline",
      btn_split_cut: "Split at Playhead",
      btn_delete_cut: "Delete Clip",
      btn_reset_cuts: "Reset Cuts",
      track_ruler: "Time",
      track_cuts: "Video clips",
      track_scenes: "Analysis",
      track_narration: "Narration",
      timeline_hint: "Click analysis frames to seek. Split and delete apply to video clips.",
      tab_segment: "Segment",
      tab_subtitles: "Subtitles",
      tab_mix: "Mix & I/O",
      tab_qa: "QA & Logs",
      select_segment_hint: "Select a narration segment on the timeline to fine-tune it.",
      seg_enabled: "Enabled",
      seg_text: "Narration Text",
      seg_voice: "Voice Override",
      seg_speed: "Speed (0 = default)",
      seg_instruct: "Delivery Instruction (Qwen3)",
      seg_start: "Start Override (s)",
      seg_gain: "Gain (dB)",
      btn_save_segment: "Save Segment",
      btn_audition: "Audition",
      seg_audio_override: "Custom Segment Audio Override",
      btn_upload: "Upload",
      btn_clear: "Clear",
      sub_style_heading: "Global Subtitle Style",
      sub_size: "Font Size (px)",
      sub_preset: "Safe Area Preset",
      sub_render: "Render Look",
      sub_margin_v: "Bottom Margin (px)",
      sub_burn: "Burn Hard Subtitles",
      btn_save_style: "Save Style",
      sub_cues_heading: "Subtitle Cues (SRT)",
      btn_save_srt: "Save SRT",
      mix_heading: "Audio Mix & Ducking",
      btn_save_mix: "Save Mix and Output",
      cancel_requested: "Cancellation requested",
      cancel_idle: "No active job to cancel.",
      configured_setting: "Set by the active configuration.",
      invalid_setting_number: "Enter a valid number in the highlighted field.",
      import_heading: "Import edited files",
      import_kind: "Import Type",
      btn_dry_run: "Dry Run",
      btn_import: "Import",
      export_heading: "Export to External NLE",
      btn_export: "Export Bundle",
      qa_heading: "QA Gate",
      qa_pending: "No current report",
      no_changes: "No changes to save.",
      style_saved: "Saved subtitle style",
      mix_saved: "Saved mix settings",
      logs_heading: "Live Pipeline Logs",
      status_uptodate: "Up to date",
      status_pending: "Pending",
      status_running: "Running",
      status_queued: "Queued",
      stage_vlm: "Analysis",
      stage_script: "Script",
      stage_tts: "Voiceover",
      stage_subtitles: "Subtitles",
      stage_mix: "Mix",
      stage_render: "Render",
      stage_qa: "Video check",
      no_jobs: "No jobs found in output/",
    },
    "zh-CN": {
      auth_title: "连接到 ReachReel 微调台",
      auth_desc: "请粘贴 reachreel studio 输出的会话 Token（或查看 ~/.reachreel/token）。",
      auth_connect: "连接",
      btn_reveal: "在访达显示",
      btn_undo: "撤销",
      btn_apply: "应用并重跑",
      btn_cancel: "取消",
      preview_final: "成片预览",
      preview_source: "原片预览",
      player_empty: "暂无可播放视频，请先渲染或切换到原片预览。",
      live_sub_overlay: "实时字幕叠加",
      timeline_title: "时间轴",
      btn_split_cut: "在播放头切分",
      btn_delete_cut: "删除选中片段",
      btn_reset_cuts: "重置裁剪",
      track_ruler: "时间标尺",
      track_cuts: "视频片段",
      track_scenes: "画面分析",
      track_narration: "旁白段落",
      timeline_hint: "画面分析仅用于定位。切分和删除作用于视频片段。",
      tab_segment: "旁白段",
      tab_subtitles: "字幕",
      tab_mix: "混音与导入",
      tab_qa: "质检与日志",
      select_segment_hint: "请在左侧时间轴点击任意一段旁白进行微调。",
      seg_enabled: "启用该段",
      seg_text: "旁白文案",
      seg_voice: "单段音色覆盖",
      seg_speed: "语速（0 = 默认）",
      seg_instruct: "语气指令（Qwen3）",
      seg_start: "锁定入点（秒）",
      seg_gain: "单段增益（dB）",
      btn_save_segment: "保存该段",
      btn_audition: "试听该段",
      seg_audio_override: "替换为自定义音频（WAV/MP3）",
      btn_upload: "上传替换",
      btn_clear: "清除替换",
      sub_style_heading: "全局字幕样式",
      sub_size: "字号（像素）",
      sub_preset: "平台安全区预设",
      sub_render: "字幕外观",
      sub_margin_v: "底部边距（像素）",
      sub_burn: "烧录硬字幕",
      btn_save_style: "保存样式",
      sub_cues_heading: "字幕条目（SRT）",
      btn_save_srt: "保存 SRT",
      mix_heading: "混音与闪避",
      btn_save_mix: "保存混音和输出设置",
      cancel_requested: "已请求取消",
      cancel_idle: "没有可取消的任务。",
      configured_setting: "此项由当前配置指定。",
      invalid_setting_number: "请在当前选中的字段中输入有效数字。",
      import_heading: "导入编辑文件",
      import_kind: "导入类型",
      btn_dry_run: "预览校验",
      btn_import: "立即导入",
      export_heading: "导出到剪辑软件",
      btn_export: "导出素材包",
      qa_heading: "QA 质检闸门",
      qa_pending: "暂无有效报告",
      no_changes: "没有需要保存的更改。",
      style_saved: "已保存字幕样式",
      mix_saved: "已保存混音设置",
      logs_heading: "实时流水线日志",
      status_uptodate: "已是最新",
      status_pending: "待重跑",
      status_running: "执行中",
      status_queued: "排队中",
      stage_vlm: "画面分析",
      stage_script: "解说稿",
      stage_tts: "配音",
      stage_subtitles: "字幕",
      stage_mix: "混音",
      stage_render: "渲染",
      stage_qa: "视频检查",
      no_jobs: "工作目录中暂无任务",
    },
  };

  const state = {
    lang: "zh-CN",
    token: "",
    jobs: [],
    jobId: null,
    job: null,
    voices: null,
    previewMode: "final",
    selectedSegId: null,
    selectedCutIndex: null,
    pxPerSec: 18,
    timelineScale: null,
    eventSource: null,
    loadVersion: 0,
    eventSeq: 0,
    runId: null,
    stage: null,
    progress: null,
    focusScene: 0,
    analysisSelection: null,
    analysisSource: false,
    cuesDraft: [],
  };

  let projectTools, systemTools, taskCenter, desktop, aiStudio;
  const languagePreference = "reachreel.ui.language";
  const $ = (id) => document.getElementById(id);

  function tr(key) {
    return (I18N[state.lang] && I18N[state.lang][key]) || I18N.en[key] || key;
  }

  function applyI18n() {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (key) el.textContent = tr(key);
    });
    for (const id of ["timeline-more", "timeline-less"]) {
      $(id).ariaLabel = $(id).title = tr(id.replace("-", "_") + "_label");
    }
    for (const id of filePickers) renderFilePicker(id);
    $("project-search").placeholder = $("project-search").ariaLabel = tr("project_search");
    $("workspaces").ariaLabel = tr("workspace_nav");
    $("quick-batch").title = tr("folder_workspace");
    localizeComposer();
    $("refresh-btn").title = tr("refresh_projects");
    $("seg-instruct").placeholder = tr("segment_delivery");
    if ($("seg-voice").options?.length) $("seg-voice").options[0].textContent = tr("segment_default");
    $("chat-input").placeholder = tr("chat_example");
    $("chat-input").ariaLabel = tr("chat_title");
    $("batch-input").ariaLabel = $("batch-input").placeholder = tr("batch_ai_hint");
    taskCenter?.update();
    $("ui-language").value = state.lang;
    document.documentElement.lang = state.lang;
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  function formatTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const mins = Math.floor(s / 60);
    const rem = s - mins * 60;
    return `${String(mins).padStart(2, "0")}:${rem.toFixed(2).padStart(5, "0")}`;
  }

  function authedUrl(url) {
    if (!url) return "";
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}token=${encodeURIComponent(state.token)}&v=${Date.now()}`;
  }

  let requestOrder = 0, appliedOrder = 0;
  const responseOrder = new WeakMap();

  async function api(path, options = {}) {
    const order = ++requestOrder;
    const headers = {
      "X-ReachReel-Token": state.token,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    };
    const resp = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
    if (resp.status === 401) {
      openAuthModal("Invalid or expired session token.");
      throw new Error("Unauthorized");
    }
    const data = await resp.json();
    // An unsuccessful environment check still contains a usable report.
    const diagnostic = path.startsWith("/api/doctor?") && Array.isArray(data.checks);
    if (!resp.ok || (data.ok === false && !diagnostic)) {
      const msg = I18N[state.lang]?.[data.error?.code] || (data.error && data.error.message) || data.error || `HTTP ${resp.status}`;
      throw new Error(msg);
    }
    if (data && typeof data === "object") {
      const detail = data.job && typeof data.job === "object" ? data.job : data;
      responseOrder.set(detail, order);
    }
    return data;
  }

  function rememberToken(token) {
    try {
      sessionStorage.setItem("reachreel_token", token);
    } catch {
      // The current page can still use the token when storage is blocked.
    }
  }

  function readInitialToken() {
    const hash = window.location.hash || "";
    const match = hash.match(/token=([^&]+)/);
    if (match && match[1]) {
      const tok = decodeURIComponent(match[1]);
      rememberToken(tok);
      history.replaceState(null, "", window.location.pathname + window.location.search);
      return tok;
    }
    try {
      return sessionStorage.getItem("reachreel_token") || "";
    } catch {
      return "";
    }
  }

  function openAuthModal(errMsg = "") {
    $("auth-error").textContent = errMsg;
    $("auth-modal").classList.remove("hidden");
    $("auth-token-input").focus();
  }

  async function init() {
    state.token = readInitialToken();
    try {
      const health = await fetch("/api/health").then((r) => r.json());
      state.desktop = health.desktop === true;
      if (health.default_lang && I18N[health.default_lang]) {
        state.lang = health.default_lang;
      }
    } catch {
      // Ignore health error on startup.
    }
    try {
      const preferred = localStorage.getItem(languagePreference);
      if (preferred && Object.hasOwn(I18N, preferred)) state.lang = preferred;
    } catch {
      // Continue with the server default when browser storage is unavailable.
    }
    const preference = window.reachreelDesktop?.language;
    if (state.desktop && preference && Object.hasOwn(I18N, preference)) state.lang = preference;
    applyI18n();
    bindEvents();

    if (!state.token) {
      openAuthModal();
      return;
    }
    await bootstrap();
  }

  async function bootstrap() {
    try {
      const [voicesRes, jobsRes] = await Promise.all([
        api("/api/voices"),
        api("/api/jobs"),
      ]);
      $("auth-modal").classList.add("hidden");
      state.voices = voicesRes;
      populateVoiceSelect();
      state.jobs = jobsRes.jobs || [];
      if (jobsRes.import_options) {
        state.importOptions = jobsRes.import_options;
        for (const [lang, labels] of Object.entries(state.importOptions.translations)) {
          Object.assign(I18N[lang], labels);
        }
        $("video-file").accept = $("batch-files").accept = state.importOptions.extensions.join(",");
        loadProfiles();
        $("video-lang").disabled = Boolean(state.importOptions.fixed_language);
        if (state.desktop) $("asr-select").value = "none";
        applyI18n();
        renderImport();
      }
      renderJobSelector(jobsRes.pinned_job);
      taskCenter?.start();
      if (state.desktop && !desktop) {
        desktop = window.bindDesktop({$, tr, state, api, switchImport, closeVoices,
          closeSettings: () => systemTools?.close()});
        if (!state.jobs.length && !window.reachreelDesktop?.started) desktop.open();
      }
      if (!aiStudio && window.bindAiStudio) {
        aiStudio = window.bindAiStudio({
          state,
          api,
          authedUrl,
          showToast,
          loadJob,
          openBatch: () => {
            $("studio").dataset.aiShell = "off";
            aiStudio?.sync();
            $("quick-batch")?.click();
          },
          openCatalog: () => {
            $("studio").dataset.aiShell = "off";
            aiStudio?.sync();
            $("catalog-open")?.click();
          },
        });
      }
      aiStudio?.sync();
      // Keep explicit project links and live work visible. Let idle desktop sessions start fresh.
      const active = state.jobs.find(job => ["running", "queued"].includes(job.runtime_state));
      if (state.jobs.length && (jobsRes.pinned_job || active || $("studio").dataset.mode === "pro"
          || !jobsRes.import_options)) {
        const preferred =
          jobsRes.pinned_job && state.jobs.some((j) => j.id === jobsRes.pinned_job)
            ? jobsRes.pinned_job
            : active?.id || state.jobs[0].id;
        await loadJob(preferred);
        showView("project");
      }
    } catch (err) {
      if (String(err.message) !== "Unauthorized") {
        showToast(err.message);
      }
    }
  }

  function populateVoiceSelect() {
    const sel = $("seg-voice");
    sel.innerHTML = "";
    const defOpt = document.createElement("option");
    defOpt.value = "default";
    defOpt.textContent = tr("segment_default");
    sel.appendChild(defOpt);
    if (!state.voices || !state.voices.voices) return;
    for (const [engine, groups] of Object.entries(state.voices.voices)) {
      const og = document.createElement("optgroup");
      og.label = engine.toUpperCase();
      for (const [langTag, names] of Object.entries(groups)) {
        for (const name of names) {
          const opt = document.createElement("option");
          opt.value = name;
          const meta = (state.voices.details && state.voices.details[name]) || {};
          opt.textContent = `${name} (${langTag}${meta.tone ? " · " + meta.tone : ""})`;
          og.appendChild(opt);
        }
      }
      sel.appendChild(og);
    }
  }

  function showSidebar(open) {
    $("desk").dataset.sidebar = open ? "open" : "closed";
    $("library-toggle").setAttribute?.("aria-expanded", String(open && $("desk").dataset.panel === "library"));
  }

  function selectPanel(tools) {
    const production = tools === "production";
    if (!production) projectTools?.hide();
    $("desk").dataset.panel = production ? "production" : tools ? "tools" : "library";
    $("show-production").setAttribute?.("aria-pressed", String(production));
    $("tools-open").setAttribute?.("aria-expanded", String(production));
    showSidebar(!!tools || $("desk").dataset.sidebar === "open");
    $("show-library").setAttribute?.("aria-pressed", String(!tools));
    $("show-tools").setAttribute?.("aria-pressed", String(tools === true));
    if (!tools) $("project-caption").hidden = true;
  }

  function jobStatus(card) {
    if (card.queue?.canceling && card.runtime_state !== "idle") return "task_canceling";
    if (card.runtime_state === "queued") return "queued";
    if (card.runtime_state === "running") return "working";
    if (["failed", "canceled", "interrupted"].includes(card.task?.outcome)) return card.task.outcome === "interrupted" ? "task_interrupted" : card.task.outcome;
    const status = card.status || card;
    if (!status.qa?.stale && status.qa?.status === "fail") return "qa_fail";
    if (card.edit_only && !card.has_final && card.video?.exists) return "cat_edit_ready";
    if (status.complete) return "ready";
    if (status.narration_status && !status.pending_stages?.includes("script")) return "task_silent";
    if (status.pending_stages?.[0] === "script" && !card.has_final) return "analyzed";
    return status.pending_stages?.[0] === "tts" && !card.has_final ? "review_ready" : "needs_attention";
  }

  async function openProject(id) {
    if (!id || importing) return;
    if (id !== state.jobId) {
      if (!mayLeave()) return;
      try {
        await loadJob(id);
      } catch (error) {
        showToast(error.message);
        return;
      }
    }
    if (id === state.jobId) {
      closeVoices();
      systemTools?.close();
      selectPanel(false);
      showView("project");
    }
  }

  function renderLibrary() {
    const list = $("job-list");
    const filter = ($("project-search").value || "").trim().toLowerCase();
    const visible = state.jobs.filter(card => !filter || [card.id, card.video?.path?.split("/").pop(), tr(jobStatus(card))]
      .some(label => label?.toLowerCase().includes(filter)));
    $("project-search").hidden = !state.jobs.length;
    $("no-projects").hidden = !!visible.length;
    $("no-projects").textContent = tr(filter ? "no_matches" : "empty_projects");
    const previousScroll = list.scrollTop;
    list.textContent = "";
    for (const card of visible) {
      const active = state.jobId === card.id && $("studio").dataset.view !== "start";
      const job = active ? state.job : card;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "project-item";
      button.disabled = importing;
      button.setAttribute?.("aria-current", String(active));
      button.addEventListener("click", () => openProject(card.id));
      const thumb = card.thumbnail || job?.scenes?.[0]?.frame_urls?.[0];
      if (thumb) {
        const image = document.createElement("img");
        image.loading = "lazy";
        image.alt = "";
        image.src = authedUrl(thumb);
        button.appendChild(image);
      }
      const title = document.createElement("strong");
      title.textContent = job?.video?.path?.split("/").pop() || card.id;
      button.title = title.textContent + " · " + card.id;
      const info = document.createElement("span");
      info.textContent = tr(jobStatus(job || card)) + " · " + card.id.slice(-5);
      button.appendChild(title);
      button.appendChild(info);
      list.appendChild(button);
    }
    list.scrollTop = previousScroll;
  }

  function renderScript() {
    const lines = $("project-script");
    const segments = state.job?.segments || [];
    $("desk").dataset.script = segments.length || state.job?.subtitles?.length ? "ready" : "empty";
    lines.hidden = !segments.length;
    const scroll = lines.scrollLeft;
    lines.textContent = "";
    const frames = new Map((state.job?.scenes || []).map(sc => [sc.id, sc.frame_urls?.[0]]));
    for (const seg of segments) {
      const button = document.createElement("button");
      button.className = "script-line";
      button.type = "button";
      button.setAttribute?.("aria-pressed", String(state.selectedSegId === seg.id));
      const start = seg.start_override ?? seg.start ?? 0;
      const frame = frames.get(seg.scene_ids?.[0]);
      if (frame) {
        const image = document.createElement("img");
        image.src = authedUrl(frame);
        image.loading = "lazy";
        image.alt = "";
        button.appendChild(image);
      }
      const time = document.createElement("span");
      time.textContent = "#" + seg.id + "  ·  " + formatTime(start)
        + (seg.enabled === false ? " · " + tr("disabled_line") : "");
      const text = document.createElement("div");
      text.textContent = seg.text;
      button.appendChild(time);
      button.appendChild(text);
      button.addEventListener("click", () => {
        if (state.selectedSegId !== seg.id) {
          if (savedForms.segment !== formValues(segmentFields) && !window.confirm(tr("discard"))) return;
          state.selectedSegId = seg.id;
          renderSegmentInspector();
          $("ask-line").disabled = seg.enabled === false || !!seg.audio_override;
          for (const item of lines.children) item.setAttribute("aria-pressed", String(item === button));
        }
        seekVideo(start);
        if (state.job.runtime_state === "idle") showAdjustment("segment");
      });
      lines.appendChild(button);
    }
    lines.scrollLeft = scroll;
  }

  function bindWorkspace() {
    $("import-media").addEventListener("click", () => $("video-file").click());
    $("import-edits").addEventListener("click", () => openEditImport());
    $("library-toggle").addEventListener("click", () => {
      closeVoices();
      systemTools?.close();
      const open = $("desk").dataset.sidebar !== "open" || $("desk").dataset.panel !== "library"
        || $("studio").dataset.mode === "pro" || (batchMode && $("studio").dataset.view === "start");
      if (open) selectPanel(false);
      showSidebar(open);
      if (open && !$("project-search").hidden) $("project-search").focus?.();
    });
    $("project-search").addEventListener("input", renderLibrary);
    $("show-library").addEventListener("click", () => selectPanel(false));
    $("show-tools").addEventListener("click", () => selectPanel(true));
    $("pick-single").addEventListener("click", () => $("video-file").click());
    $("ask-line").addEventListener("click", () => {
      const input = $("chat-input");
      const prefix = tr("line_prompt").replace("{id}", state.selectedSegId);
      const draft = input.value.startsWith(chat.linePrefix) ? input.value.slice(chat.linePrefix.length) : input.value;
      chat.linePrefix = prefix;
      input.value = prefix + " " + draft.trim();
      input.focus();
    });
    document.querySelectorAll("#brief-prompts button").forEach(button => {
      button.addEventListener("click", () => {
        if (importing) return;
        const brief = $("video-brief");
        brief.value = [brief.value.trim(), button.textContent].filter(Boolean).join(" ").slice(0, 500);
        brief.focus();
      });
    });
  }

  function renderJobSelector(pinned) {
    renderLibrary();
    const sel = $("job-select");
    sel.innerHTML = "";
    sel.hidden = !state.jobs.length;
    if (!state.jobs.length) {
      const opt = document.createElement("option");
      opt.textContent = tr("no_jobs");
      sel.appendChild(opt);
      return;
    }
    for (const job of state.jobs) {
      const opt = document.createElement("option");
      opt.value = job.id;
      const name = job.video?.path?.split("/").pop();
      const label = name && job.id.startsWith("studio-") ? name + " · " + job.id.slice(-5) : job.id;
      opt.textContent = label + (job.id === pinned ? " ★" : "");
      sel.appendChild(opt);
    }
  }

  const styleFields = {
    subtitle_max_chars: "set-subtitle_max_chars",
    subtitle_outline: "set-subtitle_outline",
    subtitle_box_padding: "set-subtitle_box_padding",
    subtitle_margin_left: "set-subtitle_margin_left",
    subtitle_margin_right: "set-subtitle_margin_right",
    subtitle_size: "set-sub-size", subtitle_preset: "set-sub-preset", subtitle_render: "set-sub-render",
    subtitle_margin_v: "set-sub-margin-v", burn_subtitles: "set-burn-sub",
  };
  const mixFields = {
    ambient_duck_db: "set-ambient_duck_db",
    bgm_fade_seconds: "set-bgm_fade_seconds",
    output_height: "set-output_height",
    output_fps: "set-output_fps",
    quality: "set-quality",
    bgm_volume: "set-bgm-vol", bgm_duck_db: "set-bgm-duck", ambient_volume: "set-amb-vol", loudness: "set-lufs",
  };
  const segmentFields = ["seg-enabled", "seg-text", "seg-voice", "seg-speed", "seg-instruct", "seg-start", "seg-gain"];
  const formValues = ids => JSON.stringify(ids.map(id => [$(id).value, $(id).checked]));
  const savedForms = {};

  async function loadJob(jobId, {
    keepSelection = false, automatic = false, saved = {}, keepStream = false, signal,
  } = {}) {
    if (automatic && jobId !== state.jobId) return;
    const version = automatic ? state.loadVersion : ++state.loadVersion;
    const requestedSeq = state.eventSeq;
    // Keep the selector and stream bound to the visible editor until the new job loads.
    $("job-select").value = state.jobId || "";
    const detail = await api("/api/jobs/" + encodeURIComponent(jobId), {signal});
    const streamChanged = detail.event_stream_id !== state.job?.event_stream_id;
    if (version !== state.loadVersion || detail.id !== jobId || (automatic && state.jobId !== jobId)) return;
    const switching = jobId !== state.jobId;
    if (switching) {
      switchConversation(jobId);
      scriptOpen = null;
      clearEditFile();
      clearNarration();
      $("export-status").textContent = "";
      selectPanel(false);
      state.jobId = jobId;
      $("job-select").value = jobId;
    }
    if (setJobDetail(detail, {
      keepSelection: keepSelection && !switching, automatic, fromLoad: true, saved,
      authoritative: switching || requestedSeq === state.eventSeq,
    }) && (!keepStream || streamChanged || !state.eventSource)) connectEvents(jobId);
  }

  function setJobDetail(detail, {
    keepSelection = true, automatic = false, authoritative = false, fromLoad = false, saved = {},
  } = {}) {
    if (detail.id !== state.jobId) return false;
    const order = responseOrder.get(detail);
    if (state.job?.id === detail.id && order < appliedOrder) {
      // Crossed writes can also commit out of order. Reconcile against disk.
      if (!fromLoad) loadJob(detail.id, { keepSelection: true, automatic: true, saved })
        .catch(error => showToast(error.message));
      return false;
    }
    appliedOrder = order;
    const events = (detail.events ??= []);
    const seq = events.at(-1)?.seq || 0;
    if (!authoritative && state.job?.id === detail.id && seq < state.eventSeq) {
      // Live events can overtake an HTTP refresh.
      detail.events = state.job.events;
      detail.runtime_state = state.job.runtime_state;
      detail.active_run_id = state.job.active_run_id;
      detail.event_stream_id = state.job.event_stream_id;
    } else {
      state.eventSeq = seq;
      state.runId = null;
      state.stage = null;
      state.progress = null;
      state.focusScene = 0;
      if (detail.runtime_state === "running" || detail.runtime_state === "queued") {
        // The bounded history may start in the middle of a stage.
        state.runId = detail.active_run_id ?? events[0]?.run_id;
        const current = events.filter(event => event.run_id === state.runId);
        if ("active_stage" in detail) {
          // A busy journal can miss stage_start even when later counters are durable.
          state.stage = detail.active_stage;
          for (const event of current) {
            if (event.type === "progress" || event.type === "scene_focus") updateRun(event);
            else if (event.type === "stage_end" || event.type === "stage_start") {
              state.progress = null;
              state.focusScene = 0;
            }
          }
        } else {
          state.stage = current[0]?.stage;
          for (const event of current) updateRun(event);
        }
      }
    }
    const preserve = (automatic || !fromLoad) && state.job?.id === detail.id;
    const submitted = saved.segmentId === state.selectedSegId ? saved.segment : undefined;
    const segmentDirty = preserve && (submitted ?? savedForms.segment) !== formValues(segmentFields);
    if (state.job?.id !== detail.id || state.job?.active_run_id !== detail.active_run_id) resetAnalysisPreview();
    state.job = detail;
    const card = state.jobs.find(item => item.id === detail.id);
    if (card) Object.assign(card, {
      edit_only: detail.edit_only, queue: detail.queue, task: detail.task, active_run_id: detail.active_run_id, active_stage: detail.active_stage, runtime_state: detail.runtime_state, video: detail.video, has_final: detail.has_final,
      narration_status: detail.status?.narration_status, pending_stages: detail.status?.pending_stages, complete: detail.status?.complete, qa: detail.status?.qa,
      thumbnail: detail.scenes?.[0]?.frame_urls?.[0] || card.thumbnail,
    });
    if (!keepSelection) {
      state.selectedSegId = detail.segments && detail.segments.length ? detail.segments[0].id : null;
      state.selectedCutIndex = null;
    } else if (
      !segmentDirty &&
      !(detail.segments || []).some((s) => s.id === state.selectedSegId)
    ) {
      state.selectedSegId = detail.segments && detail.segments.length ? detail.segments[0].id : null;
    }

    renderLibrary();
    taskCenter?.update();
    renderScript();
    renderStatusPills();
    renderPlayer();
    renderTimeline();
    if (!segmentDirty) renderSegmentInspector();
    if (!preserve || (saved.cues ?? savedForms.cues) === JSON.stringify(state.cuesDraft)) {
      state.cuesDraft = (detail.subtitles || []).map(c => ({ ...c }));
      savedForms.cues = JSON.stringify(state.cuesDraft);
      renderCues();
    }
    refreshSettings(detail, preserve, saved.settings);
    updateSubtitleOverlay();
    renderQAInspector();
    renderLogs(detail.events);
    projectTools?.update(detail.runtime_state !== "idle", true);
    if (authoritative && fromLoad && chat.queued && detail.runtime_state === "idle") {
      const pending = chat.queued;
      const task = detail.task;
      cancelQueuedChat();
      if (task?.outcome === "done" && task.run_id === pending.run && pending.job === detail.id
          && $("chat-input").value === pending.message && $("studio").dataset.view !== "start") {
        $("chat-form").requestSubmit();
      }
    }
    return true;
  }

  function effectiveDuration() {
    if (!state.job) return 10;
    if (state.job.cuts && state.job.cuts.edited_duration > 0) {
      return state.job.cuts.edited_duration;
    }
    return Number((state.job.video && state.job.video.duration) || 10);
  }

  function renderStatusPills() {
    const job = state.job;
    if (!job) return;
    const pending = (job.status && job.status.pending_stages) || [];
    const pill = $("dirty-pill");
    if (pending.length === 0) {
      pill.textContent = tr("status_uptodate");
      pill.className = "pill ok";
    } else {
      pill.textContent = `${tr("status_pending")}: ${pending.join(" → ")}`;
      pill.className = "pill stale";
    }

    const running = job.runtime_state === "running" || job.runtime_state === "queued";
    const status = job.runtime_state === "queued" ? tr("status_queued") : tr("status_running");
    const stage = state.stage ? tr(["cuts", "cut_evidence", "cut_apply", "post", "licenses", "translate"].includes(state.stage)
      ? "step_" + state.stage : "stage_" + state.stage) : status;
    const progress = state.progress;
    $("runtime-pill").textContent = progress
      ? `${stage} · ${progress.done}${progress.total == null ? "" : " / " + progress.total}`
      : stage;
    $("runtime-pill").className = running ? "pill running" : "pill hidden";
    $("apply-btn").classList.toggle("hidden", running);
    $("cancel-btn").classList.toggle("hidden", !running);

    const hCount = Number(job.history_count || 0);
    $("undo-count").textContent = String(hCount);
    $("undo-btn").disabled = hCount <= 0 || running;
    aiStudio?.sync();
    if ($("studio").dataset.view !== "start") renderProject(running);
  }

  function renderPlayer() {
    const job = state.job;
    if (!job) return;
    const video = $("video-player");
    // Keep the previous render playable in the editor if the source is offline.
    const wantFinal = job.has_final && (state.previewMode === "final" || !job.has_source);
    const url = wantFinal ? job.final_url : job.source_url;
    $("mode-source-btn").disabled = !job.has_source;
    $("mode-final-btn").classList.toggle("active", !!wantFinal);
    $("mode-source-btn").classList.toggle("active", !wantFinal);

    const v = job.video || {};
    const cutsTxt = job.cuts ? ` · Cut ${job.cuts.edited_duration}s (${job.cuts.clips.length} clips)` : "";
    $("video-meta").textContent = `${v.width || "?"}x${v.height || "?"} · ${v.fps || "?"}fps · ${v.duration || 0}s${cutsTxt}`;

    if (!url) {
      video.dataset.baseUrl = "";
      video.removeAttribute("src");
      video.load();
      $("player-empty").classList.remove("hidden");
      return;
    }
    $("player-empty").classList.add("hidden");
    const nextSrc = authedUrl(url);
    const prevTime = video.dataset.job === job.id ? video.currentTime || 0 : 0;
    video.dataset.job = job.id;
    const curBase = (video.dataset.baseUrl || "");
    const revision = wantFinal ? job.final_revision || "" : "";
    if (curBase !== url || video.dataset.revision !== revision || video.dataset.forceReload === "1") {
      video.dataset.revision = revision;
      video.dataset.baseUrl = url;
      video.dataset.forceReload = "0";
      video.src = nextSrc;
      video.addEventListener(
        "loadedmetadata",
        () => {
          if (prevTime > 0 && prevTime < video.duration) video.currentTime = prevTime;
          updateTimecode();
        },
        { once: true }
      );
    }
    updateSubtitleOverlay();
  }

  function updateTimecode() {
    const video = $("video-player");
    const cur = video.currentTime || 0;
    const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : effectiveDuration();
    $("timecode").textContent = `${formatTime(cur)} / ${formatTime(dur)}`;
    $("playhead").style.left = `${96 + cur * state.pxPerSec}px`;
    updateSubtitleOverlay();
  }

  function showAdjustment(tab) {
    selectPanel(true);
    document.querySelector('.tab-btn[data-tab="' + tab + '"]')?.click();
  }

  function openCaption() {
    if (!state.job || state.job.runtime_state !== "idle") return;
    showAdjustment("subtitles");
    const time = activeVideo().currentTime || 0;
    const index = state.cuesDraft.findIndex(cue => time >= cue.start && time < cue.end);
    const card = $("cues-list").children?.[Math.max(0, index)];
    card?.scrollIntoView({block:"nearest"});
    if (index >= 0) card?.querySelector(".cue-text").focus({preventScroll:true});
    else $("set-sub-size").focus?.();
    updateSubtitleOverlay();
  }

  function updateSubtitleOverlay() {
    const ai = $("studio").dataset.view === "project";
    const overlay = $(ai ? "project-caption" : "subtitle-overlay");
    const editing = $("desk").dataset.panel === "tools" && $("tab-subtitles").classList.contains?.("active");
    const enabled = state.job && (ai ? editing || (!state.job.has_final && state.job.runtime_state === "idle")
      : $("overlay-toggle").checked);
    const time = activeVideo().currentTime || 0;
    let cue = enabled && state.cuesDraft.find(c => time >= c.start && time < c.end);
    if (!cue && enabled && editing && state.cuesDraft.length) cue = state.cuesDraft[0];
    overlay.hidden = !cue;
    if (!cue) return;
    const settings = state.job.settings || {};
    const renderMode = $("set-sub-render").value || settings.subtitle_render || "outline";
    overlay.className = "subtitle-overlay style-" + renderMode;
    const size = Number($("set-sub-size").value) || settings.subtitle_size || 48;
    const scale = activeVideo().clientHeight / (settings.output_height || state.job.video?.height || 1080);
    overlay.style.fontSize = Math.max(12, Math.round(size * (scale || 0.42))) + "px";
    const marginV = Number($("set-sub-margin-v").value);
    if (Number.isFinite(marginV)) {
      overlay.style.bottom = Math.max(8, Math.round(marginV * (scale || 0.35))) + "px";
    }
    if (overlay.textContent === cue.text) return;
    const span = document.createElement("span");
    span.textContent = cue.text;
    overlay.innerHTML = "";
    overlay.appendChild(span);
  }

  function renderTimeline() {
    const job = state.job;
    if (!job) return;
    if (state.timelineJob !== job.id) {
      state.timelineJob = job.id;
      state.timelineScale = null;
      $("timeline-scroll").scrollLeft = 0;
    }
    const dur = Math.max(0.01, effectiveDuration());
    const containerW = Math.max(100, $("timeline-scroll").clientWidth - 108);
    const fit = Math.min(60, containerW / dur);
    state.pxPerSec = Math.max(fit, state.timelineScale ?? fit);
    if (state.pxPerSec === fit) state.timelineScale = null;
    $("timeline-less").disabled = state.pxPerSec <= fit;
    $("timeline-more").disabled = state.pxPerSec >= 240;
    $("timeline-fit").disabled = state.pxPerSec === fit;
    $("playhead").style.left = `${96 + (activeVideo().currentTime || 0) * state.pxPerSec}px`;
    const laneWidth = Math.ceil(dur * state.pxPerSec + 10);

    ["ruler-track", "cuts-track", "scenes-track", "segments-track"].forEach((id) => {
      $(id).style.width = `${laneWidth}px`;
      $(id).innerHTML = "";
    });

    // 1. Ruler ticks
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
      .find(seconds => seconds * state.pxPerSec >= 64) || Math.ceil(64 / state.pxPerSec);
    const ruler = $("ruler-track");
    for (let t = 0; t <= dur; t += step) {
      const tick = document.createElement("div");
      tick.className = "ruler-tick";
      tick.style.left = `${t * state.pxPerSec}px`;
      tick.textContent = t < 60 ? `${t}s` : formatTime(t).split(".")[0];
      ruler.appendChild(tick);
    }

    // 2. Video Cuts track
    const cutsLane = $("cuts-track");
    const srcDur = Number((job.video && job.video.duration) || dur);
    const clips = job.cuts && job.cuts.clips ? job.cuts.clips : [{ id: 1, start: 0, end: srcDur, label: "full" }];
    let cursor = 0;
    clips.forEach((clip, idx) => {
      const clipDur = clip.end - clip.start;
      const el = document.createElement("div");
      el.className = "cut-block" + (state.selectedCutIndex === idx ? " selected" : "");
      el.style.left = `${cursor * state.pxPerSec}px`;
      el.style.width = `${Math.max(1, clipDur * state.pxPerSec - 2)}px`;
      el.textContent = `#${idx + 1} [${clip.start.toFixed(1)}-${clip.end.toFixed(1)}s]`;
      el.title = `${formatTime(clip.start)} – ${formatTime(clip.end)}`;
      const seekAt = cursor;
      el.addEventListener("click", () => {
        state.selectedCutIndex = idx;
        $("delete-cut-btn").disabled = clips.length <= 1;
        seekVideo(seekAt);
        renderTimeline();
      });
      cutsLane.appendChild(el);
      cursor += clipDur;
    });
    $("delete-cut-btn").disabled = state.selectedCutIndex === null || clips.length <= 1;

    // 3. Scenes strip
    const scenesLane = $("scenes-track");
    for (const sc of job.scenes || []) {
      const scDur = sc.end - sc.start;
      const el = document.createElement("div");
      el.className = "scene-block";
      el.style.left = `${sc.start * state.pxPerSec}px`;
      el.style.width = `${Math.max(1, scDur * state.pxPerSec - 2)}px`;
      if (sc.frame_urls && sc.frame_urls.length) {
        const img = document.createElement("img");
        img.src = authedUrl(sc.frame_urls[0]);
        img.loading = "lazy";
        el.appendChild(img);
      }
      const cap = document.createElement("span");
      cap.className = "scene-cap";
      cap.textContent = `${sc.id} · ${sc.summary || ""}`;
      el.title = `${formatTime(sc.start)} – ${formatTime(sc.end)} · ${sc.summary || ""}`;
      el.appendChild(cap);
      el.addEventListener("click", () => seekVideo(sc.start));
      scenesLane.appendChild(el);
    }

    // 4. Draggable Narration Segments track
    const segsLane = $("segments-track");
    for (const seg of job.segments || []) {
      const start = seg.start_override !== null && seg.start_override !== undefined ? seg.start_override : (seg.start || 0);
      const segDur = Math.max(0.6, seg.duration || Math.max(1.2, (seg.text || "").length / 4.2));
      const el = document.createElement("div");
      el.className =
        "seg-block" +
        (seg.id === state.selectedSegId ? " selected" : "") +
        (seg.start_override !== null && seg.start_override !== undefined ? " locked" : "") +
        (!seg.enabled ? " disabled" : "");
      el.style.left = `${start * state.pxPerSec}px`;
      el.style.width = `${Math.max(1, segDur * state.pxPerSec)}px`;

      const badges = [];
      if (seg.start_override !== null && seg.start_override !== undefined) badges.push("🔒");
      if (seg.audio_override) badges.push("🎙");
      if (Math.abs(seg.gain_db || 0) > 0.05) badges.push(`${seg.gain_db > 0 ? "+" : ""}${seg.gain_db}dB`);

      el.innerHTML = `<div class="seg-top"><span>#${seg.id} ${start.toFixed(1)}s</span><span>${badges.join(" ")}</span></div><div class="seg-preview"></div>`;
      el.querySelector(".seg-preview").textContent = seg.text || "";

      attachSegmentDrag(el, seg, start);
      segsLane.appendChild(el);
    }

    updateTimecode();
  }

  function attachSegmentDrag(el, seg, initialStart) {
    const jobId = state.jobId;
    let dragging = false;
    let moved = false;
    let startX = 0;
    let newStart = initialStart;

    el.addEventListener("pointerdown", (e) => {
      dragging = true;
      moved = false;
      startX = e.clientX;
      newStart = initialStart;
      el.setPointerCapture(e.pointerId);
    });

    el.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      if (Math.abs(dx) > 4) moved = true;
      if (!moved) return;
      newStart = Math.max(0, Math.round((initialStart + dx / state.pxPerSec) * 20) / 20);
      el.style.left = `${newStart * state.pxPerSec}px`;
      el.querySelector(".seg-top span").textContent = `#${seg.id} ${newStart.toFixed(2)}s`;
    });

    el.addEventListener("pointerup", async (e) => {
      if (!dragging) return;
      dragging = false;
      el.releasePointerCapture(e.pointerId);
      if (jobId !== state.jobId) return;
      const dirty = savedForms.segment !== formValues(segmentFields);
      if (!moved) {
        if (state.selectedSegId !== seg.id) {
          if (dirty && !window.confirm(tr("discard"))) return;
          state.selectedSegId = seg.id;
          renderScript();
          renderTimeline();
          renderSegmentInspector();
          $("ask-line").disabled = seg.enabled === false || !!seg.audio_override;
        }
        seekVideo(initialStart);
        if (state.job.runtime_state === "idle") showAdjustment("segment");
        return;
      }
      const previousStart = $("seg-start").value;
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/segments/${seg.id}`, {
          method: "PATCH",
          body: { start_override: newStart },
        });
        if (jobId !== state.jobId) return;
        if (state.selectedSegId === seg.id && $("seg-start").value === previousStart &&
            savedForms.segment !== formValues(segmentFields) && responseOrder.get(res.job) >= appliedOrder) {
          $("seg-start").value = String(newStart);
        }
        setJobDetail(res.job, { keepSelection: true });
        showToast(`Segment #${seg.id} -> ${newStart.toFixed(2)}s`);
      } catch (err) {
        showToast(err.message);
        renderTimeline();
      }
    });
  }

  function activeVideo() {
    return $($("studio").dataset.view === "project" ? "project-video" : "video-player");
  }

  let pendingSeek = null;
  function playbackPosition() {
    const video = activeVideo();
    return pendingSeek?.video === video && pendingSeek.src === video.src && pendingSeek.job === state.jobId
      ? pendingSeek.time : video.currentTime || 0;
  }

  function seekVideo(sec) {
    const video = activeVideo();
    const request = {video, src:video.src, time:sec, job:state.jobId};
    pendingSeek = request;
    const apply = () => {
      if (request !== pendingSeek) return;
      pendingSeek = null;
      if (video !== activeVideo() || request.src !== video.src || request.job !== state.jobId) return;
      video.currentTime = Math.max(0, Math.min(video.duration || sec, sec));
      updateTimecode();
    };
    if (video.readyState >= 1) apply();
    else if (request.src) video.addEventListener("loadedmetadata", apply, { once: true });
    else pendingSeek = null;
  }

  function renderSegmentInspector() {
    if (savedForms.jobId !== state.jobId || savedForms.segmentId !== state.selectedSegId) {
      $("seg-audio-file").value = "";
      renderFilePicker("seg-audio-file");
      $("seg-audio-player").pause?.();
      $("seg-audio-player").removeAttribute("src");
    }
    savedForms.jobId = state.jobId;
    savedForms.segmentId = state.selectedSegId;
    const seg =
      state.job && (state.job.segments || []).find((s) => s.id === state.selectedSegId);
    if (!seg) {
      $("segment-empty").classList.remove("hidden");
      $("segment-editor").classList.add("hidden");
      savedForms.segment = formValues(segmentFields);
      return;
    }
    $("segment-empty").classList.add("hidden");
    $("segment-editor").classList.remove("hidden");

    $("seg-heading").textContent = tr("segment_title") + " #" + seg.id;
    $("seg-enabled").checked = seg.enabled !== false;
    $("seg-text").value = seg.text || "";
    $("seg-voice").value = seg.voice || "default";
    $("seg-speed").value = seg.speed || 0;
    $("seg-instruct").value = seg.instruct || "";
    $("seg-start").value =
      seg.start_override !== null && seg.start_override !== undefined
        ? String(seg.start_override)
        : "";
    const gain = Number(seg.gain_db || 0);
    $("seg-gain").value = String(gain);
    savedForms.segment = formValues(segmentFields);
    $("seg-gain-val").textContent = `${gain >= 0 ? "+" : ""}${gain.toFixed(1)}`;
    $("seg-override-status").textContent = seg.audio_override || tr("segment_audio_none");

    const box = $("seg-audio-box");
    const player = $("seg-audio-player");
    if (seg.audio_url) {
      box.classList.remove("hidden");
      player.src = authedUrl(seg.audio_url);
    } else {
      box.classList.add("hidden");
      player.removeAttribute("src");
    }
  }

  const settingFields = { ...styleFields, ...mixFields };
  const fieldValue = key => key === "burn_subtitles"
    ? $(settingFields[key]).checked : String($(settingFields[key]).value);
  const baseline = new Map();

  function refreshSettings(detail, preserve, submitted = {}) {
    const drafts = new Map();
    for (const key of Object.keys(settingFields)) {
      const value = fieldValue(key);
      if (preserve && baseline.has(key) && value !== (submitted[key] ?? baseline.get(key).display)) {
        drafts.set(key, value);
      }
    }
    renderSubtitlesInspector();
    renderMixInspector();
    $("set-subtitle_max_chars").value = detail.settings?.subtitle_max_chars ?? 0;
    $("set-subtitle_outline").value = detail.settings?.subtitle_outline ?? 0;
    $("set-subtitle_box_padding").value = detail.settings?.subtitle_box_padding ?? 0;
    $("set-subtitle_margin_left").value = detail.settings?.subtitle_margin_left ?? 50;
    $("set-subtitle_margin_right").value = detail.settings?.subtitle_margin_right ?? 50;
    $("set-ambient_duck_db").value = detail.settings?.ambient_duck_db ?? -10;
    $("set-bgm_fade_seconds").value = detail.settings?.bgm_fade_seconds ?? 2;
    $("set-output_height").value = detail.settings?.output_height ?? 0;
    $("set-output_fps").value = detail.settings?.output_fps ?? 0;
    $("set-quality").value = detail.settings?.quality ?? "high";
    for (const [key, id] of Object.entries(settingFields)) {
      const control = $(id);
      control.disabled = (detail.configured_settings || []).includes(key);
      control.title = control.disabled ? tr("configured_setting") : "";
      const display = fieldValue(key);
      if (!control.disabled && drafts.has(key) && drafts.get(key) !== display) {
        // Keep the original value for conflict detection until this field is saved.
        control[key === "burn_subtitles" ? "checked" : "value"] = drafts.get(key);
        if (!(key in submitted)) continue;
      }
      baseline.set(key, { display, original: detail.settings?.[key] ?? null });
    }
  }

  async function saveSettings(fields) {
    const patch = {}, expected = {}, settings = {};
    for (const [key, id] of Object.entries(fields)) {
      if ($(id).disabled || fieldValue(key) === baseline.get(key).display) continue;
      expected[key] = baseline.get(key).original;
      settings[key] = fieldValue(key);
      if (key === "burn_subtitles") patch[key] = $(id).checked;
      else if (["subtitle_render", "subtitle_preset", "quality"].includes(key)) patch[key] = $(id).value;
      else patch[key] = settingNumber(id, [
        "subtitle_size", "subtitle_margin_v", "subtitle_margin_left", "subtitle_margin_right",
        "subtitle_max_chars", "output_height",
      ].includes(key));
    }
    if (!Object.keys(patch).length) {
      showToast(tr("no_changes"));
      return false;
    }
    const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/settings`, {
      method: "PUT", body: { ...patch, _expected: expected },
    });
    setJobDetail(res.job, { saved: { settings } });
    return true;
  }

  function settingNumber(id, integer = false) {
    const input = $(id);
    const value = input.valueAsNumber;
    if (!Number.isFinite(value) || (integer && !Number.isInteger(value))) {
      input.focus();
      throw new Error(tr("invalid_setting_number"));
    }
    return value;
  }

  function renderSubtitlesInspector() {
    const s = (state.job && state.job.settings) || {};
    $("set-sub-size").value = s.subtitle_size || 48;
    $("set-sub-preset").value = s.subtitle_preset || "";
    $("set-sub-render").value = s.subtitle_render || "outline";
    $("set-sub-margin-v").value = s.subtitle_margin_v ?? 36;
    $("set-burn-sub").checked = s.burn_subtitles !== false;
    updateLiveSubtitlePreview();
  }

  const WB_STYLE_PRESETS = [
    {
      id: "travel_vlog",
      zh: "轻松 Vlog",
      en: "Casual Vlog",
      descZh: "温暖自然 · 白字黑描边",
      descEn: "Warm natural · outlined",
      speed: 1.0,
      instruct: "温暖自然，像朋友聊天一样轻松",
      subtitle_preset: "",
      subtitle_render: "outline",
      subtitle_size: 46,
      subtitle_margin_v: 48,
    },
    {
      id: "casual",
      zh: "抖音快节奏",
      en: "Short-Form Punchy",
      descZh: "轻快活力 · 黑底大字",
      descEn: "Upbeat · boxed bold",
      speed: 1.08,
      instruct: "轻快有活力，节奏明快",
      subtitle_preset: "douyin",
      subtitle_render: "box",
      subtitle_size: 56,
      subtitle_margin_v: 120,
    },
    {
      id: "documentary",
      zh: "纪录片旁白",
      en: "Documentary",
      descZh: "沉稳舒缓 · 横屏细描边",
      descEn: "Steady calm · clean outline",
      speed: 0.94,
      instruct: "沉稳舒缓，纪录片旁白感",
      subtitle_preset: "landscape",
      subtitle_render: "outline",
      subtitle_size: 42,
      subtitle_margin_v: 40,
    },
    {
      id: "literary",
      zh: "电影文艺",
      en: "Cinematic",
      descZh: "温柔克制 · 纯白无底框",
      descEn: "Gentle · minimal plain",
      speed: 0.92,
      instruct: "温柔克制，富有画面感",
      subtitle_preset: "",
      subtitle_render: "none",
      subtitle_size: 40,
      subtitle_margin_v: 44,
    },
    {
      id: "commentary",
      zh: "专业解说",
      en: "Commentary",
      descZh: "清晰稳重 · 半透明底框",
      descEn: "Clear · translucent box",
      speed: 1.02,
      instruct: "清晰稳重，条理分明",
      subtitle_preset: "",
      subtitle_render: "box",
      subtitle_size: 48,
      subtitle_margin_v: 44,
    },
  ];
  let activeWbStyle = WB_STYLE_PRESETS[0];
  let wbStylePreviewAudio = null;
  let wbStylePreviewUrl = "";

  function updateLiveSubtitlePreview() {
    const textEl = $("sub-live-text");
    const metaEl = $("sub-live-meta");
    if (!textEl) return;
    const isZh = String(state.lang || "zh").toLowerCase().startsWith("zh");
    const firstCue = state.cuesDraft?.find((c) => (c.text || "").trim())?.text;
    textEl.textContent = firstCue || (isZh
      ? "海风吹过岸边，阳光洒在微亮的水面上"
      : "Warm sunlight glides across the quiet shoreline");
    const renderMode = $("set-sub-render")?.value || "outline";
    const size = Math.max(16, Math.min(120, Number($("set-sub-size")?.value) || 48));
    const marginV = Math.max(0, Math.min(600, Number($("set-sub-margin-v")?.value) || 36));
    const preset = $("set-sub-preset")?.value || "";
    const burn = $("set-burn-sub")?.checked !== false;
    textEl.className = "sub-live-text look-" + renderMode;
    textEl.style.fontSize = Math.max(12, Math.min(28, Math.round(size * 0.34))) + "px";
    const bottomPct = preset === "douyin" ? 26 : preset === "reels" || preset === "shorts" ? 22 : Math.min(35, Math.max(8, Math.round(marginV / 6)));
    textEl.style.bottom = bottomPct + "%";
    textEl.style.opacity = burn ? "1" : "0.6";
    if (metaEl) {
      const lookName = { outline: isZh ? "白字黑描边" : "Outline", box: isZh ? "半透明黑底框" : "Box", none: isZh ? "纯白无底" : "Plain" }[renderMode] || renderMode;
      metaEl.textContent = (isZh ? `实时效果：${lookName} · ${size}px` : `Live: ${lookName} · ${size}px`)
        + (preset ? ` · ${preset}` : "")
        + (activeWbStyle ? ` · ${isZh ? "语气" : "Tone"}: ${activeWbStyle.speed}x` : "");
    }
    updateSubtitleOverlay();
  }

  function renderWbStylePresets() {
    const grid = $("wb-style-presets");
    if (!grid) return;
    const isZh = String(state.lang || "zh").toLowerCase().startsWith("zh");
    grid.textContent = "";
    for (const preset of WB_STYLE_PRESETS) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "wb-style-card" + (activeWbStyle?.id === preset.id ? " selected" : "");
      const title = document.createElement("strong");
      title.textContent = isZh ? preset.zh : preset.en;
      const desc = document.createElement("span");
      desc.textContent = isZh ? preset.descZh : preset.descEn;
      card.append(title, desc);
      card.onclick = () => {
        activeWbStyle = preset;
        $("set-sub-preset").value = preset.subtitle_preset;
        $("set-sub-render").value = preset.subtitle_render;
        $("set-sub-size").value = preset.subtitle_size;
        $("set-sub-margin-v").value = preset.subtitle_margin_v;
        $("set-burn-sub").checked = true;
        for (const key of ["subtitle_preset", "subtitle_render", "subtitle_size", "subtitle_margin_v", "burn_subtitles"]) {
          drafts.set(key, fieldValue(key));
        }
        if ($("seg-speed")) $("seg-speed").value = preset.speed;
        if ($("seg-instruct")) $("seg-instruct").value = preset.instruct;
        renderWbStylePresets();
        updateLiveSubtitlePreview();
      };
      grid.appendChild(card);
    }
  }

  function renderCues() {
    const list = $("cues-list");
    list.innerHTML = "";
    state.cuesDraft.forEach((cue, idx) => {
      const card = document.createElement("div");
      card.className = "cue-item";
      card.innerHTML = `
        <div class="cue-times">
          <span class="muted mono small">#${idx + 1}</span>
          <input type="number" step="0.05" class="cue-start" value="${Number(cue.start).toFixed(2)}" />
          <span class="muted">→</span>
          <input type="number" step="0.05" class="cue-end" value="${Number(cue.end).toFixed(2)}" />
          <button class="btn ghost compact cue-jump" title="Jump">▶</button>
          <button class="btn ghost compact cue-del" title="Delete">×</button>
        </div>
        <textarea rows="2" class="cue-text"></textarea>
      `;
      const ta = card.querySelector(".cue-text");
      ta.value = cue.text || "";
      card.querySelector(".cue-start").addEventListener("input", (e) => {
        state.cuesDraft[idx].start = parseFloat(e.target.value) || 0;
        updateSubtitleOverlay();
      });
      card.querySelector(".cue-end").addEventListener("input", (e) => {
        state.cuesDraft[idx].end = parseFloat(e.target.value) || 0;
        updateSubtitleOverlay();
      });
      ta.addEventListener("input", (e) => {
        state.cuesDraft[idx].text = e.target.value;
        updateSubtitleOverlay();
      });
      card.querySelector(".cue-jump").addEventListener("click", () => seekVideo(state.cuesDraft[idx].start));
      card.querySelector(".cue-del").addEventListener("click", () => {
        state.cuesDraft.splice(idx, 1);
        renderCues();
        updateSubtitleOverlay();
      });
      list.appendChild(card);
    });
  }

  function renderMixInspector() {
    const s = (state.job && state.job.settings) || {};
    $("set-bgm-vol").value = s.bgm_volume ?? 0.2;
    $("set-bgm-duck").value = s.bgm_duck_db ?? -16;
    $("set-amb-vol").value = s.ambient_volume ?? 0.16;
    $("set-lufs").value = s.loudness ?? -14;
  }

  function renderQAInspector() {
    const qa = state.job && state.job.qa;
    const list = $("qa-list");
    list.innerHTML = "";
    const badge = $("qa-summary-badge");
    if (state.job?.status?.qa?.stale || !qa?.summary || !Array.isArray(qa.checks) ||
        !qa.checks.length || qa.checks.some(check => !check?.id)) {
      badge.textContent = tr("qa_pending");
      badge.className = "pill";
      return;
    }
    const sum = qa.summary || {};
    badge.textContent = `pass=${sum.pass || 0} warn=${sum.warn || 0} fail=${sum.fail || 0}`;
    badge.className =
      sum.fail > 0 ? "pill fail" : sum.warn > 0 ? "pill stale" : "pill ok";
    for (const check of qa.checks) {
      const el = document.createElement("div");
      el.className = "qa-item";
      const top = document.createElement("div");
      top.className = "qa-item-top";
      const idSpan = document.createElement("span");
      idSpan.textContent = String(check.id || "");
      const statusSpan = document.createElement("span");
      const st = String(check.status || "").toLowerCase();
      statusSpan.className = st === "pass" || st === "warn" || st === "fail" ? `qa-${st}` : "";
      statusSpan.textContent = st.toUpperCase();
      top.appendChild(idSpan);
      top.appendChild(statusSpan);

      const msgDiv = document.createElement("div");
      msgDiv.className = "muted small";
      msgDiv.textContent = String(check.message || "");

      el.appendChild(top);
      el.appendChild(msgDiv);

      const details = check.details || {};
      const timestamps = [];
      if (Array.isArray(details.intervals)) {
        for (const iv of details.intervals) {
          if (iv && typeof iv.start === "number") timestamps.push(iv.start);
        }
      }
      if (typeof details.at === "number") timestamps.push(details.at);
      if (timestamps.length) {
        const jumps = document.createElement("div");
        jumps.className = "inline-group";
        timestamps.slice(0, 6).forEach((ts) => {
          const btn = document.createElement("button");
          btn.className = "btn ghost compact mono";
          btn.textContent = `▶ ${formatTime(ts)}`;
          btn.addEventListener("click", () => seekVideo(ts));
          jumps.appendChild(btn);
        });
        el.appendChild(jumps);
      }
      list.appendChild(el);
    }
  }

  function updateRun(ev) {
    if (ev.type === "job_queued" || ev.type === "job_start") {
      const localRun = "active_run_id" in ev ? ev.active_run_id : state.runId;
      if (!localRun || ev.run_id !== localRun) return false;
      state.runId = ev.run_id;
      state.stage = null;
      state.progress = null;
    } else if (ev.run_id !== state.runId) {
      return false;
    } else if (ev.type === "stage_start") {
      state.stage = ev.stage;
      state.progress = null;
      state.focusScene = 0;
    } else if (ev.type === "scene_focus") {
      if (state.stage !== "vlm" || ev.stage !== "vlm" || !Number.isSafeInteger(ev.scene_id) || ev.scene_id < 0) {
        return false;
      }
      state.focusScene = ev.scene_id;
    } else if (ev.type === "progress") {
      if (!state.runId || !state.stage || ev.stage !== state.stage) return false;
      if (!Number.isSafeInteger(ev.done) || ev.done < 0) return false;
      if (ev.total != null && (!Number.isSafeInteger(ev.total) || ev.total < 1 || ev.done > ev.total)) return false;
      state.progress = ev;
    } else if (ev.type === "job_end" || ev.type === "stage_end") {
      if (ev.type === "job_end") state.runId = null;
      else if (ev.stage !== state.stage) return false;
      state.stage = null;
      state.progress = null;
      state.focusScene = 0;
    }
    return true;
  }

  function renderLogs(events) {
    const box = $("log-console");
    const lines = events
      .filter((ev) => ev.type !== "heartbeat" && ev.type !== "progress")
      .map((ev) => {
        if (ev.type === "log") return `[${ev.stage || "job"}] ${ev.msg || ""}`;
        if (ev.type === "stage_start") return `=== Stage start: ${ev.stage} ===`;
        if (ev.type === "stage_end") return `=== Stage end: ${ev.stage} (ok=${ev.ok}, ${ev.elapsed}s) ===`;
        if (ev.type === "job_end") return `*** Job ${ev.status} (${ev.elapsed || 0}s) ${ev.error || ""} ***`;
        return `[${ev.type}] ${JSON.stringify(ev)}`;
      });
    box.textContent = lines.join("\n");
    box.scrollTop = box.scrollHeight;
  }

  let resumeJobStream = () => {};
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) resumeJobStream();
  });
  window.addEventListener("online", () => resumeJobStream());

  function connectEvents(jobId) {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    const url = `/api/jobs/${encodeURIComponent(jobId)}/events?since=${state.eventSeq}&token=${encodeURIComponent(state.token)}`;
    const generation = state.job.event_stream_id;
    const es = new EventSource(generation ? url + "&generation=" + encodeURIComponent(generation) : url);
    state.eventSource = es;

    // Recover even if the browser keeps a stalled connection open without firing onerror.
    const current = () => state.eventSource === es && state.jobId === jobId;
    let lastSignal = Date.now(), lastSnapshot = lastSignal, syncing = false;
    const resync = (keepStream = false) => {
      if (!current() || syncing) return;
      syncing = true;
      lastSnapshot = Date.now();
      loadJob(jobId, {keepSelection: true, automatic: true, keepStream, signal: AbortSignal.timeout(8000)})
        .catch(() => {})
        .finally(() => { syncing = false; });
    };
    const checkStream = () => {
      if (!current()) return;
      if (state.job.runtime_state !== "idle" && !document.hidden) {
        const now = Date.now();
        const stalled = now - lastSignal >= 15000;
        if (stalled || now - lastSnapshot >= 25000) resync(!stalled);
      }
      setTimeout(checkStream, 5000);
    };
    setTimeout(checkStream, 5000);
    resumeJobStream = () => {
      if (current() && state.job.runtime_state !== "idle") resync(false);
    };
    let reconnecting = false;
    es.onerror = () => { reconnecting = true; };
    es.onopen = () => {
      if (reconnecting) resync(true);
      reconnecting = false;
      lastSignal = Date.now();
    };
    es.addEventListener("resync", () => resync());
    es.addEventListener("heartbeat", raw => {
      // The terminal write may have failed between the detail read and subscription.
      let heartbeat;
      try {
        heartbeat = JSON.parse(raw.data);
      } catch {
        return;
      }
      if (!current()) return;
      lastSignal = Date.now();
      if (heartbeat && (("active_run_id" in heartbeat && heartbeat.active_run_id !== state.runId) ||
          ("active_stage" in heartbeat && heartbeat.active_stage !== state.stage))) resync();
      else if (heartbeat?.queue && state.eventSource === es && state.jobId === jobId && state.runId) {
        state.job.queue = heartbeat.queue;
        renderStatusPills();
      }
    });

    const handleEvent = (rawEv) => {
      if (state.eventSource !== es || state.jobId !== jobId) return;
      let ev;
      try {
        ev = JSON.parse(rawEv.data);
      } catch {
        return;
      }
      if (!ev || !Number.isSafeInteger(ev.seq) || ev.seq <= state.eventSeq || ev.job !== jobId) return;
      lastSignal = Date.now();
      if (ev.seq > state.eventSeq + 1) resync(true);
      state.eventSeq = ev.seq;
      if (!updateRun(ev)) {
        // A short run may already be idle when its start reaches this client.
        if (ev.type === "job_end" && !state.runId) resync();
        return;
      }
      if (ev.type === "stage_start" || ev.type === "stage_end") state.job.queue = {};
      if (ev.type === "scene_focus" && ev.scene_id &&
          !state.job.analysis_frames?.some(frame => frame.id === ev.scene_id)) resync(true);
      if (ev.type !== "progress" && ev.type !== "scene_focus") {
        const events = state.job.events;
        events.push(ev);
        if (events.length > 80) events.shift();
        renderLogs(events);
      }

      if (ev.type === "job_start" || ev.type === "job_queued") {
        state.job.queue = {};
        state.job.task = {};
        state.job.active_run_id = ev.run_id;
        state.job.runtime_state = ev.type === "job_start" ? "running" : "queued";
      } else if (ev.type === "job_end") {
        state.job.runtime_state = "idle";
        if (!state.job.final_revision) $("video-player").dataset.forceReload = "1";
        loadJob(jobId, { keepSelection: true, automatic: true }).catch((error) => showToast(error.message));
        if ($("studio").dataset.view === "edit") {
          showToast(tr(ev.status === "done" ? "job_finished" : ev.status));
        }
      }
      if (["job_start","job_queued","job_end"].includes(ev.type)) {
        renderLibrary();
        taskCenter?.refresh();
      }
      if (ev.type !== "log") renderStatusPills();
      if (ev.type === "job_start" || ev.type === "job_queued") projectTools?.update(true);
    };

    ["job_queued", "job_start", "stage_start", "progress", "scene_focus", "log", "stage_end", "job_end"].forEach((name) => {
      es.addEventListener(name, handleEvent);
    });
  }

  async function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || "");
        resolve(result.includes(",") ? result.split(",", 2)[1] : result);
      };
      reader.onerror = () => reject(new Error(tr("read_file_failed")));
      reader.readAsDataURL(file);
    });
  }

  let selectedVideo = null;
  let importing = false;
  let batchMode = false;
  const importDrafts = new Map();
  let parkedProject = null;

  function switchImport(multiple) {
    closeVoices();
    systemTools?.close();
    if (importing) return;
    cancelQueuedChat();
    if (batchMode !== multiple) {
      importDrafts.set(batchMode, {
        brief: $("video-brief").value, review: $("review-first").checked,
        language: $("video-lang").value, voice: $("voice-profile").value,
      });
      const draft = importDrafts.get(multiple);
      $("video-brief").value = draft?.brief || "";
      $("review-first").checked = !!draft?.review;
      $("video-lang").value = draft?.language || "";
      $("voice-profile").value = draft?.voice || "";
      batchMode = multiple;
    }
    if (state.job && $("studio").dataset.view !== "start") {
      parkedProject = {
        id: state.jobId, time: playbackPosition(),
        tools: $("desk").dataset.panel === "tools", mode: state.previewMode,
        revision: state.job.final_revision, hasFinal: state.job.has_final,
      };
    }
    showSidebar(multiple || $("studio").dataset.mode === "pro");
    $("import-error").hidden = true;
    showView("start");
  }

  function localizeComposer() {
    const focus = $("studio").dataset.focus === "true";
    $("video-brief").placeholder = tr(focus ? "focus_placeholder" : "brief_example");
    $("setup-heading").textContent = tr(focus ? batchMode ? "focus_batch" : "focus_title" : "brief_label");
    $("new-btn").title = tr(focus ? "focus_new" : "single_mode");
    $("focus-add").ariaLabel = tr("focus_media");
  }

  function renderNavigation() {
    const ui = $("studio").dataset;
    const focus = ui.mode === "ai" && ![ui.catalog, ui.settings, ui.voices].includes("open");
    ui.focus = String(focus);
    taskCenter?.setWorkspace(focus ? "conversation" : ui.mode);
    localizeComposer();
    if ($("studio").dataset.settings === "open") {
      $("workspace-name").textContent = $("workspace-name").title = tr("sys_title");
      return;
    }
    if ($("studio").dataset.voices === "open") {
      $("workspace-name").textContent = $("workspace-name").title = tr("profiles_title");
      return;
    }
    if ($("studio").dataset.catalog === "open") {
      projectTools?.hide();
      $("workspace-name").textContent = $("workspace-name").title = tr("cat_nav");
      $("return-btn").hidden = !state.job;
      $("new-btn").setAttribute("aria-pressed", "false");
      $("quick-batch").setAttribute("aria-pressed", "false");
      $("library-toggle").setAttribute("aria-current", "false");
      return;
    }
    const start = $("studio").dataset.view === "start";
    const workspace = start ? (batchMode ? "batch" : "single") : "project";
    $("studio").dataset.workspace = workspace;
    $("new-btn").setAttribute?.("aria-pressed", String(workspace === "single"));
    $("quick-batch").setAttribute?.("aria-pressed", String(workspace === "batch"));
    $("library-toggle").setAttribute?.("aria-current", start ? "false" : "page");
    $("return-btn").hidden = !start || !state.job;
    const label = start ? tr(batchMode ? "folder_workspace" : "single_mode")
      : state.job?.video?.path?.split("/").pop() || state.jobId || "";
    $("workspace-name").textContent = $("workspace-name").title = label;
  }

  let batch = [];
  let batchId = "";
  let showResults = false;
  let stopping = false;
  let batchThinking = false;
  let batchHistory = [];
  let localPreview = null;
  let monitorKey = "";

  function updateMonitor(file, job, ready = false) {
    const video = $("project-video");
    const key = job ? job.id + "/" + (ready ? job.final_revision || "rendered" : "original") : "";
    if (job && key !== monitorKey) {
      const restoring = parkedProject?.id === job.id && parkedProject.revision === job.final_revision
        && parkedProject.hasFinal === job.has_final;
      state.previewMode = restoring ? parkedProject.mode : ready ? "final" : "source";
    }
    monitorKey = key;
    const final = ready && (state.previewMode === "final" || !job?.has_source);
    $("mode-final-btn").disabled = $("view-final").disabled = !ready;
    $("view-source").disabled = !job?.has_source;
    $("view-final").setAttribute?.("aria-pressed", String(final));
    $("view-source").setAttribute?.("aria-pressed", String(!final));
    $("change-file").hidden = !file || batchMode;
    $("drop-video").hidden = !!job || !!file;
    const sourceName = file?.name || job?.video?.path?.split("/").pop() || job?.id || "";
    $("preview-name").textContent = final ? job.status?.artifacts?.output?.split("/").pop() || sourceName : sourceName;
    const revision = job ? key + "/" + final : "";
    if (file === localPreview && video.dataset.revision === revision) return;
    video.pause?.();
    if (localPreview && video.src?.startsWith("blob:")) URL.revokeObjectURL(video.src);
    localPreview = file;
    video.dataset.revision = revision;
    $("preview-meta").textContent = "";
    $("desk").dataset.shape = "";
    const url = file ? (file instanceof Blob ? URL.createObjectURL(file) : "")
      : authedUrl(final ? job?.final_url : job?.source_url);
    $("monitor-error").hidden = !job || !!url;
    video.hidden = !url;
    if (url) video.src = url;
    else {
      video.removeAttribute("src");
      video.load();
    }
  }

  function workspacePreference(name, value) {
    try {
      if (value === undefined) return window.localStorage?.getItem("studio." + name);
      window.localStorage?.setItem("studio." + name, value);
    } catch {
      // Storage may be disabled. Keep using the live workspace.
    }
  }

  function setMode(mode) {
    const pro = mode === "pro";
    $("studio").dataset.mode = pro ? "pro" : "ai";
    $("studio").dataset.aiShell = pro ? "off" : "on";
    $("overview-btn").setAttribute?.("aria-pressed", String(!pro));
    $("advanced-btn").setAttribute?.("aria-pressed", String(pro));
    $(pro ? "timeline-ask" : "story-ask").appendChild($("ask-line"));
    $("creation-options").open = pro || $("studio").dataset.options === "open";
    $("cat-more").open = pro;
    showSidebar(pro || batchMode);
    aiStudio?.sync();
  }

  let lastProPanel = "tools";
  function switchMode(mode) {
    if ($("studio").dataset.mode === mode) return;
    const editing = state.job && $("studio").dataset.view !== "start";
    const panel = $("desk").dataset.panel;
    if (editing && mode === "ai") lastProPanel = panel;
    const position = editing ? playbackPosition() : 0;
    setMode(mode);
    workspacePreference("mode", mode);
    renderNavigation();
    if (!editing) return;
    if (panel !== "production") selectPanel(mode === "pro" ? lastProPanel === "tools" : false);
    showView("project");
    seekVideo(position);
  }

  function resetAnalysisPreview() {
    state.analysisSelection = null;
    state.analysisSource = false;
  }

  function renderAnalysisPreview(running) {
    const active = running && state.stage === "vlm";
    const frames = state.job.analysis_frames || [];
    const paused = state.analysisSource || state.analysisSelection !== null;
    const showImage = active && !state.analysisSource;
    const select = $("analysis-scene");
    $("analysis-controls").hidden = !active;
    $("analysis-live").hidden = !paused;
    if (!active) {
      $("analysis-preview").hidden = true;
      resetAnalysisPreview();
      return;
    }
    const scene = state.analysisSelection ?? state.focusScene;
    const frame = frames.find(item => item.id === scene);
    // Keep the actual source visible while the first keyframe is being extracted.
    const preview = $("analysis-preview");
    if (preview.hidden && showImage && frame) $("project-video").pause?.();
    preview.hidden = !showImage || (!frame && !!state.job.source_url);
    const image = $("analysis-frame");
    const key = frame ? state.job.id + "/" + frame.url : "";
    if (image.dataset.frame !== key) {
      image.dataset.frame = key;
      if (frame) image.src = authedUrl(frame.url);
      else image.removeAttribute("src");
    }
    image.hidden = !frame;
    image.alt = frame ? tr("analysis_scene") + " " + frame.id : "";
    $("analysis-wait").hidden = !!frame;
    $("analysis-wait").textContent = tr(state.focusScene ? "analysis_wait" : "analysis_preparing");
    $("analysis-label").textContent = tr(paused ? "analysis_paused" : "analysis_following");
    if (scene) $("analysis-label").textContent += " · " + tr("analysis_scene") + " " + scene;
    const choices = state.lang + "/" + state.job.id + "/" + frames.map(item => item.id).join(",");
    if (select.dataset.choices !== choices) {
      select.dataset.choices = choices;
      select.textContent = "";
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent = tr("analysis_choose");
      select.appendChild(blank);
      for (const item of frames) {
        const option = document.createElement("option");
        option.value = String(item.id);
        option.textContent = tr("analysis_scene") + " " + item.id + " · " + formatTime(item.start);
        select.appendChild(option);
      }
    }
    select.disabled = !frames.length;
    select.value = frame && !state.analysisSource ? String(frame.id) : "";
    if (showImage) $("monitor-error").hidden = true;
  }

  function bindMonitor() {
    setMode(workspacePreference("mode"));
    const layout = $("desk-layout");
    const saved = workspacePreference("layout");
    if (["side", "stack"].includes(saved)) layout.value = $("desk").dataset.layout = saved;
    layout.addEventListener("change", () => {
      $("desk").dataset.layout = layout.value;
      workspacePreference("layout", layout.value);
    });
    $("analysis-scene").addEventListener("change", event => {
      if (!event.target.value) return;
      state.analysisSelection = Number(event.target.value);
      state.analysisSource = false;
      $("project-video").pause?.();
      renderStatusPills();
    });
    $("analysis-live").addEventListener("click", () => {
      resetAnalysisPreview();
      $("project-video").pause?.();
      renderStatusPills();
    });
    for (const mode of ["source", "final"]) {
      $("view-" + mode).addEventListener("click", () => {
        state.previewMode = mode;
        if (mode === "source" && state.stage === "vlm") state.analysisSource = true;
        renderStatusPills();
      });
    }
    const video = $("project-video");
    video.addEventListener("loadedmetadata", () => {
      $("desk").dataset.shape = video.videoHeight > video.videoWidth ? "portrait" : "landscape";
      $("preview-meta").textContent = video.videoWidth + " × " + video.videoHeight + "  ·  " + formatTime(video.duration);
    });
    video.addEventListener("error", () => {
      if (video.getAttribute("src")) $("monitor-error").hidden = false;
    });
    $("change-file").addEventListener("click", () => $("video-file").click());
  }

  function showView(view) {
    if (view !== "start") view = $("studio").dataset.mode === "pro" ? "edit" : "project";
    if (view === "project") showSidebar($("desk").dataset.panel === "production");
    if (view !== "start") {
      $("desk").dataset.results = "false";
      $("batch-results").hidden = $("batch-views").hidden = true;
    }
    if ($("studio").dataset.view !== view) $("guided").scrollTop = 0;
    $("studio").dataset.view = view;
    $("video-player").pause?.();
    $("project-video").pause?.();
    renderNavigation();
    $("show-tools").disabled = view === "start";
    $("project-imports").hidden = view === "start";
    if (view === "start") selectPanel(false);
    renderLibrary();
    if (view !== "start") renderStatusPills();
    if (view === "edit") {
      renderTimeline();
      renderPlayer();
    }
    if (view !== "start" && parkedProject) {
      if (parkedProject.id === state.jobId) {
        if (parkedProject.tools) selectPanel(true);
        seekVideo(parkedProject.time);
      }
      parkedProject = null;
    }
    if (view === "start") {
      renderImport();
      if (batchMode) refreshQueue();
    }
  }

  function renderImport() {
    const file = batchMode ? batch.find(item => item.preview)?.file : selectedVideo;
    taskCenter?.welcome(!!file || batchMode);
    $("studio").dataset.attached = String(!!file);
    $("focus-pick").hidden = !!file || batchMode;
    $("batch-pane").hidden = !batchMode;
    $("desk").dataset.results = "false";
    $("batch-views").hidden = $("batch-next").hidden = $("analyze-btn").hidden = $("batch-results").hidden = true;
    $("batch-chat").hidden = true;
    $("brief-welcome").hidden = $("import-form").hidden = false;
    $("batch-guidance").hidden = true;
    $("batch-tip").hidden = !batchMode;
    $("copy-note").hidden = batchMode || !file;
    $("import-status").hidden = !importing && !batchMode;
    renderNavigation();
    $("quick-batch").disabled = $("voice-hub").disabled = $("catalog-open").disabled = importing;
    $("single-files").hidden = batchMode;
    $("single-name").textContent = selectedVideo?.name || "";
    $("pick-single").textContent = tr(selectedVideo ? "replace" : "choose");
    $("import-status").textContent = tr(importing ? "importing" : "batch_mode");
    $("library-fields").disabled = $("new-btn").disabled = $("refresh-btn").disabled = importing;
    $("show-tools").disabled = $("studio").dataset.view === "start";
    $("import-media").disabled = importing;
    $("return-btn").disabled = importing;
    $("queue-btn").hidden = !batch.length;
    if ($("studio").dataset.view === "start") updateMonitor(file, null);
    const fixed = state.importOptions?.fixed_language;
    if (fixed) $("video-lang").options[0].textContent = tr("language_locked") + " · " + fixed;
    $("file-label").textContent = file ? file.name : tr(batchMode ? "drop_many" : "drop_title");
    $("file-size").textContent = file
      ? (file.size / 1048576).toFixed(1) + " MiB"
      : "MP4 · MOV · M4V · MKV · WebM  /  " + tr("limit");
    $("choose-label").textContent = tr(file ? "replace" : "choose");
    $("generate-btn").textContent = tr(importing ? "importing" : $("review-first").checked ? "make_script" : "make_video");
    $("generate-btn").disabled = !file || importing;
    $("brief-options").disabled = $("import-fields").disabled = importing;
    $("change-file").disabled = $("drop-video").disabled = importing;
    $("job-select").disabled = importing;
    if (batchMode && $("studio").dataset.view === "start") renderBatch();
    renderLibrary();
    $("batch-progress").hidden = !batchMode || !importing;
  }

  function selectVideo(files) {
    if (importing || !state.importOptions) return;
    const file = files[0];
    const valid = files.length === 1 && state.importOptions.extensions.some(ext => file.name.toLowerCase().endsWith(ext));
    const error = !valid ? "invalid_video" : !file.size || file.size > state.importOptions.max_bytes ? "invalid_size" : "";
    selectedVideo = error ? null : file;
    $("import-error").hidden = !error;
    $("import-error").textContent = error ? tr(error) : "";
    renderImport();
  }

  async function uploadVideo(file, analysis = false, preview = false) {
    const query = new URLSearchParams({filename: file.name});
    if (preview) query.set("ui_language", state.lang);
    if (batchMode && !preview) query.set("batch", batchId);
    if (analysis) query.set("analysis", "1");
    if ($("review-first").checked) query.set("review", "1");
    if ($("video-lang").value) query.set("language", $("video-lang").value);
    const voice = $("voice-profile").value;
    const response = await fetch((preview ? "/api/system/preview?" : "/api/jobs?") + query, {
      method: "POST",
      headers: {
        "X-ReachReel-Token": state.token, "Content-Type": "application/octet-stream",
        "X-ReachReel-Brief": encodeURIComponent(($("video-brief").value || "").trim()),
        ...(voice ? {"X-ReachReel-Voice": voice} : {}),
      },
      body: file,
    });
    if (response.status === 401) {
      stopping = true;
      openAuthModal();
      throw new Error(tr("auth_title"));
    }
    const result = await response.json();
    if (!response.ok || !result.ok) {
      const code = result.error?.code;
      const key = code === "REEL_PREREQUISITE_MISSING" ? "missing_probe" : code;
      throw new Error(I18N[state.lang][key] || result.error?.message || tr("interrupted"));
    }
    if (preview) return result;
    state.jobs.unshift({id: result.job_id, runtime_state:"queued", video: {path: file.name}});
    taskCenter?.update();
    renderJobSelector();
    return result.job_id;
  }

  async function createProject(event, analysis = false) {
    event.preventDefault();
    if (importing || $("generate-btn").disabled) return;
    if (!batchMode && !mayLeave()) return;
    $("import-error").hidden = true;
    importing = true;
    stopping = false;
    renderImport();
    try {
      if (batchMode) {
        const selected = batch.filter(item => item.checked && !item.id);
        showResults = true;
        $("stop-batch").disabled = false;
        for (const [index, item] of selected.entries()) {
          if (stopping) break;
          $("batch-status").textContent = tr("importing") + " " + (index + 1) + " / " + selected.length;
          try {
            item.id = await uploadVideo(item.file, analysis);
            item.checked = false;
            item.error = "";
            item.status = "queued";
          } catch (error) {
            item.error = error.message;
          }
          renderBatch();
        }
      } else {
        const id = await uploadVideo(selectedVideo);
        selectedVideo = null;
        $("video-brief").value = "";
        $("review-first").checked = false;
        state.previewMode = "final";
        await loadJob(id);
        showView("project");
      }
    } catch (error) {
      $("import-error").hidden = false;
      $("import-error").textContent = !selectedVideo ? tr("refresh_import")
        : error instanceof TypeError ? tr("interrupted") : error.message;
    } finally {
      importing = false;
      renderImport();
      if (batchMode) refreshQueue();
      else taskCenter?.refresh();
    }
  }

  // Directory enumeration is local. Only selected files leave the browser, one per project.
  function scanFiles(files) {
    if (importing || !state.importOptions) return;
    const {extensions, max_bytes} = state.importOptions;
    $("batch-search").value = "";
    resetBatchChat();
    batchId = crypto.randomUUID().replaceAll("-", "");
    showResults = false;
    batch = Array.from(files).filter(file => {
      const parts = (file.webkitRelativePath || file.name).split("/");
      return !parts.some(name => name.startsWith(".")) && file.size && file.size <= max_bytes
        && extensions.some(ext => file.name.toLowerCase().endsWith(ext));
    }).map((file, i) => ({file, name: file.name, checked: true, preview: !i}));
    $("import-error").textContent = tr("empty_folder");
    $("import-error").hidden = !!batch.length;
    renderImport();
  }

  function renderBatch() {
    const available = batch.filter(item => !item.id);
    const selected = available.filter(item => item.checked);
    const all = $("batch-all");
    all.disabled = !available.length;
    all.checked = !!available.length && selected.length === available.length;
    all.indeterminate = !!selected.length && !all.checked;
    const size = selected.reduce((total, item) => total + item.file.size, 0);
    $("scan-count").textContent = tr("selected_count") + " " + selected.length + " / " + batch.length +
      "  ·  " + (size / 1048576).toFixed(1) + " MiB";
    $("generate-btn").disabled = !selected.length || importing;
    $("generate-btn").textContent = tr($("review-first").checked ? "batch_script" : "batch_generate") + " · " + selected.length;
    $("analyze-btn").hidden = false;
    $("analyze-btn").disabled = $("generate-btn").disabled;
    $("analyze-btn").textContent = tr("batch_analyze") + " · " + selected.length;
    renderBatchReport(available.length);
    const list = $("batch-list");
    const previousScroll = list.scrollTop;
    list.textContent = "";
    let previousFolder;
    for (const item of batch) {
      const folder = item.file?.webkitRelativePath?.split("/").slice(0,-1).join("/");
      if (folder && folder !== previousFolder) {
        const label = document.createElement("strong");
        label.textContent = folder;
        label.className = "folder-name";
        list.appendChild(label);
        previousFolder = folder;
      }
      const row = document.createElement("div");
      row.className = "batch-row";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = item.checked;
      box.disabled = !!item.id;
      box.ariaLabel = item.file?.webkitRelativePath || item.name;
      box.addEventListener("change", () => { item.checked = box.checked; renderBatch(); });
      const name = document.createElement("button");
      name.type = "button";
      name.textContent = item.name;
      name.title = box.ariaLabel;
      name.setAttribute("aria-current", String(item.preview));
      name.addEventListener("click", async () => {
        if (item.id) {
          await openProject(item.id);
        } else {
          showResults = false;
          batch.forEach(other => { other.preview = other === item; });
          renderImport();
        }
      });
      const note = document.createElement("span");
      note.className = item.error ? "problem" : "";
      note.textContent = item.id ? tr(item.status) + " ↗" : item.error || (item.file.size / 1048576).toFixed(1) + " MiB";
      row.append(box, name, note);
      list.appendChild(row);
    }
    list.scrollTop = previousScroll;
  }

  function renderBatchReport(remaining) {
    const groups = new Map();
    for (const card of state.jobs) {
      if (!card.batch_id) continue;
      const group = groups.get(card.batch_id) || {name: card.video?.path?.split("/").pop() || card.id, count: 0};
      group.count++;
      groups.set(card.batch_id, group);
    }
    $("past-label").hidden = !groups.size;
    const history = $("past-batches");
    history.textContent = "";
    for (const [id, info] of [["", null], ...groups]) {
      const option = document.createElement("option");
      option.value = id;
      option.textContent = info ? info.name + " · " + info.count + " · " + id.slice(-5) : tr("batch_new");
      history.appendChild(option);
    }
    history.value = groups.has(batchId) ? batchId : "";

    const jobs = batch.filter(item => item.id);
    const report = showResults && !!jobs.length;
    const finishedImport = jobs.length > 0 && !remaining;
    $("batch-list").hidden = report && finishedImport;
    $("batch-guidance").hidden = !finishedImport;
    $("batch-guidance").textContent = tr("batch_view_tip");
    $("desk").dataset.results = String(report);
    $("batch-results").hidden = !report;
    $("batch-views").hidden = !jobs.length;
    $("batch-preview").disabled = !batch.some(item => item.file);
    $("batch-preview").setAttribute?.("aria-pressed", String(!report));
    $("batch-report").setAttribute?.("aria-pressed", String(report));
    $("brief-welcome").hidden = $("import-form").hidden = !!finishedImport;
    $("batch-chat").hidden = !finishedImport;
    $("batch-send").disabled = importing || batchThinking;
    $("batch-count").hidden = finishedImport;
    $("batch-tip").hidden = !!finishedImport;
    $("batch-next").hidden = true;
    if (!report) return;
    $("project-video").pause?.();
    const matches = jobs.filter(item => matchesBatchSearch(item));
    const analyzed = matches.filter(item => item.status === "analyzed");
    const picked = analyzed.filter(item => item.produce);
    const active = jobs.filter(item => ["queued", "working"].includes(item.status)).length;
    const done = jobs.filter(item => item.status === "ready").length;
    const ready = jobs.filter(item => item.status === "analyzed").length;
    const attention = jobs.length - active - done - ready;
    $("batch-guidance").hidden = !finishedImport || !!analyzed.length;
    $("batch-guidance").textContent = tr(active ? "batch_wait" : "batch_view_tip");
    $("result-select").hidden = !ready;
    $("batch-totals").textContent = [
      ["batch_total", jobs.length], ["batch_active", active], ["analyzed", ready],
      ["batch_done", done], ["batch_attention", attention],
    ].filter(([, n]) => n).map(([key, n]) => tr(key) + " " + n).join("  ·  ");
    const all = $("select-analyzed");
    all.disabled = importing || !analyzed.length;
    all.checked = !!picked.length && picked.length === analyzed.length;
    all.indeterminate = !!picked.length && !all.checked;
    $("batch-next").hidden = !analyzed.length;
    $("batch-search").disabled = importing;
    $("produce-analyzed").disabled = importing || !picked.length;
    $("produce-analyzed").textContent = tr("batch_produce") + " · " + picked.length;
    const list = $("result-list");
    const scroll = list.scrollTop;
    list.textContent = "";
    if (!matches.length) list.textContent = tr("no_matches");
    for (const item of matches) {
      const card = item.card;
      const row = document.createElement("div");
      row.className = "batch-result";
      const check = document.createElement("input");
      check.type = "checkbox";
      check.ariaLabel = item.name;
      check.hidden = !ready;
      check.disabled = importing || item.status !== "analyzed";
      check.checked = item.status === "analyzed" && !!item.produce;
      check.addEventListener("change", () => { item.produce = check.checked; renderBatch(); });
      row.appendChild(check);
      if (card?.thumbnail) {
        const image = document.createElement("img");
        image.loading = "lazy";
        image.alt = "";
        image.src = authedUrl(card.thumbnail);
        row.appendChild(image);
      }
      const info = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = item.file?.webkitRelativePath || item.name;
      const summary = document.createElement("p");
      summary.textContent = [
        item.id.slice(-5), card?.video?.duration && formatTime(card.video.duration),
        card?.scene_count && tr("scene_count") + " " + card.scene_count,
        card?.review_script && item.status === "analyzed" && tr("batch_review"),
        card?.scene_summary, item.error,
      ].filter(Boolean).join("  ·  ");
      info.appendChild(name);
      info.appendChild(summary);
      row.appendChild(info);
      const open = document.createElement("button");
      open.className = "btn compact";
      open.disabled = importing;
      open.textContent = tr(item.status) + " ↗";
      open.addEventListener("click", () => openProject(item.id));
      row.appendChild(open);
      list.appendChild(row);
    }
    list.scrollTop = scroll;
  }

  function matchesBatchSearch(item, query = ($("batch-search").value || "").trim().toLowerCase()) {
    return !query || [item.name, item.file?.webkitRelativePath, item.card?.scene_summary]
      .some(text => text?.toLowerCase().includes(query));
  }

  async function produceAnalyzed() {
    if (importing) return;
    const selected = batch.filter(item => item.produce && item.status === "analyzed" && matchesBatchSearch(item));
    if (!selected.length) return;
    importing = true;
    stopping = false;
    $("stop-batch").disabled = false;
    renderImport();
    try {
      for (const [index, item] of selected.entries()) {
        if (stopping) break;
        $("batch-status").textContent = tr("batch_produce") + " " + (index + 1) + " / " + selected.length;
        try {
          await api("/api/jobs/" + encodeURIComponent(item.id) + "/stages", {
            method: "POST", body: {stages: "after_analysis", asr: $("asr-select").value},
          });
          item.status = "queued";
          item.produce = false;
          item.error = "";
        } catch (error) {
          item.error = error.message;
        }
      }
    } finally {
      importing = false;
      renderImport();
      refreshQueue();
    }
  }

  function syncBatch(jobs) {
    if (importing || !batchMode || $("studio").dataset.view !== "start" || !batch.some(i => i.id)) return;
    const cards = new Map(jobs.map(card => [card.id, card]));
    let changed = false;
    for (const item of batch) {
      const card = cards.get(item.id);
      if (!card) continue;
      const status = jobStatus(card);
      if (item.status !== status || !item.card || item.card.scene_summary !== card.scene_summary) changed = true;
      item.card = card;
      item.status = status;
      if (item.status !== "analyzed") item.produce = false;
    }
    if (changed) renderBatch();
  }

  async function refreshQueue() {
    if (importing || !batchMode || !batch.some(i => i.id)) return;
    if (taskCenter) return taskCenter.refresh();
    const {jobs} = await api("/api/jobs");
    state.jobs = jobs;
    syncBatch(jobs);
  }

  function resetBatchChat() {
    batchHistory = [];
    batchThinking = false;
    $("batch-input").value = $("batch-answer").textContent = "";
  }

  async function askBatch(event) {
    event.preventDefault();
    const input = $("batch-input"), message = input.value.trim(), reply = $("batch-answer");
    if (importing || batchThinking || !message) return;
    const current = batch, history = batchHistory;
    batchThinking = $("batch-send").disabled = true;
    reply.textContent = tr("chat_thinking");
    try {
      // Interpret only the keyword and count. The model never starts production.
      const result = await api("/api/catalogs/chat", {method:"POST", body:{
        message, history:history.slice(-6), indexed:true, selected:Math.min(500, batch.filter(item => item.produce).length), ui_language:state.lang,
        controls:{theme:$("batch-search").value.slice(0,150), dedup:false},
      }});
      if (current !== batch || history !== batchHistory) return;
      if (input.value.trim() === message) input.value = "";
      const c = result.controls;
      if (result.action === "ask") reply.textContent = result.reply;
      else if (result.action === "scan" || c.mode !== "separate" || c.dedup || c.no_people ||
               c.orientation !== "any" || c.quality !== "all" || c.speech !== "any" || c.preset !== "all") {
        reply.textContent = tr("batch_ai_catalog");
      } else {
        const theme = c.theme.toLowerCase();
        const matches = batch.filter(item => item.status === "analyzed" && matchesBatchSearch(item, theme));
        const picks = new Set(matches.slice(0, c.limit || matches.length));
        reply.textContent = tr("batch_ai_result") + " · " + (c.theme || tr("tasks_all")) + " · " + picks.size;
        if (picks.size) {
          const apply = document.createElement("button");
          apply.type = "button";
          apply.className = "btn compact";
          apply.textContent = tr("batch_ai_apply");
          apply.onclick = () => {
            if (current !== batch || importing || batchThinking) return;
            $("batch-search").value = c.theme;
            for (const item of batch) item.produce = picks.has(item) && item.status === "analyzed";
            showResults = true;
            renderBatch();
            apply.remove();
          };
          reply.append(" ", apply);
        }
      }
      history.splice(0, Math.max(0, history.length - 4));
      history.push(message, reply.textContent);
    } catch (error) {
      if (current === batch) reply.textContent = error.message;
    } finally {
      if (current === batch) {
        batchThinking = false;
        $("batch-send").disabled = importing;
      }
    }
  }

  function bindBatch() {
    $("batch-chat").addEventListener("submit", askBatch);
    $("batch-input").addEventListener("keydown", event => {
      if (!event.isComposing && event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        $("batch-chat").requestSubmit();
      }
    });
    $("quick-batch").addEventListener("click", () => switchImport(true));
    $("analyze-btn").addEventListener("click", event => createProject(event, true));
    $("batch-preview").addEventListener("click", () => { showResults = false; renderImport(); });
    $("batch-report").addEventListener("click", () => { showResults = true; renderImport(); });
    $("batch-search").addEventListener("input", () => {
      for (const item of batch) item.produce = false;
      renderBatch();
    });
    $("select-analyzed").addEventListener("change", event => {
      for (const item of batch) item.produce = item.status === "analyzed" && matchesBatchSearch(item) && event.target.checked;
      renderBatch();
    });
    $("produce-analyzed").addEventListener("click", produceAnalyzed);
    $("past-batches").addEventListener("change", event => {
      const id = event.target.value;
      if (!id || id === batchId || importing) return;
      $("batch-search").value = "";
      resetBatchChat();
      batchId = id;
      batch = state.jobs.filter(card => card.batch_id === id).map(card => ({
        id: card.id, name: card.video?.path?.split("/").pop() || card.id, card, status: jobStatus(card),
      }));
      showResults = true;
      $("import-error").hidden = true;
      showView("start");
    });
    $("queue-btn").addEventListener("click", () => {
      showResults = true;
      switchImport(true);
    });
    for (const [button, input] of [["choose-folder","folder-files"], ["choose-many","batch-files"]]) {
      $(button).addEventListener("click", () => $(input).click());
      $(input).addEventListener("change", event => {
        if (event.target.files.length) {
          attachBatch(event.target.files);
        }
        event.target.value = "";
      });
    }
    $("batch-all").addEventListener("change", event => {
      batch.forEach(item => { if (!item.id) item.checked = event.target.checked; });
      renderBatch();
    });
    $("stop-batch").addEventListener("click", () => {
      stopping = true;
      $("stop-batch").disabled = true;
    });
  }

  let scriptOpen = null;
  function canAutoEdit() {
    const job = state.job;
    return !!job?.status?.artifacts?.output && !job.status.pending_stages?.length
      && !["failed", "interrupted", "canceled"].includes(job.task?.outcome);
  }

  function renderProject(running) {
    const job = state.job;
    const status = job.status || {};
    const canChat = !running && !!(status.artifacts?.script || job.tools);
    $("chat-panel").hidden = false;
    $("chat-clear").hidden = !canChat;
    $("chat-auto-option").hidden = !canAutoEdit() || !!chat.plan;
    $("chat-hint").hidden = !canChat;
    if (running && chat.queued && chat.queued.run !== state.runId) cancelQueuedChat();
    renderChatSend();
    $("chat-prompts").hidden = !canChat;
    $("chat-pending").hidden = canChat;
    $("chat-pending").textContent = tr(chat.queued ? "chat_queued" : running ? "chat_pending" : "chat_no_script");
    $("saved-brief").hidden = !job.settings?.brief;
    $("saved-brief").textContent = job.settings?.brief || "";
    const selection = job.segments?.find(seg => seg.id === state.selectedSegId);
    $("ask-line").hidden = !canChat || !selection;
    $("ask-line").disabled = selection?.enabled === false || !!selection?.audio_override;
    for (const id of ["tab-segment", "tab-subtitles", "tab-mix"]) $(id).inert = running;
    $("import-edits").disabled = running;
    if (running && chat.plan) dropDraft();
    const last = job.events.at(-1);
    const outcome = job.task?.outcome || (last?.type === "job_end" && last.status);
    const pending = status.pending_stages || [];
    const editOnly = !running && job.edit_only && !job.has_final && job.has_source;
    const analyzed = !running && !job.has_final && pending[0] === "script";
    const silent = !running && status.narration_status && !pending.includes("script");
    $("import-empty").hidden = $("rewrite-empty").hidden = !silent || !projectTools;
    $("rewrite-empty").disabled = !!chat.plan || chat.busy;
    if (!silent) clearNarration();
    $("manual-open").hidden = !silent || $("manual-narration").hidden === false || !job.scenes?.length;
    const review = !running && pending[0] === "tts" && job.segments?.length;
    $("focus-script").hidden = !job.segments?.length && !job.subtitles?.length;
    $("focus-script").setAttribute?.("aria-expanded", String(scriptOpen ?? !!review));
    const failed = outcome === "failed" || outcome === "interrupted";
    const recovery = !running && (failed || outcome === "canceled");
    if (recovery) $("chat-auto").checked = false;
    $("recover-task").hidden = !recovery;
    const ready = !running && job.has_final && !pending.length;
    const qa = !status.qa?.stale && job.qa && status.qa?.status;
    const queued = job.runtime_state === "queued";
    const step = state.stage ? tr("step_" + state.stage) : "";
    const counter = state.progress;
    const count = counter ? " · " + counter.done + (counter.total ? " / " + counter.total : "") : "";
    $("story-captions").hidden = $("timeline-captions").hidden = running || !job.subtitles?.length;
    if (state.cuesDraft.length) $("desk").dataset.script = "ready";
    $("tune-voice").hidden = running || !job.segments?.length;
    updateMonitor(null, job, ready);
    renderAnalysisPreview(running);
    updateSubtitleOverlay();
    $("project-title").textContent = tr(running ? (job.queue?.canceling ? "task_canceling" : queued ? "waiting" : "working")
      : outcome === "interrupted" ? "task_interrupted" : failed ? "failed" : outcome === "canceled" ? "canceled" : ready ? "ready" : silent ? "task_silent" : analyzed ? "analyzed" : review ? "review_ready" : "paused");
    $("project-note").textContent = tr(running ? "keep_open" : failed
      ? (["profile","vlm","script"].includes(pending[0]) ? "retry_analysis" : "retry_tip")
      : ready ? (qa === "pass" ? "qa_ok" : qa === "warn" ? "qa_warn" : qa === "fail" ? "qa_fail" : "qa_unknown")
      : analyzed ? "analysis_tip" : review ? "review_tip" : job.has_final && outcome !== "canceled" ? "chat_saved" : "retry_tip");
    if (silent && ready && !recovery) $("project-title").textContent = tr("ready_silent");
    if (silent && !ready) $("project-note").textContent = tr("task_silent_choice");
    if (recovery) $("project-note").textContent = taskCenter?.hint(job) || $("project-note").textContent;
    if (editOnly) {
      $("project-title").textContent = tr("cat_edit_ready");
      $("project-note").textContent = tr("cat_edit_tip");
    }
    $("project-note").hidden = (!!review && !recovery) || (running && state.desktop && !queued);
    const progress = $("project-progress");
    progress.hidden = !running;
    if (counter?.total) {
      progress.max = counter.total;
      progress.value = counter.done;
    } else progress.removeAttribute("value");
    const elapsed = job.queue?.elapsed;
    const now = queued && job.queue?.position ? tr("task_position") + " #" + job.queue.position
      : step + count + (elapsed ? " · " + tr("task_elapsed") + " " + formatTime(elapsed).split(".")[0] : "");
    $("project-step").textContent = running ? now : silent
      ? tr(status.narration_status === "no_grounded_narration" ? "task_no_evidence" : "task_planned") : "";
    $("project-details").hidden = running || !failed || !last?.error;
    $("project-error").textContent = failed ? last?.error || "" : "";
    $("project-pane").dataset.state = running ? "busy" : failed || qa === "fail" ? "failed" : ready && qa === "pass" ? "done" : "idle";
    $("continue-btn").disabled = !!chat.plan || chat.busy;
    $("continue-btn").hidden = running || (recovery && !!job.task?.revision) || (!pending.length && qa !== "fail");
    $("continue-btn").textContent = tr(silent && pending.length ? "task_original" : review ? "approve" : "continue_job");
    $("download-edit").hidden = !editOnly;
    if (editOnly) $("download-edit").href = authedUrl(job.source_url);
    $("report-btn").hidden = running || !["fail", "warn"].includes(qa);
    const download = $("download-video");
    download.hidden = $("locate-btn").hidden = $("output-path").hidden = !ready;
    if (!ready) download.removeAttribute("href");
    else {
      download.href = authedUrl(job.final_url);
      const path = status.artifacts?.output || "";
      download.download = path.split("/").pop() || "video.mp4";
      $("output-path").textContent = path.length > 55 ? "…/" + path.split("/").slice(-2).join("/") : path;
      $("output-path").title = path;
    }
  }

  function manualChangesPending() {
    return !!$("manual-line").value?.trim() || savedForms.segment !== formValues(segmentFields)
      || savedForms.cues !== JSON.stringify(state.cuesDraft)
      || [...baseline].some(([key, value]) => fieldValue(key) !== value.display);
  }

  function mayLeave() {
    if (!state.job) return true;
    const dirty = manualChangesPending() || !!chat.plan || !!$("chat-input").value?.trim();
    return !dirty || window.confirm(tr("discard"));
  }

  // Conversation is optional, scoped to this tab and never a source of project state.
  const conversations = new Map();
  const chat = { queued: null, previous: [], stages: [], number: 0, turns: [], history: [], plan: null, version: 0, busy: false, linePrefix: "" };

  function discardPlan() {
    chat.plan = null;
    chat.previous = [];
    chat.stages = [];
    chat.number = 0;
    $("continue-btn").disabled = $("rewrite-empty").disabled = chat.busy;
    $("chat-save").hidden = false;
    $("chat-proposal").hidden = true;
    $("chat-auto-option").hidden = !canAutoEdit();
    $("chat-diff").textContent = "";
    $("chat-info").textContent = "";
  }

  function renderChatSend() {
    const button = $("chat-send");
    const idle = state.job?.runtime_state === "idle";
    const available = idle ? state.job?.status?.artifacts?.script || state.job?.tools : state.runId;
    const empty = !($("chat-input").value || "").trim();
    button.disabled = chat.busy || (!chat.queued && (!available || (!idle && empty)));
    button.textContent = tr(chat.queued ? "chat_unqueue" : idle ? "chat_send" : "chat_queue");
    $("chat-input").readOnly = !!chat.queued;
  }

  function cancelQueuedChat() {
    if (!chat.queued) return;
    chat.queued = null;
    $("chat-pending").textContent = tr("chat_pending");
    renderChatSend();
  }

  function chatBusy(busy) {
    chat.busy = busy;
    $("continue-btn").disabled = $("rewrite-empty").disabled = !!chat.plan || busy;
    for (const id of ["chat-save","chat-render","chat-discard","chat-clear","chat-back"]) $(id).disabled = busy;
    renderChatSend();
  }

  function switchConversation(jobId) {
    if (state.jobId && chat.turns.length) {
      if (chat.plan) dropDraft();
      conversations.set(state.jobId, {turns: chat.turns, history: chat.history});
      if (conversations.size > 12) conversations.delete(conversations.keys().next().value);
    }
    const resume = conversations.get(jobId);
    conversations.delete(jobId);
    clearChat();
    if (resume) {
      for (const [author, text] of resume.turns) chatMessage(author, text);
      chat.history = resume.history;
    }
  }

  function dropDraft() {
    discardPlan();
    chat.history = [];
    chatMessage("assistant", tr("draft_reset"));
  }

  function clearChat() {
    $("chat-auto").checked = false;
    cancelQueuedChat();
    chat.version++;
    chat.turns = [];
    chat.history = [];
    chat.linePrefix = "";
    $("chat-history").textContent = "";
    $("chat-info").textContent = "";
    $("chat-input").value = "";
    discardPlan();
    chatBusy(false);
  }

  function chatMessage(author, text) {
    const row = document.createElement("div");
    const label = document.createElement("strong");
    label.textContent = author === "user" ? tr("chat_user") : "ReachReel";
    const message = document.createElement("div");
    message.textContent = text;
    row.className = "chat-turn " + author;
    row.append(label, message);
    $("chat-history").appendChild(row);
    $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight;
    chat.turns.push([author, text]);
    if (chat.turns.length > 24) {
      chat.turns.shift();
      $("chat-history").firstElementChild?.remove();
    }
    chat.history.push((author + ": " + text).slice(0, 2000));
    chat.history = chat.history.slice(-6);
  }

  function editSummary(plan, saved = false) {
    const parts = plan.kind === "combined" ? [plan.lines, plan.settings] : [plan];
    return parts.flatMap(part => Object.entries(part.after).map(([key, value]) => {
      const line = part.kind === "lines";
      const label = line ? tr("chat_line") + " #" + key : tr("chat_" + key);
      const display = n => !line && key.endsWith("_volume") ? Math.round(n * 100) + "%" : n;
      const original = display(part.before[key]);
      if (saved) return label + " · " + original + " → " + display(value);
      return label + "\n" + tr("chat_before") + " · " + original
        + "\n" + tr("chat_after") + " · " + display(value);
    })).join(saved ? "\n" : "\n\n");
  }

  function previewPlan(result, restore = false) {
    const plan = result.proposal;
    if (!plan) return;
    if (!restore) {
      if (chat.plan) {
        chat.previous.push({proposal: chat.plan, stages: chat.stages});
        if (chat.previous.length > 5) chat.previous.shift();
      }
      chat.number++;
    }
    chat.plan = plan;
    chat.stages = result.stages;
    $("chat-version").textContent = tr("draft_label") + " " + chat.number;
    $("chat-back").hidden = !chat.previous.length;
    const produce = plan.kind === "produce";
    $("chat-save").hidden = produce;
    $("chat-diff").textContent = produce ? tr("chat_rebuild") : editSummary(plan);
    $("chat-stages").textContent = tr("chat_stages") + " · " + result.stages.map(s => tr("step_" + s)).join(" → ");
    $("chat-proposal").hidden = false;
    $("chat-auto-option").hidden = true;
    $("chat-scroll").scrollTop = Math.max(0, $("chat-proposal").offsetTop - 12);
    chat.history.push(("preview: " + JSON.stringify(plan.after ?? (produce ? result.stages : {lines:plan.lines.after, settings:plan.settings.after}))).slice(0, 2000));
    chat.history = chat.history.slice(-6);
  }

  async function askStudio(event) {
    event.preventDefault();
    if (chat.queued) return cancelQueuedChat();
    const message = $("chat-input").value.trim();
    if (!message || !state.jobId || chat.busy || $("chat-send").disabled) return;
    if (state.job.runtime_state !== "idle") {
      if (!state.runId) return;
      chat.queued = {job:state.jobId, run:state.runId, message:$("chat-input").value};
      $("chat-pending").textContent = tr("chat_queued");
      renderChatSend();
      return;
    }
    const id = state.jobId;
    const version = ++chat.version;
    const history = chat.history.slice(-6);
    const revision = state.job?.tools?.revision;
    const draft = chat.plan?.kind === "produce" ? null : chat.plan;
    const auto = !chat.plan && $("chat-auto").checked && canAutoEdit();
    chatMessage("user", message);
    $("chat-input").value = "";
    $("chat-info").textContent = tr("chat_thinking");
    chatBusy(true);
    try {
      const request = () => api("/api/jobs/" + encodeURIComponent(id) + "/chat", {
        method: "POST", body: {message, history, ui_language: state.lang, ...(draft ? {draft} : {})},
      });
      let result;
      try {
        result = await request();
      } catch (error) {
        // Only replay a read-only suggestion after a lost connection, never a write.
        if (!(error instanceof TypeError) || chat.version !== version || state.jobId !== id
            || state.job?.runtime_state !== "idle" || state.job?.tools?.revision !== revision) throw error;
        result = await request();
      }
      if (version !== chat.version) return;
      $("chat-info").textContent = "";
      if (state.job?.runtime_state !== "idle" || state.job?.tools?.revision !== revision) {
        $("chat-info").textContent = tr("draft_stale");
        if (!$("chat-input").value) $("chat-input").value = message;
        chat.history = history;
        return;
      }
      if (result.reset_draft) return dropDraft();
      if (result.action === "tasks" && taskCenter) {
        chatMessage("assistant", tr("tool_tasks"));
        taskCenter.open("", result.direction);
        return;
      }
      if (result.action && projectTools) {
        chatMessage("assistant", tr("tool_proposal") + " · " + tr("tool_" + result.action));
        if (systemTools?.sections.includes(result.action)) systemTools.open(result.action, result.direction);
        else projectTools.open(result.action, result.direction, result.revision, result.options);
        return;
      }
      const apply = auto && $("chat-auto").checked && result.proposal && state.jobId === id
        && canAutoEdit() && $("studio").dataset.view !== "start";
      if (apply && !manualChangesPending()) {
        previewPlan(result);
        chatBusy(false);
        await applyPlan(true, true);
        return;
      }
      chatMessage("assistant", result.proposal ? tr("chat_proposed") : result.reply);
      if (apply) $("chat-info").textContent = tr("chat_manual");
      if (state.job?.runtime_state === "idle") previewPlan(result);
    } catch (error) {
      if (version !== chat.version) return;
      chat.history = history;
      $("chat-info").textContent = error.message;
      if (!$("chat-input").value) $("chat-input").value = message;
    } finally {
      if (version === chat.version) chatBusy(false);
    }
  }

  async function applyPlan(render, automatic = false) {
    if (!chat.plan || chat.busy || state.job?.runtime_state !== "idle") return;
    const plan = chat.plan;
    if (plan.kind === "produce") {
      if (!render || manualChangesPending()) {
        $("chat-info").textContent = tr("chat_manual");
        return;
      }
      const id = state.jobId, version = ++chat.version;
      chatBusy(true);
      try {
        const result = await api("/api/jobs/" + encodeURIComponent(id) + "/stages", {
          method:"POST", body:{stages:"produce", start:plan.start, revision:plan.revision, asr:$("asr-select").value},
        });
        if (version !== chat.version || state.jobId !== id) return;
        discardPlan();
        chatMessage("assistant", result.stages.map(stage => tr("step_" + stage)).join(" → "));
        await loadJob(id, {keepSelection:true, automatic:true});
      } catch (error) {
        if (chat.version === version) {
          $("chat-auto").checked = false;
          $("chat-info").textContent = error.message;
        }
      } finally {
        if (chat.version === version) chatBusy(false);
      }
      return;
    }
    const lines = plan.kind === "lines" ? plan : plan.lines;
    const settings = plan.kind === "settings" ? plan : plan.settings;
    const lineConflict = lines && Object.hasOwn(lines.after, state.selectedSegId)
      && savedForms.segment !== formValues(segmentFields);
    const dirtyKeys = Object.keys(settings?.after ?? {}).filter(key =>
      baseline.has(key) && fieldValue(key) !== baseline.get(key).display);
    if (lineConflict || dirtyKeys.length) {
      $("chat-info").textContent = tr("save_draft");
      selectPanel(true);
      const tab = lineConflict ? "segment" : dirtyKeys.some(key => Object.hasOwn(styleFields, key)) ? "subtitles" : "mix";
      document.querySelector('.tab-btn[data-tab="' + tab + '"]').click();
      return;
    }
    $("chat-info").textContent = "";
    const version = ++chat.version;
    const path = "/api/jobs/" + encodeURIComponent(state.jobId);
    chatBusy(true);
    try {
      const result = lines
        ? await api(path + "/revise-narration", {method: "POST", body: {
            before: lines.before, after: lines.after,
            ...(settings ? {changes: settings.after, expected: settings.expected} : {}),
          }})
        : await api(path + "/settings", {method: "PUT", body: {...settings.after, _expected: settings.expected}});
      if (chat.version !== version) return;
      const summary = editSummary(plan, true);
      discardPlan();
      if (!setJobDetail(result.job) || state.job?.runtime_state !== "idle") {
        $("chat-auto").checked = false;
        $("chat-info").textContent = tr("draft_stale");
        return;
      }
      chatMessage("assistant", automatic ? tr("chat_saved_diff") + "\n" + summary
        : tr(render ? "chat_applied" : "chat_continue"));
      if (render) $("apply-btn").click();
    } catch (error) {
      if (chat.version === version) {
        $("chat-auto").checked = false;
        $("chat-info").textContent = error.message;
      }
    } finally {
      if (chat.version === version) chatBusy(false);
    }
  }

  function bindChat() {
    $("chat-input").addEventListener("input", renderChatSend);
    $("chat-form").addEventListener("submit", askStudio);
    $("chat-input").addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.isComposing || event.shiftKey) return;
      event.preventDefault();
      $("chat-form").requestSubmit();
    });
    document.querySelectorAll("#chat-prompts button").forEach(button => {
      button.addEventListener("click", () => {
        $("chat-input").value = button.textContent;
        $("chat-input").focus();
      });
    });
    $("chat-back").addEventListener("click", () => {
      if (chat.busy || !chat.previous.length || state.job?.runtime_state !== "idle") return;
      chat.number--;
      chat.history = [];
      chatMessage("assistant", tr("draft_restored") + " " + chat.number);
      previewPlan(chat.previous.pop(), true);
      $("chat-info").textContent = "";
    });
    $("chat-clear").addEventListener("click", clearChat);
    $("chat-discard").addEventListener("click", dropDraft);
    $("chat-save").addEventListener("click", () => applyPlan(false));
    $("chat-render").addEventListener("click", () => applyPlan(true));
  }

  function bindDiagnostics() {
    const dialog = $("doctor-dialog");
    const retry = $("doctor-retry");
    const list = $("doctor-list");
    const summary = $("doctor-summary");
    async function checkEnvironment() {
      if (retry.disabled) return;
      retry.disabled = true;
      summary.textContent = tr("doctor_checking");
      list.textContent = "";
      try {
        const report = await api("/api/doctor?ui_language=" + encodeURIComponent(state.lang));
        const severity = row => row.ok ? 2 : row.required ? 0 : 1;
        const checks = report.checks.slice().sort((a, b) => severity(a) - severity(b));
        const missing = checks.filter(row => row.required && !row.ok);
        summary.textContent = missing.length ? tr("doctor_attention") + " · " + missing.length : tr("doctor_ready");
        for (const check of checks) {
          const row = document.createElement("div");
          row.className = "check-row";
          row.dataset.level = check.status;
          const badge = document.createElement("span");
          badge.textContent = tr(check.ok ? "doctor_ok" : check.required ? "doctor_required" : "doctor_optional");
          const label = document.createElement("strong");
          label.textContent = check.label;
          const detail = document.createElement("p");
          detail.textContent = check.value;
          row.append(badge, label, detail);
          if (!check.ok && check.hint) {
            const hint = document.createElement("code");
            hint.textContent = check.hint;
            row.appendChild(hint);
          }
          list.appendChild(row);
        }
      } catch {
        summary.textContent = tr("doctor_error");
      } finally {
        retry.disabled = false;
      }
    }
    $("doctor-open").addEventListener("click", () => {
      dialog.showModal();
      return checkEnvironment();
    });
    $("doctor-close").addEventListener("click", () => dialog.close());
    retry.addEventListener("click", checkEnvironment);
  }

  function canChooseProfile() {
    return $("studio").dataset.catalog !== "open" && $("studio").dataset.view === "start"
      && !$("import-form").hidden && !importing;
  }

  let voiceCenter = null;

  function openVoices(section, trigger = document.activeElement) {
    systemTools?.close();
    if ($("voice-workspace").hidden) {
      voiceTrigger = trigger;
      projectTools?.hide();
      for (const id of ["project-video", "video-player", "cat-video"]) $(id).pause();
    }
    $("studio").dataset.voices = "open";
    $("voice-workspace").hidden = false;
    $("voice-hub").setAttribute("aria-pressed", "true");
    for (const id of ["voice-details", "voice-design", "voice-clone"]) {
      if (id !== section) $(id).querySelector("audio")?.pause();
      $(id).hidden = id !== section || (id === "voice-details" && !$("voice-details-title").textContent);
    }
    if (voiceCenter) voiceCenter.onOpen(section);
    renderProfiles();
    renderNavigation();
  }

  let voiceTrigger;
  function closeVoices(restore = false) {
    if ($("voice-workspace").hidden !== false) return;
    voiceCenter?.stopMic(false);
    for (const audio of $("voice-workspace").querySelectorAll("audio")) audio.pause();
    $("studio").dataset.voices = "";
    $("voice-workspace").hidden = true;
    $("voice-hub").setAttribute("aria-pressed", "false");
    renderNavigation();
    if (restore) (voiceTrigger?.getClientRects().length ? voiceTrigger : $("voice-hub")).focus();
  }

  function showProfiles() {
    openVoices("voice-details");
  }

  function renderProfiles() {
    const list = $("profiles-list");
    list.textContent = "";
    const selectable = canChooseProfile();
    $("profiles-context").textContent = tr(selectable
      ? (batchMode ? "profiles_batch" : "profiles_single") : "profiles_readonly");
    const select = $("voice-profile");
    for (const option of select.options) {
      if (!selectable && !option.value) continue;
      const profile = document.createElement(selectable ? "button" : "p");
      profile.textContent = option.textContent;
      if (selectable) {
        profile.className = "btn";
        profile.setAttribute("aria-pressed", String(option.selected));
        profile.addEventListener("click", () => {
          select.value = option.value;
          $("creation-options").open = true;
          closeVoices(true);
        });
      }
      const row = document.createElement("div");
      row.className = "voice-profile-row";
      row.appendChild(profile);
      if (option.value && voiceCenter) {
        const isDef = voiceCenter.getDefaultProfile() === option.value;
        const defBtn = document.createElement("button");
        defBtn.type = "button";
        defBtn.className = "btn compact" + (isDef ? " primary" : "");
        defBtn.textContent = isDef ? (String(state.lang || "zh").startsWith("zh") ? "当前默认" : "Default") : (String(state.lang || "zh").startsWith("zh") ? "设为默认" : "Set Default");
        defBtn.disabled = isDef;
        defBtn.addEventListener("click", async () => {
          await voiceCenter.saveDefaultProfile(option.value);
          renderProfiles();
        });
        row.appendChild(defBtn);
      }
      if (option.value && projectTools) row.appendChild(projectTools.detailButton(option.value));
      list.appendChild(row);

    }
    if (select.options.length === 1) {
      const empty = document.createElement("p");
      empty.textContent = tr($("profiles-error").hidden ? "profiles_empty" : "profiles_error");
      list.appendChild(empty);
    }
  }

  function addProfile(profile) {
    const option = document.createElement("option");
    option.value = profile.name;
    option.textContent = profile.name + " · " + profile.engine;
    $("voice-profile").appendChild(option);
  }

  async function loadProfiles() {
    try {
      const {profiles = []} = await api("/api/voice-profiles");
      const select = $("voice-profile"), current = select.value;
      while (select.options.length > 1) select.remove(1);
      profiles.forEach(addProfile);
      if (profiles.some(profile => profile.name === current)) select.value = current;
      for (const draft of importDrafts.values()) {
        if (!profiles.some(profile => profile.name === draft.voice)) draft.voice = "";
      }
      $("profiles-error").hidden = true;
      if ($("voice-workspace").hidden === false) renderProfiles();
    } catch {
      $("profiles-error").hidden = false;
      if ($("voice-workspace").hidden === false) renderProfiles();
    }
  }

  function bindProfiles() {
    if (typeof window.bindVoiceCenter === "function") {
      voiceCenter = window.bindVoiceCenter({ state, api, showToast, openVoices, closeVoices, loadProfiles });
    }
    const audio = $("voice-preview");
    let saving = false;
    $("voice-hub").addEventListener("click", () => $("voice-workspace").hidden ? showProfiles() : closeVoices(true));
    if ($("top-voices")) {
      $("top-voices").addEventListener("click", () => $("voice-hub").click());
    }
    if ($("top-settings")) {
      $("top-settings").addEventListener("click", () => $("system-open").click());
    }
    $("profiles-close").addEventListener("click", () => closeVoices(true));
    $("profiles-create").addEventListener("click", openClone);
    let initialized = false;
    function openClone() {
      $("voice-create").textContent = tr(canChooseProfile() ? "save_voice" : "save_profile_only");
      if (!initialized) {
        $("profile-lang").value = $("video-lang").value || state.importOptions?.fixed_language || (state.lang === "en" ? "en" : "zh");
        initialized = true;
      }
      $("profile-text").required = $("profile-engine").value === "qwen3";
      openVoices("voice-clone");
    }
    $("clone-btn").addEventListener("click", openClone);
    $("profile-engine").addEventListener("change", () => {
      $("profile-text").required = $("profile-engine").value === "qwen3";
    });
    $("voice-close").addEventListener("click", showProfiles);
    function releaseAudio() {
      audio.pause();
      if (audio.src) URL.revokeObjectURL(audio.src);
      audio.removeAttribute("src");
      audio.hidden = true;
    }
    function resetClone() {
      releaseAudio();
      $("voice-form").reset();
      renderFilePicker("voice-file");
      $("profile-text").required = $("profile-engine").value === "qwen3";
      $("voice-error").hidden = true;
      initialized = false;
    }
    $("voice-file").addEventListener("change", () => {
      $("voice-error").hidden = true;
      releaseAudio();
      const file = $("voice-file").files[0];
      if (!file) return;
      audio.src = URL.createObjectURL(file);
      audio.hidden = false;
      $("voice-permission").checked = false;
    });
    $("voice-form").addEventListener("submit", async event => {
      event.preventDefault();
      const file = $("voice-file").files[0];
      const hasRec = Boolean(voiceCenter?.hasRecordedAudio());
      if (saving) return;
      if (!file && !hasRec) {
        $("voice-error").textContent = tr("recording_required");
        $("voice-error").hidden = false;
        $("voice-file-pick").focus();
        return;
      }
      const importTarget = canChooseProfile() ? {multiple:batchMode, file:selectedVideo, batch} : null;
      const body = {
        name: $("profile-name").value, voice_engine: $("profile-engine").value,
        speed: $("profile-speed").valueAsNumber, pitch: $("profile-pitch").valueAsNumber,
        reference_text: $("profile-text").value.trim(), content_language: $("profile-lang").value,
        voice_polish: $("profile-polish")?.value || "crisp",
        authorized: $("voice-permission").checked,
      };
      $("voice-error").hidden = true;
      saving = $("voice-create").disabled = $("voice-close").disabled = true;
      $("voice-create").textContent = tr("voice_saving");
      try {
        if (hasRec && !file) {
          const dur = voiceCenter.getRecordedDuration();
          if (dur < 5 || dur > 18) throw new Error(tr("voice_invalid"));
          body.pcm = await voiceCenter.getRecordedPcmBase64();
        } else {
          if (file.size > 24 * 1024 * 1024) throw new Error(tr("voice_invalid"));
          // Decode only in the browser. Never send a container, filename or media URL.
          const context = new OfflineAudioContext(1, 1, 24000);
          const decoded = await context.decodeAudioData(await file.arrayBuffer());
          if (decoded.duration < 5 || decoded.duration > 18) throw new Error(tr("voice_invalid"));
          const mono = new Float32Array(decoded.length);
          for (let c = 0; c < decoded.numberOfChannels; c++) {
            const samples = decoded.getChannelData(c);
            for (let i = 0; i < mono.length; i++) mono[i] += samples[i] / decoded.numberOfChannels;
          }
          const pcm = new DataView(new ArrayBuffer(mono.length * 2));
          mono.forEach((v, i) => pcm.setInt16(i * 2, Math.max(-1, Math.min(1, v)) * 32767, true));
          body.pcm = await fileToBase64(new Blob([pcm]));
        }
        const profile = await api("/api/voice-profiles", {method: "POST", body});
        addProfile(profile);
        if ($("voice-set-default")?.checked && voiceCenter) {
          await voiceCenter.saveDefaultProfile(profile.name);
        }
        const select = importTarget && canChooseProfile() && importTarget.multiple === batchMode &&
          (batchMode ? importTarget.batch === batch : importTarget.file === selectedVideo);
        if (select) {
          $("voice-profile").value = profile.name;
          $("creation-options").open = true;
        }
        voiceCenter?.clearRecorded();
        resetClone();
        if (!$("voice-workspace").hidden && !$("voice-clone").hidden) {
          if (select) closeVoices(true);
          else showProfiles();
        }
        window.dispatchEvent(new CustomEvent("reachreel:voices-updated"));
        showToast(tr(select ? "voice_created" : "profile_saved"));
      } catch (error) {
        $("voice-error").textContent = error instanceof DOMException ? tr("voice_invalid") : error.message;
        $("voice-error").hidden = false;
      } finally {
        saving = $("voice-create").disabled = $("voice-close").disabled = false;
        $("voice-create").textContent = tr("save_voice");
      }
    });
  }

  const filePickers = ["import-file", "seg-audio-file", "voice-file"];
  const editFormats = {
    timeline: ".xml,.fcpxml", subtitles: ".srt", script: ".json,.md", cuts: ".json",
    narration: "audio/*", bgm: "audio/*",
  };
  let importingEdit = false;

  function renderFilePicker(id) {
    const input = $(id);
    const file = input.files?.[0];
    const label = $(id + "-name");
    label.textContent = file?.name || tr("no_file");
    label.title = file?.name || "";
    $(id + "-pick").parentElement?.classList.toggle("has-file", !!file);
    if (id === "import-file") {
      $("import-dryrun-btn").disabled = $("import-run-btn").disabled = !file || importingEdit;
      $("import-kind").disabled = $("import-file-pick").disabled = importingEdit;
    }
    if (id === "seg-audio-file") $("seg-upload-audio-btn").disabled = !file;
  }

  function showImportResult(value, error = false) {
    const box = $("import-result");
    box.hidden = !value;
    box.textContent = value;
    box.classList.toggle("problem", error);
  }

  function clearEditFile() {
    $("import-file").value = "";
    $("import-file").accept = editFormats[$("import-kind").value] || "";
    showImportResult("");
    renderFilePicker("import-file");
  }

  function openEditImport(kind) {
    showAdjustment("mix");
    if (kind && kind !== $("import-kind").value) {
      $("import-kind").value = kind;
      clearEditFile();
    }
    $("import-heading").scrollIntoView({block:"start"});
    $(kind ? "import-file-pick" : "import-kind").focus({preventScroll:true});
  }

  function clearNarration() {
    $("manual-narration").hidden = true;
    $("manual-line").value = "";
    $("manual-error").textContent = "";
  }

  async function submitNarration(event) {
    event.preventDefault();
    const text = $("manual-line").value.trim(), job = state.job;
    if (!text || !job?.status?.narration_status || !job.scenes?.length || importingEdit) return;
    const segments = [{id:1, scene_ids:job.scenes.map(scene => scene.id), text}];
    const payload = JSON.stringify({segments});
    importingEdit = $("manual-save").disabled = true;
    $("manual-error").textContent = "";
    try {
      const result = await api(`/api/jobs/${encodeURIComponent(job.id)}/import`, {
        method:"POST", body:{kind:"script", filename:"script.json", dry_run:false,
          content_base64:await fileToBase64(new Blob([payload], {type:"application/json"}))},
      });
      if (state.jobId !== job.id) return;
      clearNarration();
      setJobDetail(result.job, {keepSelection:true});
      $("continue-btn").focus();
    } catch (error) {
      if (state.jobId === job.id) $("manual-error").textContent = error.message;
    } finally {
      importingEdit = $("manual-save").disabled = false;
      renderFilePicker("import-file");
    }
  }

  async function runImport(dryRun) {
    const file = $("import-file").files?.[0];
    const jobId = state.jobId, kind = $("import-kind").value;
    if (!file || !jobId || importingEdit) return;
    const format = editFormats[kind];
    if (format && format !== "audio/*" && !format.split(",").some(ext => file.name.toLowerCase().endsWith(ext))) {
      showImportResult(tr("import_type_error"), true);
      return;
    }
    importingEdit = true;
    renderFilePicker("import-file");
    showImportResult(tr(dryRun ? "import_checking" : "import_saving"));
    try {
      const content_base64 = await fileToBase64(file);
      if (state.jobId !== jobId) return;
      const res = await api(`/api/jobs/${encodeURIComponent(jobId)}/import`, {
        method: "POST", body: {kind, filename:file.name, content_base64, dry_run:dryRun},
      });
      if (state.jobId !== jobId) return;
      if (!dryRun && res.job) {
        setJobDetail(res.job, {keepSelection:true});
        clearEditFile();
      }
      const pending = (res.affected_stages || []).map(stage => tr("step_" + stage));
      const lines = [tr(dryRun ? "import_checked" : "import_done") + " · " + file.name];
      if (pending.length) lines.push(tr("import_pending") + " · " + pending.join(" → "));
      showImportResult([...lines, ...(res.warnings || [])].join("\n"));
    } catch (err) {
      if (state.jobId === jobId) showImportResult(err.message, true);
    } finally {
      importingEdit = false;
      renderFilePicker("import-file");
    }
  }

  function bindFilePickers() {
    for (const id of filePickers) {
      $(id + "-pick").addEventListener("click", () => $(id).click());
      $(id).addEventListener("change", () => {
        if (id === "import-file") showImportResult("");
        renderFilePicker(id);
      });
    }
    $("import-kind").addEventListener("change", clearEditFile);
    $("import-file").accept = editFormats[$("import-kind").value] || "";
    $("import-dryrun-btn").addEventListener("click", () => runImport(true));
    $("import-run-btn").addEventListener("click", () => runImport(false));
  }

  function attachBatch(files) {
    if (importing) return;
    if (!batchMode) {
      const brief = $("video-brief").value;
      switchImport(true);
      if (!$("video-brief").value) $("video-brief").value = brief;
    }
    scanFiles(files);
  }

  function bindComposer() {
    const pane = $("import-pane"), media = $("focus-media");
    function expandMedia(open) {
      media.hidden = !open;
      $("focus-add").setAttribute?.("aria-expanded", String(open));
    }
    $("focus-more").onclick = () => {
      const more = $("focus-more");
      more.setAttribute("aria-expanded", String(more.getAttribute("aria-expanded") !== "true"));
    };
    $("focus-add").onclick = () => expandMedia(media.hidden);
    $("focus-options").onclick = () => {
      const open = $("studio").dataset.options !== "open";
      $("studio").dataset.options = open ? "open" : "";
      $("focus-options").setAttribute?.("aria-expanded", String(open));
      $("creation-options").open = open;
      expandMedia(false);
    };
    $("focus-script").onclick = () => {
      scriptOpen = $("focus-script").getAttribute("aria-expanded") !== "true";
      $("focus-script").setAttribute("aria-expanded", String(scriptOpen));
    };
    for (const [id, target] of Object.entries({
      "focus-pick":"video-file", "focus-single":"video-file", "focus-many":"batch-files",
      "focus-folder":"folder-files", "focus-catalog":"catalog-open",
    })) $(id).onclick = () => {
      expandMedia(false);
      $(target).click();
    };
    $("video-brief").addEventListener("keydown", event => {
      // Batch writers require an explicit choice between analysis and production.
      if (batchMode || $("studio").dataset.mode !== "ai") return;
      if (event.isComposing || event.key !== "Enter" || event.shiftKey || importing) return;
      event.preventDefault();
      if (!$("generate-btn").disabled) $("import-form").requestSubmit();
      else if (!selectedVideo) $("video-file").click();
    });
    pane.addEventListener("keydown", event => {
      if (event.key === "Escape" && !media.hidden) {
        expandMedia(false);
        $("focus-add").focus();
      }
    });
    pane.addEventListener("dragover", event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      pane.classList.add("dragging");
    });
    pane.addEventListener("dragleave", event => {
      if (!pane.contains(event.relatedTarget)) pane.classList.remove("dragging");
    });
    pane.addEventListener("drop", event => {
      const files = event.dataTransfer.files;
      if (!files.length) return;
      event.preventDefault();
      pane.classList.remove("dragging");
      if (importing) return;
      expandMedia(false);
      if (batchMode || files.length > 1) attachBatch(files);
      else selectVideo(files);
    });
  }

  function bindImport() {
    bindComposer();
    const drop = $("drop-video");
    drop.addEventListener("click", () => $(batchMode ? "batch-files" : "video-file").click());
    $("video-file").addEventListener("change", event => {
      if (event.target.files.length) {
        if (batchMode || $("studio").dataset.view !== "start") switchImport(false);
        selectVideo(event.target.files);
      }
      event.target.value = "";
    });
    drop.addEventListener("dragover", event => {
      event.preventDefault();
      drop.classList.add("dragging");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("dragging"));
    drop.addEventListener("drop", event => {
      event.preventDefault();
      drop.classList.remove("dragging");
      if (batchMode) scanFiles(event.dataTransfer.files);
      else selectVideo(event.dataTransfer.files);
    });
    $("review-first").addEventListener("change", renderImport);
    $("import-form").addEventListener("submit", createProject);
    $("new-btn").addEventListener("click", () => switchImport(false));
    $("return-btn").addEventListener("click", () => {
      closeVoices();
      systemTools?.close();
      showView("project");
    });
    $("overview-btn").addEventListener("click", () => switchMode("ai"));
    $("advanced-btn").addEventListener("click", () => switchMode("pro"));
    $("report-btn").addEventListener("click", () => {
      selectPanel(true);
      document.querySelector('.tab-btn[data-tab="qa"]').click();
    });
    $("tune-voice").addEventListener("click", () => {
      selectPanel(true);
      document.querySelector('.tab-btn[data-tab="segment"]').click();
      $("seg-voice").focus();
    });
    $("locate-btn").addEventListener("click", () => $("reveal-btn").click());
    $("manual-open").addEventListener("click", () => {
      $("manual-open").hidden = true;
      $("manual-narration").hidden = false;
      $("manual-line").focus();
    });
    $("manual-cancel").addEventListener("click", () => {
      clearNarration();
      $("manual-open").hidden = false;
      $("manual-open").focus();
    });
    $("manual-narration").addEventListener("submit", submitNarration);
    $("import-empty").addEventListener("click", () => openEditImport("script"));
    $("rewrite-empty").addEventListener("click", () => projectTools?.open("script"));
    $("continue-btn").addEventListener("click", () => $("apply-btn").click());
  }

  function bindEvents() {
    systemTools = window.bindSystemTools?.({
      $, tr, state, api, loadJob, uploadVideo, renderNavigation,
      current: () => {
        if ($("studio").dataset.catalog === "open") return [];
        if ($("studio").dataset.view !== "start") return state.jobId ? [{id: state.jobId}] : [];
        if (batchMode) return batch.filter(item => item.id
          ? item.produce && item.status === "analyzed" && matchesBatchSearch(item) : item.checked);
        return selectedVideo ? [{file: selectedVideo}] : [];
      },
    });
    projectTools = window.bindStudioTools?.({
      $, tr, state, api, authedUrl, loadJob, showProfiles, openVoices, closeVoices, loadProfiles, selectPanel, showSidebar,
      hasDraft: () => !!chat.plan || savedForms.segment !== formValues(segmentFields)
        || savedForms.cues !== JSON.stringify(state.cuesDraft)
        || [...baseline].some(([key, value]) => fieldValue(key) !== value.display),
    });
    const catalog = window.bindStudioCatalog?.({
      $, state, tr, api, authedUrl, renderNavigation, openProject, closeVoices: () => { closeVoices(); systemTools?.close(); },
      scanStatus: key => taskCenter?.scanStatus(key),
      async refresh() {
        state.jobs = (await api("/api/jobs")).jobs;
        renderJobSelector();
        taskCenter?.update();
      },
    });
    taskCenter = window.bindStudioTasks?.({
      $, tr, state, api, jobStatus, loadJob, syncBatch, openProject, formatTime,
      busy: () => importing, dirty: () => chat.busy || !!chat.plan || !!$("chat-input").value.trim()
        || savedForms.segment !== formValues(segmentFields) || savedForms.cues !== JSON.stringify(state.cuesDraft)
        || [...baseline].some(([key, value]) => fieldValue(key) !== value.display),
    });
    bindWorkspace();
    bindMonitor();
    bindBatch();
    bindProfiles();
    bindDiagnostics();
    bindImport();
    bindFilePickers();
    bindChat();
    $("auth-submit-btn").addEventListener("click", async () => {
      const tok = $("auth-token-input").value.trim();
      if (!tok) return;
      state.token = tok;
      rememberToken(tok);
      await bootstrap();
    });

    $("ui-language").addEventListener("change", event => {
      const language = event.target.value;
      if (!Object.hasOwn(I18N, language) || language === state.lang) return;
      state.lang = language;
      if (state.desktop) window.webkit?.messageHandlers.desktop.postMessage({language});
      try { localStorage.setItem(languagePreference, language); } catch {}
      applyI18n();
      projectTools?.localize();
      systemTools?.localize();
      if ($("voice-workspace").hidden === false) renderProfiles();
      renderImport();
      renderStatusPills();
      if ($("studio").dataset.catalog === "open") catalog.localize();
    });

    $("job-select").addEventListener("change", event => {
      const id = event.target.value;
      event.target.value = state.jobId || "";
      openProject(id);
    });
    $("refresh-btn").addEventListener("click", async () => {
      if (batchMode && $("studio").dataset.view === "start" && batch.some(item => item.id)) {
        await refreshQueue();
        return;
      }
      try {
        const result = await api("/api/jobs");
        state.jobs = result.jobs;
        renderJobSelector(result.pinned_job);
        if (state.jobId) await loadJob(state.jobId, {keepSelection: true, automatic: true});
      } catch (error) { showToast(error.message); }
    });
    $("reveal-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      await api(`/api/jobs/${encodeURIComponent(state.jobId)}/reveal`, { method: "POST" });
    });

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-tab");
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
        updateSubtitleOverlay();
      });
    });

    // Player controls
    const video = $("video-player");
    video.addEventListener("timeupdate", updateTimecode);
    video.addEventListener("play", () => ($("play-btn").textContent = "⏸"));
    video.addEventListener("pause", () => ($("play-btn").textContent = "▶"));

    $("play-btn").addEventListener("click", () => {
      if (video.paused) video.play();
      else video.pause();
    });
    $("step-back-btn").addEventListener("click", () => seekVideo((video.currentTime || 0) - 1));
    $("step-fwd-btn").addEventListener("click", () => seekVideo((video.currentTime || 0) + 1));
    $("rate-select").addEventListener("change", (e) => {
      video.playbackRate = parseFloat(e.target.value) || 1;
    });
    for (const id of ["story-captions","timeline-captions","project-caption","subtitle-overlay"]) {
      $(id).addEventListener("click", openCaption);
    }
    $("project-video").addEventListener("timeupdate", updateSubtitleOverlay);
    $("project-video").addEventListener("loadedmetadata", updateSubtitleOverlay);
    $("set-sub-size").addEventListener("input", updateSubtitleOverlay);
    $("set-sub-render").addEventListener("change", updateSubtitleOverlay);
    $("overlay-toggle").addEventListener("change", updateSubtitleOverlay);
    $("mode-final-btn").addEventListener("click", () => {
      state.previewMode = "final";
      renderPlayer();
    });
    $("mode-source-btn").addEventListener("click", () => {
      state.previewMode = "source";
      renderPlayer();
    });

    // Ruler seek
    for (const [id, scale] of [["timeline-fit", null], ["timeline-less", 0.5], ["timeline-more", 2]]) {
      $(id).addEventListener("click", () => {
        if (!state.job) return;
        state.timelineScale = scale === null ? null : Math.min(240, state.pxPerSec * scale);
        renderTimeline();
        const scroll = $("timeline-scroll");
        scroll.scrollLeft = scale === null ? 0 : Math.max(0,
          activeVideo().currentTime * state.pxPerSec - (scroll.clientWidth - 96) / 2);
      });
    }
    $("ruler-track").addEventListener("click", (e) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const t = Math.max(0, (e.clientX - rect.left) / state.pxPerSec);
      seekVideo(t);
    });

    // Cut controls
    $("split-cut-btn").addEventListener("click", async () => {
      if (!state.job) return;
      const playT = $("video-player").currentTime || 0;
      const srcDur = Number((state.job.video && state.job.video.duration) || 0);
      const clips =
        state.job.cuts && state.job.cuts.clips
          ? state.job.cuts.clips.map((c) => ({ start: c.start, end: c.end }))
          : [{ start: 0, end: srcDur }];
      const isSourcePreview = !(state.previewMode === "final" && state.job.has_final);
      let cursor = 0;
      const nextClips = [];
      let splitDone = false;
      for (const c of clips) {
        const dur = c.end - c.start;
        if (isSourcePreview) {
          if (!splitDone && playT > c.start + 0.15 && playT < c.end - 0.15) {
            const splitSrc = Number(playT.toFixed(3));
            nextClips.push({ start: c.start, end: splitSrc });
            nextClips.push({ start: splitSrc, end: c.end });
            splitDone = true;
          } else {
            nextClips.push(c);
          }
        } else {
          if (!splitDone && playT > cursor + 0.15 && playT < cursor + dur - 0.15) {
            const splitSrc = Number((c.start + (playT - cursor)).toFixed(3));
            nextClips.push({ start: c.start, end: splitSrc });
            nextClips.push({ start: splitSrc, end: c.end });
            splitDone = true;
          } else {
            nextClips.push(c);
          }
          cursor += dur;
        }
      }
      if (!splitDone) {
        showToast("Move playhead inside a clip to split.");
        return;
      }
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/cuts`, {
          method: "PUT",
          body: { clips: nextClips },
        });
        setJobDetail(res.job, { keepSelection: true });
        showToast("Split clip at playhead");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("delete-cut-btn").addEventListener("click", async () => {
      if (!state.job || state.selectedCutIndex === null) return;
      const clips = (state.job.cuts && state.job.cuts.clips) || [];
      if (clips.length <= 1) return;
      const next = clips
        .filter((_, idx) => idx !== state.selectedCutIndex)
        .map((c) => ({ start: c.start, end: c.end }));
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/cuts`, {
          method: "PUT",
          body: { clips: next },
        });
        state.selectedCutIndex = null;
        setJobDetail(res.job, { keepSelection: true });
        showToast("Deleted video clip");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("reset-cuts-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/cuts`, {
          method: "PUT",
          body: { reset: true },
        });
        state.selectedCutIndex = null;
        setJobDetail(res.job, { keepSelection: true });
        showToast("Reset to uncut source video");
      } catch (err) {
        showToast(err.message);
      }
    });

    // Segment editor
    $("seg-gain").addEventListener("input", (e) => {
      const v = parseFloat(e.target.value) || 0;
      $("seg-gain-val").textContent = `${v >= 0 ? "+" : ""}${v.toFixed(1)}`;
    });
    $("seg-start-playhead").addEventListener("click", () => {
      $("seg-start").value = (activeVideo().currentTime || 0).toFixed(2);
    });
    $("seg-start-auto").addEventListener("click", () => {
      $("seg-start").value = "";
    });

    $("seg-save-btn").addEventListener("click", async () => {
      if (!state.jobId || state.selectedSegId === null) return;
      const segmentId = state.selectedSegId;
      if (savedForms.jobId !== state.jobId || savedForms.segmentId !== segmentId) return;
      const segment = formValues(segmentFields);
      const rawStart = $("seg-start").value.trim();
      try {
        const res = await api(
          `/api/jobs/${encodeURIComponent(state.jobId)}/segments/${state.selectedSegId}`,
          {
            method: "PATCH",
            body: {
              text: $("seg-text").value,
              voice: $("seg-voice").value,
              instruct: $("seg-instruct").value || "none",
              speed: parseFloat($("seg-speed").value) || 0,
              start_override: rawStart === "" ? "auto" : rawStart,
              gain_db: parseFloat($("seg-gain").value) || 0,
              enabled: $("seg-enabled").checked,
            },
          }
        );
        setJobDetail(res.job, { saved: { segment, segmentId } });
        showToast(tr("line_saved") + " #" + segmentId);
      } catch (err) {
        showToast(err.message);
      }
    });

    $("seg-audition-btn").addEventListener("click", async () => {
      const { jobId, selectedSegId } = state;
      if (!jobId || selectedSegId === null) return;
      const stillSelected = () => jobId === state.jobId && selectedSegId === state.selectedSegId;
      showToast(tr("audition_running"));
      try {
        const res = await api(
          `/api/jobs/${encodeURIComponent(jobId)}/segments/${selectedSegId}/audition`,
          { method: "POST", body: {} }
        );
        if (!stillSelected()) return;
        const box = $("seg-audio-box");
        const audio = $("seg-audio-player");
        box.classList.remove("hidden");
        audio.src = authedUrl(res.audio_url);
        audio.play().catch(() => {});
        showToast(tr("audition_ready") + " · " + res.duration + "s");
      } catch (err) {
        if (stillSelected()) showToast(err.message);
      }
    });

    $("seg-upload-audio-btn").addEventListener("click", async () => {
      const file = $("seg-audio-file").files && $("seg-audio-file").files[0];
      if (!file || !state.jobId || state.selectedSegId === null) return;
      const { jobId, selectedSegId } = state;
      try {
        const b64 = await fileToBase64(file);
        if (jobId !== state.jobId || selectedSegId !== state.selectedSegId) return;
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/import`, {
          method: "POST",
          body: {
            kind: "segment_audio",
            segment_id: state.selectedSegId,
            filename: file.name,
            content_base64: b64,
          },
        });
        setJobDetail(res.job, { keepSelection: true });
        if (state.jobId === jobId && state.selectedSegId === selectedSegId) {
          $("seg-audio-file").value = "";
          renderFilePicker("seg-audio-file");
          showToast(tr("import_done") + " · " + file.name);
        }
      } catch (err) {
        if (state.jobId === jobId) showToast(err.message);
      }
    });

    $("seg-clear-audio-btn").addEventListener("click", async () => {
      if (!state.jobId || state.selectedSegId === null) return;
      try {
        const res = await api(
          `/api/jobs/${encodeURIComponent(state.jobId)}/segments/${state.selectedSegId}`,
          { method: "PATCH", body: { clear_audio_override: true } }
        );
        setJobDetail(res.job, { keepSelection: true });
        showToast(`Cleared audio override on segment #${state.selectedSegId}`);
      } catch (err) {
        showToast(err.message);
      }
    });

    // Subtitles & Mix settings
    renderWbStylePresets();
    updateLiveSubtitlePreview();
    for (const id of ["set-sub-size", "set-sub-preset", "set-sub-render", "set-sub-margin-v", "set-subtitle_outline", "set-subtitle_box_padding", "set-burn-sub"]) {
      $(id)?.addEventListener("input", updateLiveSubtitlePreview);
      $(id)?.addEventListener("change", updateLiveSubtitlePreview);
    }
    $("wb-style-preview-voice")?.addEventListener("click", async () => {
      const btn = $("wb-style-preview-voice");
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = String(state.lang || "zh").startsWith("zh") ? "合成中…" : "Generating…";
      try {
        const preset = activeWbStyle || WB_STYLE_PRESETS[0];
        const s = state.job?.settings || {};
        const voice = s.voice || "zf_xiaoxiao";
        const engine = s.tts_engine || "kokoro";
        const payload = s.voice_profile
          ? { kind: "profile", voice_profile: s.voice_profile, speed: preset.speed }
          : {
            kind: "builtin",
            engine,
            voice,
            speed: preset.speed,
            instruct: engine === "qwen3" ? preset.instruct : "",
            content_language: String(state.lang || "zh").startsWith("zh") ? "zh" : "en",
          };
        const resp = await fetch("/api/voices/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-ReachReel-Token": state.token || "" },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) {
          const e = await resp.json().catch(() => ({}));
          throw new Error(e.message || e.error || resp.statusText);
        }
        const blob = await resp.blob();
        if (wbStylePreviewUrl) URL.revokeObjectURL(wbStylePreviewUrl);
        wbStylePreviewUrl = URL.createObjectURL(blob);
        if (!wbStylePreviewAudio) wbStylePreviewAudio = new Audio();
        wbStylePreviewAudio.pause();
        wbStylePreviewAudio.src = wbStylePreviewUrl;
        wbStylePreviewAudio.play().catch(() => {});
      } catch (err) {
        showToast(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
    $("wb-style-apply")?.addEventListener("click", async () => {
      if (!state.jobId || !activeWbStyle) return;
      const btn = $("wb-style-apply");
      btn.disabled = true;
      try {
        await saveSettings(styleFields);
        const segs = state.job?.segments || [];
        const isQwen3 = (state.job?.settings?.tts_engine || "") === "qwen3";
        for (const seg of segs) {
          const segPatch = { speed: activeWbStyle.speed };
          if (isQwen3) segPatch.instruct = activeWbStyle.instruct;
          await api(`/api/jobs/${encodeURIComponent(state.jobId)}/segments/${encodeURIComponent(seg.id)}`, {
            method: "PATCH",
            body: segPatch,
          });
        }
        await loadJob(state.jobId, { keepSelection: true, automatic: true });
        showToast(String(state.lang || "zh").startsWith("zh")
          ? `已应用「${activeWbStyle.zh}」字幕样式与旁白语气，点击更新成片即可生效`
          : `Applied "${activeWbStyle.en}" style to subtitles and narration`);
      } catch (err) {
        showToast(err.message);
      } finally {
        btn.disabled = false;
      }
    });

    $("save-sub-style-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        if (await saveSettings(styleFields)) showToast(tr("style_saved"));
      } catch (err) {
        showToast(err.message);
      }
    });

    $("add-cue-btn").addEventListener("click", () => {
      const t = Number((activeVideo().currentTime || 0).toFixed(2));
      const lastEnd = state.cuesDraft.length ? state.cuesDraft[state.cuesDraft.length - 1].end : 0;
      const start = t > 0 ? t : Number((lastEnd + 0.2).toFixed(2));
      state.cuesDraft.push({ start, end: Number((start + 2.0).toFixed(2)), text: "" });
      state.cuesDraft.sort((a, b) => a.start - b.start);
      renderCues();
      updateSubtitleOverlay();
    });

    $("save-cues-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        const cues = JSON.stringify(state.cuesDraft);
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/subtitles`, {
          method: "PUT",
          body: { cues: state.cuesDraft },
        });
        setJobDetail(res.job, { saved: { cues } });
        showToast("Saved subtitles.srt");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("save-mix-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        if (await saveSettings(mixFields)) showToast(tr("mix_saved"));
      } catch (err) {
        showToast(err.message);
      }
    });

    // Export
    $("export-btn").addEventListener("click", async () => {
      const { jobId } = state;
      if (!jobId) return;
      showToast("Exporting NLE bundle...");
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(jobId)}/export`, {
          method: "POST",
          body: {
            format: $("export-format").value,
            narration_mode: $("export-mode").value,
          },
        });
        if (state.jobId !== jobId) return;
        $("export-status").textContent = `Exported -> ${res.output}`;
        showToast("Export ready!");
      } catch (err) {
        if (state.jobId === jobId) showToast(err.message);
      }
    });

    // Undo / Apply / Cancel
    $("undo-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/undo`, {
          method: "POST",
          body: {},
        });
        setJobDetail(res.job, { keepSelection: true });
        showToast("Undone last fine-tuning edit");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("apply-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/stages`, {
          method: "POST",
          body: {
            stages: "pending",
            asr: $("asr-select").value,
          },
        });
        if (!res.queued) {
          showToast("Already up to date!");
          return;
        }
        if ($("studio").dataset.view !== "start") {
          await loadJob(state.jobId, {keepSelection: true, automatic: true});
          return;
        }
        // The detailed log stays available in the manual controls.
        document.querySelector('.tab-btn[data-tab="qa"]').click();
        showToast(`Queued: ${(res.stages || []).join(" -> ")}`);
      } catch (err) {
        showToast(err.message);
      }
    });

    $("cancel-btn").addEventListener("click", async () => {
      if (!state.jobId) return;
      const jobId = state.jobId;
      try {
        const result = await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
          method: "POST", body: {run_id: state.job.active_run_id},
        });
        if (state.jobId !== jobId) return;
        showToast(tr(result.canceled ? "cancel_requested" : "cancel_idle"));
        if (!result.canceled) await loadJob(jobId, { keepSelection: true, automatic: true });
      } catch (error) {
        showToast(error.message);
      }
    });

    window.addEventListener("resize", () => {
      if (state.job) renderTimeline();
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
