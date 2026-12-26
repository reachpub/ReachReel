/* Standalone Script-First AI Creation Workspace: Single Video, Batch Production, Analyze Only. */
window.bindAiStudio = function ({ state, api, authedUrl, showToast, loadJob, openBatch, openCatalog }) {
  const root = document.getElementById("ai-studio");
  if (!root) return null;

  const isZh = () => String(state.lang || "zh").toLowerCase().startsWith("zh");
  const L = (zh, en) => (isZh() ? zh : en);
  const friendlyErr = (err) => {
    const msg = String((err && err.message) || err || "");
    if (/input validation failed/i.test(msg)) {
      return L("参数校验失败，请检查输入或重试", "Input validation failed. Please check your settings and retry.");
    }
    return msg;
  };
  const fmt = (sec) => {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const r = Math.floor(s % 60);
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  };

  let intent = "single"; // "single" | "batch" | "analyze"
  let busy = false;
  let statusMsg = "";
  let statusTone = "";

  // Single video state
  let pickedFile = null;
  let briefDraft = "";
  let singleVoice = ""; // "" (default/auto) | "profile:<name>" | "builtin:<engine>:<voice>"
  let batchVoice = "";
  let singleStyle = ""; // "" (auto) | STYLE_PRESETS
  let batchStyle = "";
  let voiceCatalog = null;
  let voiceProfiles = [];
  let quickPreviewAudio = null;
  let quickPreviewUrl = "";
  let previewMode = "auto";
  let showProjects = false;
  let jobsCache = [];
  let segDrafts = new Map();
  let chatInput = "";
  let chatProposal = null;
  let lastJobKey = "";

  const VIDEO_EXTS = /\.(mp4|mov|m4v|mkv|webm|avi|mpg|mpeg)$/i;
  const filterVideoFiles = (list) =>
    Array.from(list || []).filter((f) => f && (f.type?.startsWith("video/") || VIDEO_EXTS.test(f.name || "")));

  const STAGE_ZH = {
    probe: "读取视频中",
    profile: "识别题材中",
    vlm: "画面分析中",
    script: "撰写旁白中",
    tts: "配音合成中",
    subtitles: "生成字幕中",
    mix: "音频混音中",
    render: "渲染视频中",
    qa: "成片检查中",
  };
  const STAGE_EN = {
    probe: "Reading video",
    profile: "Profiling video",
    vlm: "Analyzing scenes",
    script: "Writing script",
    tts: "Generating voiceover",
    subtitles: "Building subtitles",
    mix: "Mixing audio",
    render: "Rendering video",
    qa: "Checking output",
  };
  const stageLabel = (stage) => {
    const k = String(stage || "").toLowerCase();
    return isZh() ? (STAGE_ZH[k] || "处理中") : (STAGE_EN[k] || "Processing");
  };

  // Batch state
  let batchFiles = []; // { file, checked }
  let batchBrief = "";
  let batchReview = false; // Batch defaults to full-auto; user can switch to "review first"
  let batchItems = []; // { id, name, status, stage, complete, has_final, error }
  let batchSelectedId = "";
  let batchActiveDetail = null;
  let batchPollTimer = null;
  let localPreviewUrl = "";
  let localPreviewName = "";
  let localPreviewFile = null;

  function setLocalPreview(file) {
    if (localPreviewFile === file) return;
    if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
    localPreviewFile = file || null;
    localPreviewUrl = file ? URL.createObjectURL(file) : "";
    localPreviewName = file ? (file.webkitRelativePath || file.name) : "";
  }

  // Analyze-only (Catalog) state
  let catFiles = []; // { file, checked }
  let catName = "";
  let catBasic = false;
  let catCollections = [];
  let catKey = "";
  let catRevision = "";
  let catItems = [];
  let catSummary = "";
  let catScanState = "";
  let catScanInfo = null;
  let catQueue = []; // { name, file, url }
  let catQueueSelected = "";
  let catQuery = "";
  let catOrient = "all";
  let catSelected = new Set();
  let catPreviewIdx = -1;
  let catPollTimer = null;

  function clearCatQueue() {
    for (const q of catQueue) {
      if (q.url) URL.revokeObjectURL(q.url);
    }
    catQueue = [];
    catQueueSelected = "";
  }

  let cachedVideo = null;
  let cachedVideoUrl = "";
  let cachedImg = null;
  let cachedImgUrl = "";

  function reuseImg(rawUrl) {
    if (cachedImg && cachedImgUrl === rawUrl) return cachedImg;
    const img = document.createElement("img");
    img.src = rawUrl.startsWith("blob:") ? rawUrl : authedUrl(rawUrl);
    img.alt = "";
    cachedImg = img;
    cachedImgUrl = rawUrl;
    return img;
  }

  function reuseVideo(rawUrl, id = "") {
    if (cachedVideo && cachedVideoUrl === rawUrl) {
      if (id) cachedVideo.id = id;
      return cachedVideo;
    }
    const video = document.createElement("video");
    if (id) video.id = id;
    video.controls = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.src = rawUrl.startsWith("blob:") ? rawUrl : authedUrl(rawUrl);
    cachedVideo = video;
    cachedVideoUrl = rawUrl;
    return video;
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function isActive() {
    const studio = document.getElementById("studio");
    return studio && studio.dataset.mode === "ai" && studio.dataset.aiShell === "on";
  }

  function stopTimers() {
    if (batchPollTimer) {
      clearTimeout(batchPollTimer);
      batchPollTimer = null;
    }
    if (catPollTimer) {
      clearTimeout(catPollTimer);
      catPollTimer = null;
    }
  }

  function randomHex32() {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function phaseOf(job) {
    if (intent === "batch") {
      if (!batchItems.length) return "import";
      const running = batchItems.some((i) => ["running", "queued"].includes(i.status));
      return running ? "running" : "done";
    }
    if (intent === "analyze") {
      if (["running", "queued"].includes(catScanState)) return "scanning";
      if (catItems.length) return "results";
      return "import";
    }
    if (!job) return "import";
    const running = job.runtime_state === "running" || job.runtime_state === "queued";
    const pending = job.status?.pending_stages || [];
    const stage = state.stage || job.active_stage || "";
    if (running && ["probe", "profile", "vlm", "script"].includes(stage)) return "analyze";
    if (running) return "render";
    if (job.has_final && !pending.length) return "done";
    if (job.segments?.length) return "review";
    if (job.scenes?.length) return "analyze";
    return "import";
  }

  function effectivePreviewRawUrl(job) {
    if (!job) return "";
    if (previewMode === "final" && job.has_final && job.final_url) return job.final_url;
    if (previewMode === "source" && job.source_url) return job.source_url;
    if (job.has_final && job.final_url && !(job.status?.pending_stages || []).length) {
      return job.final_url;
    }
    return job.source_url || "";
  }

  function seekPreview(sec) {
    const video = root.querySelector("#ai-video");
    if (!video) return;
    try {
      video.currentTime = Math.max(0, Number(sec) || 0);
      video.play?.().catch(() => {});
    } catch {
      // ignore if metadata not loaded
    }
  }

  const VOICE_ZH_NAMES = {
    zf_xiaoxiao: "小晓（女声·清晰自然）",
    zf_xiaobei: "小北（女声·明亮活力）",
    zf_xiaoni: "小妮（女声·温暖柔和）",
    zf_xiaoyi: "小艺（女声·沉稳叙事）",
    zm_yunjian: "云健（男声·稳重解说）",
    zm_yunxi: "云希（男声·年轻随性）",
    zm_yunxia: "云夏（男声·轻快活泼）",
    zm_yunyang: "云扬（男声·低沉纪录片）",
    Serena: "Serena（女声·自然）",
    Vivian: "Vivian（女声·清亮）",
    Uncle_Fu: "Uncle_Fu（男声·沉稳）",
    Dylan: "Dylan（男声·自然）",
    Eric: "Eric（男声·磁性）",
  };

  async function refreshVoices() {
    try {
      const [cat, prof] = await Promise.all([api("/api/voices"), api("/api/voice-profiles")]);
      voiceCatalog = cat || null;
      voiceProfiles = Array.isArray(prof?.profiles) ? prof.profiles : [];
    } catch {
      // keep previous snapshot
    }
    if (isActive()) render();
  }

  window.addEventListener("reachreel:voices-updated", () => { refreshVoices(); });

  function defaultVoiceLabel() {
    const def = voiceCatalog?.default;
    if (!def) return L("系统自动匹配", "Auto");
    if (def.voice_profile) return `${def.voice_profile} (${L("克隆", "Cloned")})`;
    const v = def.voice || def.say_voice || "zf_xiaoxiao";
    return (isZh() && VOICE_ZH_NAMES[v]) ? VOICE_ZH_NAMES[v] : `${v} · ${def.engine || "kokoro"}`;
  }

  function applyVoiceHeader(headers, selected) {
    if (!selected) return;
    if (selected.startsWith("profile:")) {
      headers["X-ReachReel-Voice"] = selected.slice("profile:".length);
    } else if (selected.startsWith("builtin:")) {
      headers["X-ReachReel-Builtin-Voice"] = selected.slice("builtin:".length);
    }
  }

  function renderStylePicker(currentVal, onChange) {
    const box = el("div", "ai-voice-row");
    const head = el("div", "ai-voice-head");
    head.append(el("strong", "", L("视频风格（影响文案口吻与语气）", "Video style (tone & pacing)")));
    box.append(head);
    const ctrls = el("div", "ai-voice-controls");
    const sel = document.createElement("select");
    const opts = [
      ["", L("自动匹配（根据画面内容智能决定）", "Auto match from video content")],
      ["travel_vlog", L("轻松 Vlog（自然随性、像朋友聊天）", "Casual Vlog (warm, conversational)")],
      ["casual", L("抖音 / 短视频快节奏（明亮有活力）", "Short-Form Punchy (bright, upbeat)")],
      ["documentary", L("纪录片旁白（沉稳克制、娓娓道来）", "Documentary (calm, measured)")],
      ["literary", L("电影文艺独白（温柔有画面感）", "Cinematic / Literary (gentle, poetic)")],
      ["citywalk", L("城市漫步（观察感、轻松舒缓）", "City Walk (observational, relaxed)")],
      ["commentary", L("专业解说（清晰稳重、条理分明）", "Commentary (clear, structured)")],
    ];
    for (const [val, label] of opts) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = label;
      sel.append(opt);
    }
    sel.value = currentVal;
    sel.onchange = () => onChange(sel.value);
    ctrls.append(sel);
    box.append(ctrls);
    return box;
  }

  async function auditionSelectedVoice(selected, btn) {
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = L("合成中…", "…");
    try {
      let payload;
      if (selected.startsWith("profile:")) {
        payload = { kind: "profile", voice_profile: selected.slice("profile:".length) };
      } else if (selected.startsWith("builtin:")) {
        const rest = selected.slice("builtin:".length);
        const colon = rest.indexOf(":");
        const engine = rest.slice(0, colon);
        const voice = rest.slice(colon + 1);
        const isEn = voice.startsWith("af_") || voice.startsWith("am_") || voice.startsWith("bf_") || voice.startsWith("bm_") || ["Ryan", "Aiden"].includes(voice);
        payload = { kind: "builtin", engine, voice, content_language: isEn ? "en" : "zh" };
      } else {
        const def = voiceCatalog?.default || {};
        if (def.voice_profile) {
          payload = { kind: "profile", voice_profile: def.voice_profile };
        } else {
          payload = {
            kind: "builtin",
            engine: def.engine || "kokoro",
            voice: def.voice || "zf_xiaoxiao",
            content_language: isZh() ? "zh" : "en",
          };
        }
      }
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
      if (quickPreviewUrl) URL.revokeObjectURL(quickPreviewUrl);
      quickPreviewUrl = URL.createObjectURL(blob);
      if (!quickPreviewAudio) quickPreviewAudio = new Audio();
      quickPreviewAudio.pause();
      quickPreviewAudio.src = quickPreviewUrl;
      quickPreviewAudio.play().catch(() => {});
    } catch (err) {
      showToast?.(friendlyErr(err));
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  function renderVoicePicker(currentVal, onChange) {
    const box = el("div", "ai-voice-row");
    const head = el("div", "ai-voice-head");
    head.append(el("strong", "", L("旁白音色", "Narration voice")));
    const manage = el("button", "btn compact", L("管理 / 克隆音色", "Voices & Clone"));
    manage.type = "button";
    manage.onclick = () => document.getElementById("voice-hub")?.click();
    head.append(manage);
    box.append(head);

    const ctrls = el("div", "ai-voice-controls");
    const sel = document.createElement("select");
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = L(`自动 / 默认（当前：${defaultVoiceLabel()}）`, `Auto / Default (${defaultVoiceLabel()})`);
    sel.append(defOpt);

    if (voiceProfiles.length) {
      const grp = document.createElement("optgroup");
      grp.label = L("我的克隆 / 自定义音色", "My Cloned / Custom Voices");
      for (const p of voiceProfiles) {
        const opt = document.createElement("option");
        opt.value = "profile:" + p.name;
        opt.textContent = `${p.name} · ${p.engine}`;
        grp.append(opt);
      }
      sel.append(grp);
    }

    const voices = voiceCatalog?.voices || {};
    const zhGrp = document.createElement("optgroup");
    zhGrp.label = L("内置中文音色", "Built-in Chinese Voices");
    const enGrp = document.createElement("optgroup");
    enGrp.label = L("内置英文音色", "Built-in English Voices");
    for (const [engine, langMap] of Object.entries(voices)) {
      for (const [locale, names] of Object.entries(langMap || {})) {
        const isEn = !locale.startsWith("zh");
        for (const name of names || []) {
          const val = `builtin:${engine}:${name}`;
          if ([...zhGrp.children, ...enGrp.children].some((o) => o.value === val)) continue;
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = isZh() && VOICE_ZH_NAMES[name] ? `${VOICE_ZH_NAMES[name]} · ${engine}` : `${name} · ${engine}`;
          (isEn ? enGrp : zhGrp).append(opt);
        }
      }
    }
    if (zhGrp.childElementCount) sel.append(zhGrp);
    if (enGrp.childElementCount) sel.append(enGrp);

    sel.value = currentVal;
    sel.onchange = () => onChange(sel.value);

    const previewBtn = el("button", "btn compact", L("试听", "Preview"));
    previewBtn.type = "button";
    previewBtn.onclick = () => auditionSelectedVoice(sel.value, previewBtn);

    ctrls.append(sel, previewBtn);
    box.append(ctrls);
    return box;
  }

  async function refreshJobs() {
    try {
      const res = await api("/api/jobs");
      jobsCache = Array.isArray(res.jobs) ? res.jobs : [];
    } catch {
      jobsCache = [];
    }
  }

  // ---------- Single Video Actions ----------

  async function uploadSingle(file) {
    if (!file || busy) return;
    busy = true;
    statusMsg = L("正在导入视频并启动分析…", "Importing video and starting analysis…");
    statusTone = "";
    render();
    try {
      const query = new URLSearchParams({ filename: file.name, review: "1" });
      const headers = { "X-ReachReel-Token": state.token || "" };
      if (file.type) headers["Content-Type"] = file.type;
      if (briefDraft.trim()) headers["X-ReachReel-Brief"] = encodeURIComponent(briefDraft.trim());
      applyVoiceHeader(headers, singleVoice);
      if (singleStyle) headers["X-ReachReel-Style"] = singleStyle;
      const resp = await fetch("/api/jobs?" + query, { method: "POST", headers, body: file });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.error) throw new Error(data.message || data.error || resp.statusText);
      pickedFile = null;
      briefDraft = "";
      showProjects = false;
      previewMode = "auto";
      segDrafts.clear();
      chatProposal = null;
      statusMsg = "";
      const jobId = data.job_id || data.id;
      if (!jobId) throw new Error(L("未获取到任务 ID", "Missing job ID in response"));
      await loadJob(jobId);
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function saveSegment(jobId, segId, text) {
    busy = true;
    statusMsg = "";
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(jobId)}/segments/${encodeURIComponent(segId)}`, {
        method: "PATCH",
        body: { text },
      });
      segDrafts.delete(segId);
      statusMsg = L("已保存修改，点击「重新生成视频」更新成片", "Saved. Click Rebuild Video to update output.");
      statusTone = "ok";
      if (res.job) await loadJob(jobId, { keepSelection: true, automatic: true });
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function runPendingStages(job) {
    if (!job || busy) return;
    busy = true;
    statusMsg = L("正在启动配音与渲染…", "Starting voiceover and rendering…");
    statusTone = "";
    render();
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(job.id)}/stages`, {
        method: "POST",
        body: { stages: "pending", asr: "mlx-whisper" },
      });
      if (!res.queued) {
        statusMsg = L("当前已是最新成片", "Video is already up to date");
        statusTone = "ok";
      } else {
        await loadJob(job.id, { keepSelection: true, automatic: true });
      }
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function cancelJob(jobId, runId) {
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
        method: "POST",
        body: { run_id: runId },
      });
      showToast?.(L("已请求取消", "Cancellation requested"));
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
      render();
    }
  }

  function formatProposalLines(plan) {
    if (!plan) return [];
    if (plan.kind === "produce") {
      return [L(`将从「${plan.start || "tts"}」步骤重新生成视频`, `Will rebuild video starting from "${plan.start || "tts"}"`)];
    }
    const parts = plan.kind === "combined" ? [plan.lines, plan.settings].filter(Boolean) : [plan];
    const rows = [];
    for (const part of parts) {
      const after = part?.after || {};
      const before = part?.before || {};
      for (const [key, val] of Object.entries(after)) {
        if (part.kind === "lines") {
          rows.push(`#${key}：${before[key] ?? ""}  →  ${val}`);
        } else {
          rows.push(`${key}：${before[key] ?? ""}  →  ${val}`);
        }
      }
    }
    return rows;
  }

  async function sendChat(job) {
    const msg = chatInput.trim();
    if (!job || !msg || busy) return;
    busy = true;
    statusMsg = L("AI 正在思考修改方案…", "AI is preparing changes…");
    statusTone = "";
    render();
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(job.id)}/chat`, {
        method: "POST",
        body: { message: msg, ui_language: state.lang || "zh-CN" },
      });
      chatInput = "";
      if (res.proposal) {
        chatProposal = { plan: res.proposal, stages: res.stages || [], reply: res.reply || "", prompt: msg };
        statusMsg = "";
      } else if (res.action) {
        chatProposal = null;
        statusMsg = L(
          `建议执行操作「${res.action}」${res.direction ? "：" + res.direction : ""}（可切换到「编辑工作台」→「制作工具」继续）`,
          `Suggested action "${res.action}"${res.direction ? ": " + res.direction : ""} (open Workbench → Tools to run)`,
        );
        statusTone = "ok";
      } else {
        chatProposal = null;
        statusMsg = res.reply || L("这次没有生成可应用的改动，请换个更具体的说法试试。", "No concrete edits proposed. Try asking for a more specific change.");
        statusTone = "";
      }
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function applyProposal(job) {
    if (!job || !chatProposal?.plan || busy) return;
    const plan = chatProposal.plan;
    const base = `/api/jobs/${encodeURIComponent(job.id)}`;
    busy = true;
    statusMsg = L("正在应用修改并重新生成视频…", "Applying changes and rebuilding video…");
    statusTone = "";
    render();
    try {
      if (plan.kind === "produce") {
        await api(base + "/stages", {
          method: "POST",
          body: { stages: "produce", start: plan.start, revision: plan.revision, asr: "mlx-whisper" },
        });
      } else {
        const lines = plan.kind === "lines" ? plan : plan.lines;
        const settings = plan.kind === "settings" ? plan : plan.settings;
        if (lines) {
          await api(base + "/revise-narration", {
            method: "POST",
            body: {
              before: lines.before,
              after: lines.after,
              ...(settings ? { changes: settings.after, expected: settings.expected } : {}),
            },
          });
        } else if (settings) {
          await api(base + "/settings", {
            method: "PUT",
            body: { ...settings.after, _expected: settings.expected },
          });
        }
        await api(base + "/stages", {
          method: "POST",
          body: { stages: "pending", asr: "mlx-whisper" },
        });
      }
      chatProposal = null;
      chatInput = "";
      statusMsg = "";
      await loadJob(job.id, { keepSelection: true, automatic: true });
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  // ---------- Batch Actions ----------

  async function refreshBatchQueue() {
    if (!batchItems.length) return;
    try {
      const res = await api("/api/jobs");
      const byId = new Map((res.jobs || []).map((j) => [j.id, j]));
      let stillRunning = false;
      batchItems = batchItems.map((item) => {
        const card = byId.get(item.id);
        if (!card) return item;
        const st = card.runtime_state === "running" || card.runtime_state === "queued"
          ? card.runtime_state
          : card.complete
            ? "done"
            : card.status === "failed"
              ? "failed"
              : card.pending_stages?.[0] === "tts"
                ? "review"
                : "idle";
        if (st === "running" || st === "queued") stillRunning = true;
        return {
          ...item,
          status: st,
          stage: card.active_stage || "",
          complete: Boolean(card.complete),
          has_final: Boolean(card.has_final),
        };
      });
      const runningItem = batchItems.find((i) => i.status === "running");
      if (runningItem && (!batchSelectedId || batchItems.find((i) => i.id === batchSelectedId)?.status === "queued")) {
        batchSelectedId = runningItem.id;
      }
      const focusId = runningItem?.id || batchSelectedId || batchItems.find((i) => i.id)?.id || "";
      if (focusId) {
        try {
          batchActiveDetail = await api(`/api/jobs/${encodeURIComponent(focusId)}`);
        } catch {
          // ignore transient fetch errors
        }
      }
      render();
      if (stillRunning && intent === "batch" && isActive()) {
        batchPollTimer = setTimeout(refreshBatchQueue, 2500);
      }
    } catch {
      if (intent === "batch" && isActive()) {
        batchPollTimer = setTimeout(refreshBatchQueue, 4000);
      }
    }
  }

  async function startBatch() {
    const selected = batchFiles.filter((x) => x.checked).map((x) => x.file);
    if (!selected.length || busy) return;
    busy = true;
    statusMsg = L(`正在上传 ${selected.length} 条视频…`, `Uploading ${selected.length} videos…`);
    statusTone = "";
    const batchId = randomHex32();
    const created = [];
    render();
    try {
      for (const file of selected) {
        const query = new URLSearchParams({
          filename: file.name,
          batch: batchId,
          review: batchReview ? "1" : "0",
        });
        const headers = { "X-ReachReel-Token": state.token || "" };
        if (file.type) headers["Content-Type"] = file.type;
        if (batchBrief.trim()) headers["X-ReachReel-Brief"] = encodeURIComponent(batchBrief.trim());
        applyVoiceHeader(headers, batchVoice);
        if (batchStyle) headers["X-ReachReel-Style"] = batchStyle;
        const resp = await fetch("/api/jobs?" + query, { method: "POST", headers, body: file });
        const data = await resp.json().catch(() => ({}));
        const jobId = data.job_id || data.id || "";
        if (!resp.ok || data.error || !jobId) {
          created.push({ id: "", name: file.name, status: "failed", stage: "", error: data.message || resp.statusText });
        } else {
          created.push({ id: jobId, name: file.name, status: "queued", stage: "", error: "" });
        }
      }
      batchItems = created;
      batchFiles = [];
      batchSelectedId = created.find((i) => i.id)?.id || "";
      statusMsg = L("批量队列已启动", "Batch queue started");
      statusTone = "ok";
      batchPollTimer = setTimeout(refreshBatchQueue, 1500);
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  // ---------- Analyze-Only (Catalog) Actions ----------

  async function loadCollections() {
    try {
      const res = await api("/api/catalogs");
      catCollections = Array.isArray(res.collections) ? res.collections : [];
    } catch {
      catCollections = [];
    }
  }

  async function loadCatalogItems(key) {
    if (!key) return;
    const plan = await api(`/api/catalogs/${encodeURIComponent(key)}/plan`, {
      method: "POST",
      body: {
        controls: {
          theme: "", preset: "all", quality: "all", orientation: "any",
          speech: "any", no_people: false, dedup: false, limit: 0,
          mode: "separate", basic: catBasic, review: true, brief: "",
        },
        selection: [],
        include_items: true,
      },
    });
    catRevision = plan.revision || "";
    catItems = Array.isArray(plan.items) ? plan.items : [];
    catSummary = plan.summary || "";
    catPreviewIdx = catItems.length ? 0 : -1;
  }

  async function pollCatalog() {
    if (!catKey || intent !== "analyze" || !isActive()) return;
    try {
      const info = await api(`/api/catalogs/${encodeURIComponent(catKey)}`);
      catScanInfo = info.scan || null;
      catScanState = catScanInfo?.status || "";
      if (!catQueue.length && Array.isArray(catScanInfo?.files) && catScanInfo.files.length) {
        catQueue = catScanInfo.files.map((name) => ({ name, file: null, url: "" }));
      }
      if (info.indexed && !["running", "queued"].includes(catScanState)) {
        await loadCatalogItems(catKey);
        statusMsg = L(`分析完成：共 ${catItems.length} 条素材`, `Analysis complete: ${catItems.length} clips`);
        statusTone = "ok";
        render();
        return;
      }
      if (catScanState === "failed" || catScanState === "canceled") {
        statusMsg = catScanState === "canceled"
          ? L("分析已取消", "Analysis canceled.")
          : L("分析未完成，可重新开始", "Analysis stopped.");
        statusTone = "error";
        render();
        return;
      }
      render();
      catPollTimer = setTimeout(pollCatalog, 2000);
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
      render();
    }
  }

  async function cancelCatalogScan() {
    if (!catKey) return;
    try {
      await api(`/api/catalogs/${encodeURIComponent(catKey)}/cancel`, { method: "POST", body: {} });
      catScanState = "canceled";
      statusMsg = L("已请求取消分析", "Cancellation requested");
      statusTone = "";
      showToast?.(L("已请求取消分析", "Cancellation requested"));
      render();
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
      render();
    }
  }

  async function startCatalogScan() {
    const selected = catFiles.filter((x) => x.checked).map((x) => x.file);
    if (!selected.length || busy) return;
    busy = true;
    statusMsg = L(`正在上传 ${selected.length} 个视频并创建分析任务…`, `Uploading ${selected.length} videos for analysis…`);
    statusTone = "";
    catItems = [];
    catSelected.clear();
    catPreviewIdx = -1;
    catScanInfo = null;
    clearCatQueue();
    catQueue = selected.map((file) => ({ name: file.name, file, url: URL.createObjectURL(file) }));
    render();
    try {
      const label = catName.trim() || L(`分析任务 ${new Date().toLocaleTimeString()}`, `Analysis ${new Date().toLocaleTimeString()}`);
      const created = await api("/api/catalogs", { method: "POST", body: { name: label } });
      catKey = created.id;
      for (let i = 0; i < selected.length; i++) {
        const file = selected[i];
        const query = new URLSearchParams({ filename: file.name, folder: String(i + 1) });
        const headers = { "X-ReachReel-Token": state.token || "" };
        if (file.type) headers["Content-Type"] = file.type;
        const resp = await fetch(`/api/catalogs/${encodeURIComponent(catKey)}/files?` + query, {
          method: "POST",
          headers,
          body: file,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) throw new Error(data.message || data.error || resp.statusText);
      }
      await api(`/api/catalogs/${encodeURIComponent(catKey)}/scan`, {
        method: "POST",
        body: { basic: catBasic },
      });
      catFiles = [];
      catScanState = "running";
      catScanInfo = { status: "running", files: catQueue.map((q) => q.name), done: 0, total: catQueue.length, current: catQueue[0]?.name || "", message: "", elapsed: 0 };
      statusMsg = L(`正在分析 ${catQueue.length} 个视频…`, `Analyzing ${catQueue.length} videos…`);
      await loadCollections();
      catPollTimer = setTimeout(pollCatalog, 1500);
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  function exportCatalogJson() {
    if (!catItems.length) return;
    const blob = new Blob(
      [JSON.stringify({ summary: catSummary, items: catItems }, null, 2)],
      { type: "application/json;charset=utf-8" },
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `reachreel-analysis-${catKey.slice(0, 8) || "report"}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function produceSelectedFromCatalog() {
    const picked = Array.from(catSelected);
    if (!catKey || !picked.length || busy) return;
    busy = true;
    try {
      const controls = {
        theme: "", preset: "all", quality: "all", orientation: "any",
        speech: "any", no_people: false, dedup: false, limit: 0,
        mode: "separate", basic: catBasic, review: true, brief: "",
      };
      const plan = await api(`/api/catalogs/${encodeURIComponent(catKey)}/plan`, {
        method: "POST",
        body: { controls, selection: picked, revision: catRevision },
      });
      const res = await api(`/api/catalogs/${encodeURIComponent(catKey)}/produce`, {
        method: "POST",
        body: {
          controls,
          selection: plan.selection,
          revision: plan.revision,
          confirmation: plan.confirmation,
        },
      });
      const jobIds = res.jobs || [];
      if (jobIds.length === 1) {
        intent = "single";
        await loadJob(jobIds[0]);
      } else if (jobIds.length > 1) {
        intent = "batch";
        batchItems = jobIds.map((id, i) => ({ id, name: catItems[picked[i]]?.name || id, status: "queued", stage: "" }));
        batchSelectedId = jobIds[0];
        batchPollTimer = setTimeout(refreshBatchQueue, 1500);
      }
      statusMsg = L("已转入制作队列", "Sent to production queue");
      statusTone = "ok";
    } catch (err) {
      statusMsg = friendlyErr(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  // ---------- Rendering ----------

  function renderHeader(job, phase) {
    const bar = el("div", "ai-bar");
    const intents = el("div", "ai-intents");
    const tabs = [
      ["single", L("单视频", "Single")],
      ["batch", L("批量出片", "Batch")],
      ["analyze", L("只做分析", "Analyze Only")],
    ];
    for (const [key, label] of tabs) {
      const btn = el("button", "", label);
      btn.type = "button";
      btn.setAttribute("aria-pressed", String(intent === key));
      btn.onclick = async () => {
        stopTimers();
        intent = key;
        statusMsg = "";
        showProjects = false;
        if (key === "analyze") await loadCollections();
        if (key === "batch" && batchItems.some((i) => ["running", "queued"].includes(i.status))) {
          batchPollTimer = setTimeout(refreshBatchQueue, 1000);
        }
        render();
      };
      intents.append(btn);
    }

    const steps = el("div", "ai-steps");
    const defs =
      intent === "batch"
        ? [
            ["import", L("1. 导入列表", "1. Queue")],
            ["running", L("2. 批量处理", "2. Processing")],
            ["done", L("3. 完成", "3. Results")],
          ]
        : intent === "analyze"
          ? [
              ["import", L("1. 选择素材", "1. Add Clips")],
              ["scanning", L("2. 实时分析", "2. Analyzing")],
              ["results", L("3. 分析卡片", "3. Cards")],
            ]
          : [
              ["import", L("1. 导入", "1. Import")],
              ["analyze", L("2. 画面理解", "2. Understand")],
              ["review", L("3. 旁白与字幕", "3. Script & Subs")],
              ["done", L("4. 成片", "4. Export")],
            ];
    const order =
      intent === "batch"
        ? { import: 0, running: 1, done: 2 }
        : intent === "analyze"
          ? { import: 0, scanning: 1, results: 2 }
          : { import: 0, analyze: 1, review: 2, render: 3, done: 3 };
    const cur = order[phase] ?? 0;
    defs.forEach(([, label], idx) => {
      const cls = "ai-step" + (idx < cur ? " done" : idx === cur ? " active" : "");
      steps.append(el("span", cls, (idx < cur ? "✓ " : "") + label));
    });

    const rightBtns = el("div", "ai-row");
    if (intent === "single") {
      const newBtn = el("button", "ai-projects-btn", L("新建视频", "New video"));
      newBtn.type = "button";
      newBtn.onclick = () => {
        showProjects = false;
        pickedFile = null;
        state.job = null;
        state.jobId = "";
        segDrafts.clear();
        chatProposal = null;
        statusMsg = "";
        render();
      };
      const listBtn = el("button", "ai-projects-btn", L("项目列表", "Projects"));
      listBtn.type = "button";
      listBtn.onclick = async () => {
        showProjects = !showProjects;
        if (showProjects) await refreshJobs();
        render();
      };
      rightBtns.append(newBtn, listBtn);
    } else if (intent === "analyze") {
      const advBtn = el("button", "ai-projects-btn", L("高级素材库", "Full Library"));
      advBtn.type = "button";
      advBtn.onclick = () => openCatalog?.();
      rightBtns.append(advBtn);
    } else if (intent === "batch") {
      const advBtn = el("button", "ai-projects-btn", L("旧版批量页", "Classic Batch"));
      advBtn.type = "button";
      advBtn.onclick = () => openBatch?.();
      rightBtns.append(advBtn);
    }

    bar.append(intents, steps, rightBtns);
    return bar;
  }

  function renderImportLeft() {
    const scroll = el("div", "ai-left-scroll");
    const drop = el("label", "ai-drop");
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "video/*";
    input.hidden = true;
    input.onchange = () => {
      if (input.files?.[0]) {
        pickedFile = input.files[0];
        render();
      }
    };
    drop.append(input);
    drop.append(el("strong", "", pickedFile ? pickedFile.name : L("点击或拖入一条视频", "Click or drop a video")));
    drop.append(
      el(
        "p",
        "ai-muted",
        pickedFile
          ? (pickedFile.size / (1024 * 1024)).toFixed(1) + " MB"
          : L("分析完成后会自动停在「旁白与字幕」给你审阅和修改，再由你点击生成视频。", "After analysis, we pause at Script & Subtitles so you can review before rendering."),
      ),
    );
    drop.ondragover = (e) => {
      e.preventDefault();
      drop.classList.add("drag");
    };
    drop.ondragleave = () => drop.classList.remove("drag");
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      if (e.dataTransfer?.files?.[0]) {
        pickedFile = e.dataTransfer.files[0];
        render();
      }
    };
    scroll.append(drop);
    scroll.append(renderVoicePicker(singleVoice, (v) => { singleVoice = v; }));
    scroll.append(renderStylePicker(singleStyle, (v) => { singleStyle = v; }));

    const briefCard = el("div", "ai-card");
    briefCard.append(el("h3", "ai-section-title", L("创作要求（可选）", "Creative brief (optional)")));
    const ta = el("textarea", "ai-brief");
    ta.placeholder = L(
      "例如：这是在海族馆拍的鱼群和珊瑚，用朋友聊天的口吻讲解",
      "e.g. Aquarium fish and coral, keep the tone casual and conversational",
    );
    ta.value = briefDraft;
    ta.oninput = () => {
      briefDraft = ta.value;
    };
    briefCard.append(ta);
    scroll.append(briefCard);
    if (statusMsg) scroll.append(el("p", "ai-status-line " + statusTone, statusMsg));

    const footer = el("div", "ai-left-footer");
    const cta = el("button", "btn primary", busy ? L("正在导入…", "Importing…") : L("分析并写旁白", "Analyze & Write Script"));
    cta.type = "button";
    cta.disabled = !pickedFile || busy;
    cta.onclick = () => uploadSingle(pickedFile);
    footer.append(cta);
    return { scroll, footer };
  }

  const videoLabel = (item) => {
    const raw = item?.video?.name || item?.video?.path || "";
    return raw ? String(raw).split("/").pop() : item?.id || "";
  };

  function renderProjectsLeft() {
    const scroll = el("div", "ai-left-scroll");
    scroll.append(el("h3", "ai-section-title", L("最近项目", "Recent projects")));
    const list = el("div", "ai-project-list");
    if (!jobsCache.length) list.append(el("p", "ai-muted", L("暂无项目", "No projects yet")));
    for (const card of jobsCache) {
      const row = el("div", "ai-project-item");
      const info = el("div");
      info.append(el("strong", "", videoLabel(card)));
      info.append(el("p", "ai-muted", card.complete ? L("已完成", "Done") : L("待继续", "In progress")));
      row.append(info);
      row.onclick = async () => {
        showProjects = false;
        segDrafts.clear();
        chatProposal = null;
        await loadJob(card.id);
        render();
      };
      list.append(row);
    }
    scroll.append(list);
    return { scroll, footer: el("div", "ai-left-footer") };
  }

  function renderAnalysisFeed(job) {
    const scroll = el("div", "ai-left-scroll");
    const stage = state.stage || job.active_stage || "vlm";
    scroll.append(
      el(
        "h3",
        "ai-section-title",
        stage === "script"
          ? L("正在根据画面撰写旁白…", "Writing narration from scenes…")
          : L("正在实时分析视频画面…", "Analyzing video scenes…"),
      ),
    );
    const prog = el("progress", "ai-progress");
    if (state.progress?.total) {
      prog.max = state.progress.total;
      prog.value = state.progress.done || 0;
    }
    scroll.append(prog);

    const liveItems =
      stage === "vlm" && job.analysis_frames?.length
        ? job.analysis_frames
        : (job.scenes || []).map((s) => ({
            id: s.id,
            start: s.start,
            end: s.end,
            summary: s.summary,
            url: s.frame_urls?.[0] || "",
          }));

    if (!liveItems.length) {
      scroll.append(el("p", "ai-muted", L("正在切分镜头并抽取关键帧…", "Detecting shots and extracting keyframes…")));
    } else {
      for (const item of liveItems) {
        const card = el("div", "ai-feed-item" + (state.focusScene === item.id ? " active" : ""));
        if (item.url) {
          const img = el("img");
          img.src = authedUrl(item.url);
          img.alt = "";
          card.append(img);
        }
        const copy = el("div");
        copy.append(el("div", "ai-feed-meta", `#${item.id} · ${fmt(item.start)}${item.end ? " – " + fmt(item.end) : ""}`));
        copy.append(el("div", "ai-feed-summary", item.summary || L("等待画面描述…", "Waiting for scene description…")));
        card.append(copy);
        card.onclick = () => seekPreview(item.start);
        scroll.append(card);
      }
    }

    const footer = el("div", "ai-left-footer");
    const cancel = el("button", "btn danger", L("取消", "Cancel"));
    cancel.type = "button";
    cancel.onclick = () => cancelJob(job.id, job.active_run_id);
    footer.append(cancel);
    return { scroll, footer };
  }

  function renderScriptWorkspace(job) {
    const scroll = el("div", "ai-left-scroll");
    const pending = job.status?.pending_stages || [];
    const running = job.runtime_state === "running" || job.runtime_state === "queued";
    const waitingReview = !running && pending[0] === "tts";

    scroll.append(
      el(
        "h3",
        "ai-section-title",
        waitingReview
          ? L("旁白与字幕已生成（请确认或直接修改）", "Script & Subtitles ready (review or edit inline)")
          : L("旁白与字幕（随时点击修改）", "Script & Subtitles (always editable)"),
      ),
    );
    if (running) {
      const prog = el("progress", "ai-progress");
      if (state.progress?.total) {
        prog.max = state.progress.total;
        prog.value = state.progress.done || 0;
      }
      scroll.append(el("p", "ai-status-line", L("正在生成配音与成片…", "Generating voiceover and rendering…")));
      scroll.append(prog);
    }

    const sceneById = new Map((job.scenes || []).map((s) => [s.id, s]));
    const segs = job.segments || [];
    if (!segs.length) {
      scroll.append(el("p", "ai-muted", L("当前没有旁白段，可在下方输入要求让 AI 重新生成。", "No narration segments yet. Ask AI below to write one.")));
    }

    for (const seg of segs) {
      const draft = segDrafts.has(seg.id) ? segDrafts.get(seg.id) : seg.text;
      const dirty = draft !== seg.text;
      const card = el("div", "ai-seg-card" + (dirty ? " dirty" : ""));
      const sHead = el("div", "ai-seg-head");
      const firstScene = seg.scene_ids?.[0] ? sceneById.get(seg.scene_ids[0]) : null;
      const thumbUrl = firstScene?.frame_urls?.[0];
      if (thumbUrl) {
        const img = el("img", "ai-seg-thumb");
        img.src = authedUrl(thumbUrl);
        img.alt = "";
        img.onclick = () => seekPreview(seg.start);
        sHead.append(img);
      }
      const timeBtn = el("button", "ai-seg-time", `#${seg.id} · ${fmt(seg.start)}`);
      timeBtn.type = "button";
      timeBtn.onclick = () => seekPreview(seg.start);
      sHead.append(timeBtn);
      card.append(sHead);

      const ta = el("textarea", "ai-seg-text");
      ta.value = draft;
      ta.disabled = running || busy;
      ta.oninput = () => {
        segDrafts.set(seg.id, ta.value);
        const nowDirty = ta.value !== seg.text;
        card.classList.toggle("dirty", nowDirty);
        saveBtn.hidden = !nowDirty;
      };
      ta.onkeydown = (e) => {
        if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && ta.value !== seg.text) {
          saveSegment(job.id, seg.id, ta.value);
        }
      };
      card.append(ta);

      const actions = el("div", "ai-seg-actions");
      const saveBtn = el("button", "btn compact primary", L("保存这一句", "Save line"));
      saveBtn.type = "button";
      saveBtn.hidden = !dirty;
      saveBtn.onclick = () => saveSegment(job.id, seg.id, ta.value);
      actions.append(saveBtn);
      card.append(actions);
      scroll.append(card);
    }

    if (job.scenes?.length) {
      const det = document.createElement("details");
      det.className = "ai-card";
      const sum = document.createElement("summary");
      sum.textContent = L(`查看画面分析结果（${job.scenes.length} 个镜头）`, `View scene analysis (${job.scenes.length} shots)`);
      sum.style.cursor = "pointer";
      det.append(sum);
      for (const s of job.scenes) {
        const p = el("p", "ai-muted", `#${s.id} [${fmt(s.start)}–${fmt(s.end)}] ${s.summary || ""}`);
        p.style.marginTop = "6px";
        p.style.cursor = "pointer";
        p.onclick = () => seekPreview(s.start);
        det.append(p);
      }
      scroll.append(det);
    }

    if (chatProposal?.plan) {
      const plan = chatProposal.plan;
      const box = el("div", "ai-proposal");
      box.append(el("strong", "", L("AI 修改预览（可直接改字）", "AI edit preview (editable)")));
      if (chatProposal.prompt) {
        box.append(el("p", "ai-muted", L(`你：${chatProposal.prompt}`, `You: ${chatProposal.prompt}`)));
      }
      if (plan.kind === "produce") {
        box.append(el("p", "ai-muted", formatProposalLines(plan)[0]));
      } else {
        const parts = plan.kind === "combined" ? [plan.lines, plan.settings].filter(Boolean) : [plan];
        let renderedAny = false;
        for (const part of parts) {
          const after = part?.after || {};
          const before = part?.before || {};
          for (const [key, val] of Object.entries(after)) {
            renderedAny = true;
            if (part.kind === "lines") {
              box.append(el("p", "ai-muted", `#${key} · ${L("原句：", "Before: ")}${before[key] ?? ""}`));
              const edit = el("textarea", "ai-seg-text");
              edit.value = String(val ?? "");
              edit.disabled = busy;
              edit.oninput = () => {
                part.after[key] = edit.value;
              };
              box.append(edit);
            } else {
              box.append(el("p", "ai-muted", `${key}：${before[key] ?? ""}  →  ${val}`));
            }
          }
        }
        if (!renderedAny) {
          box.append(el("p", "ai-muted", chatProposal.reply || L("没有检测到具体变更内容", "No concrete edits detected")));
        }
      }
      const row = el("div", "ai-seg-actions");
      const dropBtn = el("button", "btn compact", L("放弃", "Discard"));
      dropBtn.type = "button";
      dropBtn.onclick = () => {
        chatProposal = null;
        render();
      };
      const applyBtn = el("button", "btn compact primary", L("应用并重新生成视频", "Apply & rebuild video"));
      applyBtn.type = "button";
      applyBtn.onclick = () => applyProposal(job);
      row.append(dropBtn, applyBtn);
      box.append(row);
      scroll.append(box);
    }

    if (statusMsg) scroll.append(el("p", "ai-status-line " + statusTone, statusMsg));

    const footer = el("div", "ai-left-footer");
    const chatBox = el("div", "ai-chat-box");
    const cInput = el("textarea", "ai-chat-input");
    cInput.rows = 1;
    cInput.placeholder = L("对 AI 说：如“第一句说得更自然”“整体更精简”", "Tell AI: e.g. 'Make line 1 sound more natural'");
    cInput.value = chatInput;
    cInput.disabled = running || busy;
    cInput.oninput = () => {
      chatInput = cInput.value;
    };
    const sendBtn = el("button", "btn", L("发送", "Send"));
    sendBtn.type = "button";
    sendBtn.disabled = running || busy;
    sendBtn.onclick = () => sendChat(job);
    chatBox.append(cInput, sendBtn);
    footer.append(chatBox);

    const ctaRow = el("div", "ai-cta-row");
    const rightActions = el("div", "ai-row");
    if (running) {
      const cBtn = el("button", "btn danger", L("取消任务", "Cancel"));
      cBtn.type = "button";
      cBtn.onclick = () => cancelJob(job.id, job.active_run_id);
      rightActions.append(cBtn);
    } else if (pending.length) {
      const genBtn = el(
        "button",
        "btn primary",
        waitingReview ? L("确认并生成视频", "Approve & Generate Video") : L("重新生成视频", "Rebuild Video"),
      );
      genBtn.type = "button";
      genBtn.disabled = busy;
      genBtn.onclick = () => runPendingStages(job);
      rightActions.append(genBtn);
    } else if (job.has_final) {
      const dl = el("a", "btn primary", L("导出视频", "Save Copy"));
      dl.href = authedUrl(job.final_url);
      dl.download = (job.status?.artifacts?.output || "video.mp4").split("/").pop();
      const reveal = el("button", "btn", L("在文件夹中显示", "Show in Finder"));
      reveal.type = "button";
      reveal.onclick = () => api(`/api/jobs/${encodeURIComponent(job.id)}/reveal`, { method: "POST", body: {} }).catch(() => {});
      rightActions.append(reveal, dl);
    }
    const hint = el(
      "span",
      "ai-muted",
      job.has_final && !pending.length ? L("成片已生成 · 修改上方文案后可随时重新出片", "Finished · Edit lines above to rebuild anytime") : "",
    );
    ctaRow.append(hint, rightActions);
    footer.append(ctaRow);
    return { scroll, footer };
  }

  function renderPickerChecklist(entries, onChange) {
    const card = el("div", "ai-card");
    const head = el("div", "ai-row");
    head.style.justifyContent = "space-between";
    const checkedCount = entries.filter((x) => x.checked).length;
    head.append(el("strong", "", L(`已勾选 ${checkedCount} / ${entries.length} 个视频`, `${checkedCount} / ${entries.length} videos selected`)));
    const tools = el("div", "ai-row");
    const allBtn = el("button", "btn compact", L("全选", "All"));
    allBtn.type = "button";
    allBtn.onclick = () => { entries.forEach((x) => { x.checked = true; }); onChange(); };
    const noneBtn = el("button", "btn compact", L("全不选", "None"));
    noneBtn.type = "button";
    noneBtn.onclick = () => { entries.forEach((x) => { x.checked = false; }); onChange(); };
    tools.append(allBtn, noneBtn);
    head.append(tools);
    card.append(head);

    const list = el("div", "ai-project-list");
    list.style.marginTop = "8px";
    list.style.maxHeight = "220px";
    list.style.overflowY = "auto";
    entries.forEach((entry, idx) => {
      const active = localPreviewFile === entry.file;
      const row = el("div", "ai-project-item");
      if (active) row.style.borderColor = "#6b7cff";
      const left = el("div", "ai-row");
      left.style.flex = "1";
      left.style.minWidth = "0";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = entry.checked;
      cb.onclick = (e) => {
        e.stopPropagation();
        entry.checked = cb.checked;
        onChange();
      };
      const name = el("span", "", entry.file.webkitRelativePath || entry.file.name);
      name.style.overflow = "hidden";
      name.style.textOverflow = "ellipsis";
      name.style.whiteSpace = "nowrap";
      left.append(cb, name);

      const rm = el("button", "btn compact", L("移除", "Remove"));
      rm.type = "button";
      rm.onclick = (e) => {
        e.stopPropagation();
        if (localPreviewFile === entry.file) setLocalPreview(null);
        entries.splice(idx, 1);
        onChange();
      };
      row.onclick = () => {
        setLocalPreview(entry.file);
        onChange();
      };
      row.append(left, rm);
      list.append(row);
    });
    card.append(list);
    return card;
  }

  function liveProgressFromDetail(detail) {
    const events = Array.isArray(detail?.events) ? detail.events : [];
    let focusId = null;
    let done = 0;
    let total = 0;
    let elapsed = 0;
    for (let i = events.length - 1; i >= 0; i--) {
      const ev = events[i];
      if (!ev) continue;
      if (focusId === null && ev.type === "scene_focus" && ev.scene_id) focusId = ev.scene_id;
      if (!total && ev.type === "progress" && ev.total) {
        done = Number(ev.done) || 0;
        total = Number(ev.total) || 0;
      }
      if (!elapsed && ev.type === "log" && typeof ev.msg === "string") {
        const m = ev.msg.match(/(\d+)s elapsed/);
        if (m) elapsed = Number(m[1]);
      }
      if (focusId !== null && total && elapsed) break;
    }
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    const duration = Number(detail?.video?.duration) || 0;
    return { focusId, done, total, pct, elapsed, duration };
  }

  function renderBatchLeft() {
    const scroll = el("div", "ai-left-scroll");
    const pickerCard = el("div", "ai-card");
    pickerCard.append(el("strong", "", L("添加视频到批量队列", "Add videos to batch queue")));
    pickerCard.append(el("p", "ai-muted", L("可自由多选文件，或加载整个文件夹后勾选需要处理的视频。", "Pick specific files or load a folder and uncheck anything you want to skip.")));
    const pickRow = el("div", "ai-row");
    pickRow.style.marginTop = "10px";
    const filesInput = document.createElement("input");
    filesInput.type = "file";
    filesInput.accept = "video/*";
    filesInput.multiple = true;
    filesInput.hidden = true;
    filesInput.onchange = () => {
      const picked = filterVideoFiles(filesInput.files).map((file) => ({ file, checked: true }));
      if (picked.length) { batchFiles = picked; render(); }
    };
    const dirInput = document.createElement("input");
    dirInput.type = "file";
    dirInput.setAttribute("webkitdirectory", "");
    dirInput.multiple = true;
    dirInput.hidden = true;
    dirInput.onchange = () => {
      const picked = filterVideoFiles(dirInput.files).map((file) => ({ file, checked: true }));
      if (picked.length) { batchFiles = picked; render(); }
    };
    const pickFilesBtn = el("button", "btn", L("选择多个视频", "Choose videos"));
    pickFilesBtn.type = "button";
    pickFilesBtn.onclick = () => filesInput.click();
    const pickDirBtn = el("button", "btn", L("选择文件夹", "Choose folder"));
    pickDirBtn.type = "button";
    pickDirBtn.onclick = () => dirInput.click();
    pickRow.append(filesInput, dirInput, pickFilesBtn, pickDirBtn);
    pickerCard.append(pickRow);
    scroll.append(pickerCard);

    if (batchFiles.length) scroll.append(renderPickerChecklist(batchFiles, render));
    scroll.append(renderVoicePicker(batchVoice, (v) => { batchVoice = v; }));
    scroll.append(renderStylePicker(batchStyle, (v) => { batchStyle = v; }));

    const opt = el("div", "ai-card");
    const row = el("div", "ai-row");
    row.style.justifyContent = "space-between";
    row.append(el("strong", "", L("执行模式", "Run mode")));
    const pills = el("div", "ai-mode-pills");
    const autoBtn = el("button", "", L("直接出片", "Full auto"));
    autoBtn.type = "button";
    autoBtn.setAttribute("aria-pressed", String(!batchReview));
    autoBtn.onclick = () => { batchReview = false; render(); };
    const revBtn = el("button", "", L("先生成文案待审", "Script review first"));
    revBtn.type = "button";
    revBtn.setAttribute("aria-pressed", String(batchReview));
    revBtn.onclick = () => { batchReview = true; render(); };
    pills.append(autoBtn, revBtn);
    row.append(pills);
    opt.append(row);

    const ta = el("textarea", "ai-brief");
    ta.style.marginTop = "10px";
    ta.placeholder = L("统一创作要求（可选）", "Shared creative brief (optional)");
    ta.value = batchBrief;
    ta.oninput = () => { batchBrief = ta.value; };
    opt.append(ta);
    scroll.append(opt);

    if (batchItems.length) {
      scroll.append(el("h3", "ai-section-title", L(`处理队列（${batchItems.length}）`, `Queue (${batchItems.length})`)));
      const list = el("div", "ai-project-list");
      for (const item of batchItems) {
        const card = el("div", "ai-project-item");
        const left = el("div");
        left.append(el("strong", "", item.name));
        if (item.error) left.append(el("p", "ai-status-line error", item.error));
        const badgeCls =
          item.status === "done" ? "ai-badge ok" : item.status === "failed" ? "ai-badge err" : "ai-badge busy";
        const prog = item.id && batchActiveDetail?.id === item.id ? liveProgressFromDetail(batchActiveDetail) : null;
        const pctLabel = item.status === "running" && prog?.total ? ` ${prog.pct}%` : "";
        const badgeText =
          item.status === "done" ? L("已完成", "Done")
            : item.status === "review" ? L("待审阅", "Review")
              : item.status === "failed" ? L("失败", "Failed")
                : item.status === "running" ? (stageLabel(item.stage) + pctLabel)
                  : L("排队中", "Queued");
        const rightGroup = el("div", "ai-row");
        rightGroup.append(el("span", badgeCls, badgeText));
        if (item.id && (item.status === "queued" || item.status === "running")) {
          const cancelBtn = el("button", "btn compact", item.status === "queued" ? L("移出队列", "Remove") : L("取消", "Cancel"));
          cancelBtn.type = "button";
          cancelBtn.onclick = async (e) => {
            e.stopPropagation();
            try {
              await api(`/api/jobs/${encodeURIComponent(item.id)}/cancel`, {
                method: "POST",
                body: {},
              });
              if (item.status === "queued") {
                batchItems = batchItems.filter((x) => x.id !== item.id);
              } else {
                item.status = "canceled";
              }
              showToast?.(item.status === "queued" ? L("已移出队列", "Removed from queue") : L("已请求取消", "Cancellation requested"));
              render();
            } catch (err) {
              statusMsg = err.message || String(err);
              statusTone = "error";
              render();
            }
          };
          rightGroup.append(cancelBtn);
        }
        card.append(left, rightGroup);
        if (item.id && (item.id === (batchSelectedId || batchItems.find((i) => i.status === "running")?.id))) {
          card.style.borderColor = "#6b7cff";
        }
        card.onclick = async () => {
          if (!item.id) return;
          batchSelectedId = item.id;
          try {
            batchActiveDetail = await api(`/api/jobs/${encodeURIComponent(item.id)}`);
          } catch {
            // keep last detail
          }
          render();
        };
        list.append(card);
      }
      scroll.append(list);
    }

    if (statusMsg) scroll.append(el("p", "ai-status-line " + statusTone, statusMsg));

    const footer = el("div", "ai-left-footer");
    const cta = el("div", "ai-cta-row");
    const refresh = el("button", "btn", L("刷新队列", "Refresh"));
    refresh.type = "button";
    refresh.hidden = !batchItems.length;
    refresh.onclick = () => refreshBatchQueue();
    const start = el("button", "btn primary", busy ? L("正在上传…", "Uploading…") : L("开始批量出片", "Start Batch"));
    start.type = "button";
    start.disabled = !batchFiles.some((x) => x.checked) || busy;
    start.onclick = () => startBatch();
    cta.append(refresh, start);
    footer.append(cta);
    return { scroll, footer };
  }

  function filteredCatalogItems() {
    const q = catQuery.trim().toLowerCase();
    return catItems.filter((item) => {
      if (catOrient === "h" && !(item.width >= item.height)) return false;
      if (catOrient === "v" && !(item.height > item.width)) return false;
      if (!q) return true;
      const hay = `${item.title || ""} ${item.description || ""} ${item.name || ""} ${(item.tags || []).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderAnalyzeLeft() {
    const scroll = el("div", "ai-left-scroll");
    if (catCollections.length) {
      const savedRow = el("div", "ai-row");
      const sel = el("select", "ai-select");
      sel.style.flex = "1";
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent = L("选择已保存的分析结果…", "Open saved analysis…");
      sel.append(blank);
      for (const col of catCollections) {
        const opt = document.createElement("option");
        opt.value = col.id;
        opt.textContent = col.name;
        opt.selected = col.id === catKey;
        sel.append(opt);
      }
      sel.onchange = async () => {
        catKey = sel.value;
        catSelected.clear();
        clearCatQueue();
        catScanInfo = null;
        if (catKey) {
          await loadCatalogItems(catKey).catch((err) => {
            statusMsg = friendlyErr(err);
            statusTone = "error";
          });
        } else {
          catItems = [];
        }
        render();
      };
      savedRow.append(sel);
      scroll.append(savedRow);
    }

    const pickerCard = el("div", "ai-card");
    pickerCard.append(el("strong", "", L("添加待分析视频（只分析不出片）", "Add videos to analyze only")));
    pickerCard.append(el("p", "ai-muted", L("自动生成每个视频的标题、描述、标签和关键帧快照。选择文件夹会先列出清单供你勾选。", "Generates title, description, tags, and snapshots. Choosing a folder loads a checklist first.")));
    const pickRow = el("div", "ai-row");
    pickRow.style.marginTop = "10px";
    const filesInput = document.createElement("input");
    filesInput.type = "file";
    filesInput.accept = "video/*";
    filesInput.multiple = true;
    filesInput.hidden = true;
    filesInput.onchange = () => {
      const picked = filterVideoFiles(filesInput.files).map((file) => ({ file, checked: true }));
      if (picked.length) { catFiles = picked; render(); }
    };
    const dirInput = document.createElement("input");
    dirInput.type = "file";
    dirInput.setAttribute("webkitdirectory", "");
    dirInput.multiple = true;
    dirInput.hidden = true;
    dirInput.onchange = () => {
      const picked = filterVideoFiles(dirInput.files).map((file) => ({ file, checked: true }));
      if (picked.length) { catFiles = picked; render(); }
    };
    const pickFilesBtn = el("button", "btn", L("选择多个视频", "Choose videos"));
    pickFilesBtn.type = "button";
    pickFilesBtn.onclick = () => filesInput.click();
    const pickDirBtn = el("button", "btn", L("选择文件夹", "Choose folder"));
    pickDirBtn.type = "button";
    pickDirBtn.onclick = () => dirInput.click();
    pickRow.append(filesInput, dirInput, pickFilesBtn, pickDirBtn);
    pickerCard.append(pickRow);
    scroll.append(pickerCard);

    if (catFiles.length) scroll.append(renderPickerChecklist(catFiles, render));

    const optRow = el("div", "ai-row");
    const nameInput = el("input", "ai-input");
    nameInput.placeholder = L("集合名称（可选）", "Collection name (optional)");
    nameInput.value = catName;
    nameInput.oninput = () => { catName = nameInput.value; };
    const modeSel = el("select", "ai-select");
    const optSem = document.createElement("option");
    optSem.value = "semantic";
    optSem.textContent = L("语义分析（标题+描述+快照）", "AI Semantic (title+desc+snapshots)");
    const optBasic = document.createElement("option");
    optBasic.value = "basic";
    optBasic.textContent = L("快速技术信息+快照", "Fast metadata + snapshots");
    modeSel.append(optSem, optBasic);
    modeSel.value = catBasic ? "basic" : "semantic";
    modeSel.onchange = () => { catBasic = modeSel.value === "basic"; };
    optRow.append(nameInput, modeSel);
    scroll.append(optRow);

    if (catQueue.length && !catItems.length) {
      const qCard = el("div", "ai-card");
      const qHead = el("div", "ai-row");
      qHead.style.justifyContent = "space-between";
      const running = ["running", "queued"].includes(catScanState);
      qHead.append(el("strong", "", L(`分析队列（${catQueue.length}）`, `Analysis queue (${catQueue.length})`)));
      if (running && catKey) {
        const cancelBtn = el("button", "btn compact", L("取消分析", "Cancel"));
        cancelBtn.type = "button";
        cancelBtn.onclick = () => cancelCatalogScan();
        qHead.append(cancelBtn);
      }
      qCard.append(qHead);
      const total = Number(catScanInfo?.total) || catQueue.length;
      const done = Math.min(total, Number(catScanInfo?.done) || 0);
      if (running) {
        const pbar = el("progress", "ai-progress");
        pbar.max = total;
        pbar.value = done;
        qCard.append(pbar);
        const pct = total > 0 ? Math.round((done / total) * 100) : 0;
        const elText = catScanInfo?.elapsed ? ` · ${L("已用 ", "elapsed ")}${fmt(catScanInfo.elapsed)}` : "";
        qCard.append(el("p", "ai-muted", `${L("进度", "Progress")} ${done}/${total} (${pct}%)${elText}`));
      }
      const list = el("div", "ai-project-list");
      list.style.marginTop = "8px";
      const curName = catScanInfo?.current || "";
      catQueue.forEach((entry, idx) => {
        const isCurrent = running && (curName ? entry.name === curName : idx === Math.min(done, catQueue.length - 1));
        const isSel = (catQueueSelected || curName) === entry.name || (!catQueueSelected && !curName && idx === 0);
        const row = el("div", "ai-project-item");
        if (isSel) row.style.borderColor = "#6b7cff";
        const nameEl = el("span", "", entry.name);
        nameEl.style.overflow = "hidden";
        nameEl.style.textOverflow = "ellipsis";
        nameEl.style.whiteSpace = "nowrap";
        const badgeText = catScanState === "canceled" ? L("已取消", "Canceled")
          : catScanState === "failed" ? L("已中断", "Stopped")
            : isCurrent ? L("分析中", "Analyzing")
              : running && idx < done ? L("已完成", "Done")
                : L("等待中", "Queued");
        const badge = el("span", "ai-badge " + (isCurrent ? "busy" : catScanState === "failed" || catScanState === "canceled" ? "err" : ""), badgeText);
        row.append(nameEl, badge);
        row.onclick = () => {
          catQueueSelected = entry.name;
          render();
        };
        list.append(row);
      });
      qCard.append(list);
      scroll.append(qCard);
    } else if (["running", "queued"].includes(catScanState)) {
      scroll.append(el("p", "ai-status-line", L("正在分析视频集合…", "Analyzing clips…")));
      scroll.append(el("progress", "ai-progress"));
    }

    if (catItems.length) {
      const filterRow = el("div", "ai-row");
      const qInput = el("input", "ai-input");
      qInput.type = "search";
      qInput.placeholder = L("搜索标题、描述或标签…", "Filter by title, description, or tag…");
      qInput.value = catQuery;
      qInput.oninput = () => { catQuery = qInput.value; render(); };
      const oriSel = el("select", "ai-select");
      [["all", L("全部画幅", "All")], ["h", L("横屏", "Landscape")], ["v", L("竖屏", "Portrait")]].forEach(([v, txt]) => {
        const o = document.createElement("option");
        o.value = v;
        o.textContent = txt;
        o.selected = catOrient === v;
        oriSel.append(o);
      });
      oriSel.onchange = () => { catOrient = oriSel.value; render(); };
      filterRow.append(qInput, oriSel);
      scroll.append(filterRow);

      const shown = filteredCatalogItems();
      scroll.append(el("h3", "ai-section-title", L(`分析结果（${shown.length} / ${catItems.length}）`, `Results (${shown.length} / ${catItems.length})`)));
      const grid = el("div", "ai-card-grid");
      for (const item of shown) {
        const isSel = catSelected.has(item.id);
        const card = el("div", "ai-clip-card" + (isSel ? " selected" : ""));
        if (item.thumbnail) {
          const img = el("img", "ai-clip-thumb");
          img.src = authedUrl(`/api/catalogs/${encodeURIComponent(catKey)}/preview/${item.thumbnail}`);
          img.alt = "";
          card.append(img);
        }
        const body = el("div", "ai-clip-body");
        const top = el("div", "ai-row");
        top.style.justifyContent = "space-between";
        top.append(el("div", "ai-clip-title", item.title || item.name));
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = isSel;
        cb.style.width = "18px";
        cb.style.height = "18px";
        cb.style.accentColor = "#6b7cff";
        cb.style.cursor = "pointer";
        cb.style.flex = "none";
        cb.onclick = (e) => {
          e.stopPropagation();
          if (cb.checked) catSelected.add(item.id);
          else catSelected.delete(item.id);
          catPreviewIdx = item.id;
          render();
        };
        top.append(cb);
        body.append(top);
        body.append(el("div", "ai-clip-desc", item.description || item.name));
        const meta = el("div", "ai-tags");
        meta.append(el("span", "ai-badge", fmt(item.duration)));
        if (item.width && item.height) meta.append(el("span", "ai-badge", `${item.width}×${item.height}`));
        for (const tag of (item.tags || []).slice(0, 3)) {
          meta.append(el("span", "ai-badge", tag));
        }
        body.append(meta);
        card.append(body);
        card.setAttribute("aria-pressed", String(isSel));
        card.onclick = () => {
          if (catSelected.has(item.id)) catSelected.delete(item.id);
          else catSelected.add(item.id);
          catPreviewIdx = item.id;
          render();
        };
        grid.append(card);
      }
      scroll.append(grid);
    }

    if (statusMsg) scroll.append(el("p", "ai-status-line " + statusTone, statusMsg));

    const footer = el("div", "ai-left-footer");
    const row = el("div", "ai-cta-row");
    const leftBtns = el("div", "ai-row");
    if (catItems.length) {
      const exp = el("button", "btn", L("导出分析 JSON", "Export JSON"));
      exp.type = "button";
      exp.onclick = () => exportCatalogJson();
      leftBtns.append(exp);
    }
    const rightBtns = el("div", "ai-row");
    if (catSelected.size) {
      const prod = el("button", "btn primary", L(`选中 ${catSelected.size} 条去出片`, `Produce ${catSelected.size} selected`));
      prod.type = "button";
      prod.disabled = busy;
      prod.onclick = () => produceSelectedFromCatalog();
      rightBtns.append(prod);
    }
    const scanBtn = el("button", "btn" + (catSelected.size ? "" : " primary"), L("开始分析", "Start Analysis"));
    scanBtn.type = "button";
    scanBtn.disabled = !catFiles.some((x) => x.checked) || busy;
    scanBtn.onclick = () => startCatalogScan();
    rightBtns.append(scanBtn);
    row.append(leftBtns, rightBtns);
    footer.append(row);
    return { scroll, footer };
  }

  function renderRight(job, phase) {
    const right = el("div", "ai-right");
    const head = el("div", "ai-preview-head");
    const stage = el("div", "ai-preview-stage");

    if (intent === "analyze") {
      const item = catItems.find((i) => i.id === catPreviewIdx);
      if (localPreviewUrl && catFiles.some((x) => x.file === localPreviewFile)) {
        head.append(el("span", "ai-muted", localPreviewName));
        stage.append(reuseVideo(localPreviewUrl));
        right.append(head, stage);
        return right;
      }
      if (catQueue.length && !catItems.length) {
        const running = ["running", "queued"].includes(catScanState);
        const curName = catScanInfo?.current || "";
        const target = catQueue.find((q) => q.name === catQueueSelected)
          || (curName ? catQueue.find((q) => q.name === curName) : null)
          || catQueue[0];
        head.append(el("strong", "", target ? target.name : L("分析预览", "Analysis preview")));
        if (running) {
          const rightTools = el("div", "ai-row");
          rightTools.append(el("span", "ai-badge busy", L("分析中", "Analyzing")));
          if (catKey) {
            const cBtn = el("button", "btn compact", L("取消分析", "Cancel"));
            cBtn.type = "button";
            cBtn.onclick = () => cancelCatalogScan();
            rightTools.append(cBtn);
          }
          head.append(rightTools);
        }
        if (target?.url) {
          stage.append(reuseVideo(target.url));
        } else {
          stage.append(el("div", "ai-empty-preview", L("正在后台分析视频，完成后可点击卡片预览。", "Analyzing in the background. Click any card once complete to preview.")));
        }
        const total = Number(catScanInfo?.total) || catQueue.length;
        const done = Math.min(total, Number(catScanInfo?.done) || 0);
        const pct = total > 0 ? Math.round((done / total) * 100) : 0;
        const detailLine = catScanInfo?.message || (running ? L("正在识别视频与提取关键帧…", "Scanning video and extracting keyframes…") : statusMsg || "");
        if (detailLine || running) {
          stage.append(el("div", "ai-analysis-banner", `${done}/${total} (${pct}%) · ${detailLine}`));
        }
        right.append(head, stage);
        return right;
      }
      if (item) {
        head.append(el("strong", "", item.title || item.name));
        head.append(el("span", "ai-muted", `${fmt(item.duration)} · ${item.width}×${item.height}`));
        const video = document.createElement("video");
        video.controls = true;
        video.playsInline = true;
        video.preload = "metadata";
        video.src = authedUrl(`/api/catalogs/${encodeURIComponent(catKey)}/preview/${catRevision}/${item.id}/video`);
        stage.append(video);
        right.append(head, stage);
        if (item.keyframes?.length) {
          const strip = el("div", "ai-keyframe-strip");
          for (const kf of item.keyframes) {
            const img = el("img");
            img.src = authedUrl(`/api/catalogs/${encodeURIComponent(catKey)}/preview/${kf.path}`);
            img.title = fmt(kf.time);
            strip.append(img);
          }
          right.append(strip);
        }
        if (item.description) right.append(el("p", "ai-muted", item.description));
      } else {
        head.append(el("span", "ai-muted", L("素材预览", "Clip preview")));
        stage.append(el("div", "ai-empty-preview", L("分析完成后，点击任意卡片即可预览视频与全部快照。", "Click any analyzed card to preview the clip and snapshots.")));
        right.append(head, stage);
      }
      return right;
    }

    if (intent === "batch") {
      if (localPreviewUrl && batchFiles.some((x) => x.file === localPreviewFile)) {
        head.append(el("span", "ai-muted", localPreviewName));
        const video = document.createElement("video");
        video.controls = true;
        video.playsInline = true;
        video.preload = "metadata";
        video.src = localPreviewUrl;
        stage.append(video);
        right.append(head, stage);
        return right;
      }
      const activeItem = batchItems.find((i) => i.id === batchSelectedId)
        || batchItems.find((i) => i.status === "running")
        || batchItems[0];
      const detail = activeItem && batchActiveDetail?.id === activeItem.id ? batchActiveDetail : null;
      head.append(el("strong", "", activeItem ? activeItem.name : L("批量预览", "Batch preview")));
      if (activeItem) {
        const rightTools = el("div", "ai-row");
        const stageText = activeItem.status === "done" ? L("已完成", "Done")
          : activeItem.status === "review" ? L("待审阅", "Review")
            : activeItem.status === "failed" ? L("失败", "Failed")
              : activeItem.status === "running" ? stageLabel(activeItem.stage)
                : L("排队中", "Queued");
        rightTools.append(el("span", "ai-badge " + (activeItem.status === "done" ? "ok" : activeItem.status === "failed" ? "err" : "busy"), stageText));
        if (activeItem.id) {
          const openBtn = el("button", "btn compact", L("打开详情", "Open"));
          openBtn.type = "button";
          openBtn.onclick = async () => {
            intent = "single";
            await loadJob(activeItem.id);
            render();
          };
          rightTools.append(openBtn);
        }
        head.append(rightTools);
      }

      if (detail && activeItem?.status === "running" && detail.analysis_frames?.length) {
        const prog = liveProgressFromDetail(detail);
        const frame = (prog.focusId && detail.analysis_frames.find((f) => f.id === prog.focusId))
          || detail.analysis_frames.find((f) => f.summary)
          || detail.analysis_frames[0];
        stage.append(reuseImg(frame.url));
        const durText = prog.duration ? ` / ${fmt(prog.duration)}` : "";
        const pctText = prog.total ? ` · ${prog.done}/${prog.total} (${prog.pct}%)` : "";
        const elText = prog.elapsed ? ` · ${L("已用 ", "elapsed ")}${fmt(prog.elapsed)}` : "";
        stage.append(
          el(
            "div",
            "ai-analysis-banner",
            `#${frame.id} · ${fmt(frame.start)}${durText}${pctText}${elText} — ${frame.summary || L("正在理解画面…", "Analyzing scene…")}`,
          ),
        );
      } else if (detail && (detail.has_final && detail.final_url || detail.source_url)) {
        const rawSrc = detail.has_final && detail.final_url ? detail.final_url : detail.source_url;
        stage.append(reuseVideo(rawSrc));
      } else {
        stage.append(
          el(
            "div",
            "ai-empty-preview",
            activeItem
              ? L("正在准备画面与分析进度，请稍候…", "Preparing live preview and progress…")
              : L("上传多条视频后，这里会实时展示当前正在处理的视频画面与文案。", "Add videos to see live frame analysis and script progress here."),
          ),
        );
      }
      right.append(head, stage);

      if (detail) {
        const liveNotes = el("div", "ai-card");
        liveNotes.style.maxHeight = "190px";
        liveNotes.style.overflowY = "auto";
        const prog = liveProgressFromDetail(detail);
        if (activeItem?.status === "running" && prog.total) {
          const pbar = el("progress", "ai-progress");
          pbar.max = prog.total;
          pbar.value = prog.done;
          liveNotes.append(pbar);
          const durText = prog.duration ? ` · ${L("视频总长", "Duration")} ${fmt(prog.duration)}` : "";
          const elText = prog.elapsed ? ` · ${L("已耗时", "Elapsed")} ${fmt(prog.elapsed)}` : "";
          liveNotes.append(el("p", "ai-status-line", `${L("进度", "Progress")} ${prog.done}/${prog.total} (${prog.pct}%)${durText}${elText}`));
        }
        if (detail.segments?.length) {
          liveNotes.append(el("strong", "", L("已生成旁白", "Generated script")));
          for (const seg of detail.segments) {
            liveNotes.append(el("p", "ai-muted", `#${seg.id} · ${fmt(seg.start)}  ${seg.text}`));
          }
        } else if (detail.scenes?.length) {
          const analyzed = detail.scenes.filter((s) => s.summary);
          if (analyzed.length) {
            liveNotes.append(
              el(
                "strong",
                "",
                L(
                  `已分析 ${analyzed.length}/${detail.scenes.length} 个镜头`,
                  `${analyzed.length}/${detail.scenes.length} scenes analyzed`,
                ),
              ),
            );
            for (const s of analyzed.slice(-4)) {
              liveNotes.append(el("p", "ai-muted", `#${s.id} · ${fmt(s.start)}  ${s.summary}`));
            }
          } else {
            liveNotes.append(
              el(
                "p",
                "ai-muted",
                L(
                  `已切分 ${detail.scenes.length} 个镜头，正在逐个理解画面…`,
                  `Detected ${detail.scenes.length} scenes; analyzing frames…`,
                ),
              ),
            );
          }
        } else {
          liveNotes.append(el("p", "ai-muted", L("正在提取关键帧并理解画面内容…", "Extracting keyframes and analyzing scenes…")));
        }
        right.append(liveNotes);
      }
      return right;
    }

    if (job) {
      const toggles = el("div", "ai-intents");
      const srcBtn = el("button", "", L("原片预览", "Source"));
      srcBtn.type = "button";
      const finalActive = previewMode === "final" || (previewMode === "auto" && job.has_final && !(job.status?.pending_stages || []).length);
      srcBtn.setAttribute("aria-pressed", String(!finalActive));
      srcBtn.onclick = () => { previewMode = "source"; render(); };
      const finBtn = el("button", "", L("成片预览", "Output"));
      finBtn.type = "button";
      finBtn.disabled = !job.has_final;
      finBtn.setAttribute("aria-pressed", String(finalActive));
      finBtn.onclick = () => { previewMode = "final"; render(); };
      toggles.append(srcBtn, finBtn);
      head.append(toggles);
      head.append(el("span", "ai-muted", videoLabel(job)));
    } else {
      head.append(el("span", "ai-muted", L("画面预览", "Preview")));
    }
    right.append(head);

    if (phase === "analyze" && state.stage === "vlm" && job?.analysis_frames?.length) {
      const activeFrame = job.analysis_frames.find((f) => f.id === state.focusScene) || job.analysis_frames.at(-1);
      stage.append(reuseImg(activeFrame.url));
      stage.append(
        el(
          "div",
          "ai-analysis-banner",
          `#${activeFrame.id} · ${fmt(activeFrame.start)} — ${activeFrame.summary || L("正在理解画面…", "Analyzing scene…")}`,
        ),
      );
    } else if (job) {
      const rawSrc = effectivePreviewRawUrl(job);
      if (rawSrc) {
        const video = reuseVideo(rawSrc, "ai-video");
        const caption = el("div", "ai-preview-caption");
        caption.hidden = true;
        video.ontimeupdate = () => {
          const t = video.currentTime;
          const cue = (job.subtitles || []).find((c) => t >= c.start && t <= c.end);
          if (cue) {
            caption.textContent = cue.text;
            caption.hidden = false;
          } else {
            caption.hidden = true;
          }
        };
        stage.append(video, caption);
      } else {
        stage.append(el("div", "ai-empty-preview", L("暂无可预览视频", "No video preview available")));
      }
    } else {
      stage.append(el("div", "ai-empty-preview", L("导入视频后，这里会实时展示画面分析与成片预览。", "Import a video to see live scene analysis and output preview here.")));
    }
    right.append(stage);
    return right;
  }

  function render() {
    if (!isActive()) {
      root.hidden = true;
      return;
    }
    root.hidden = false;
    const job = state.job || null;
    const key = job ? `${job.id}:${job.active_run_id || ""}` : "";
    if (key !== lastJobKey) {
      lastJobKey = key;
    }
    const phase = phaseOf(job);
    root.textContent = "";
    root.append(renderHeader(job, phase));
    const body = el("div", "ai-body");
    const left = el("div", "ai-left");
    const content =
      intent === "batch"
        ? renderBatchLeft()
        : intent === "analyze"
          ? renderAnalyzeLeft()
          : showProjects
            ? renderProjectsLeft()
            : !job
              ? renderImportLeft()
              : phase === "analyze"
                ? renderAnalysisFeed(job)
                : renderScriptWorkspace(job);
    left.append(content.scroll, content.footer);
    body.append(left, renderRight(job, phase));
    root.append(body);
  }

  refreshVoices();

  return {
    sync() {
      render();
    },
  };
};
