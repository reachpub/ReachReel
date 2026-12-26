/* Standalone Script-First AI Creation Workspace (Phase 1: Single Video + live analysis + inline edit). */
window.bindAiStudio = function ({ state, api, authedUrl, showToast, loadJob, openBatch, openCatalog }) {
  const root = document.getElementById("ai-studio");
  if (!root) return null;

  const isZh = () => String(state.lang || "zh").toLowerCase().startsWith("zh");
  const L = (zh, en) => (isZh() ? zh : en);
  const fmt = (sec) => {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const r = Math.floor(s % 60);
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  };

  let pickedFile = null;
  let briefDraft = "";
  let busy = false;
  let statusMsg = "";
  let statusTone = "";
  let previewMode = "auto";
  let showProjects = false;
  let jobsCache = [];
  let segDrafts = new Map();
  let chatInput = "";
  let chatProposal = null;
  let lastJobKey = "";
  let activeSegId = null;

  function clearRoot() {
    root.textContent = "";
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

  function phaseOf(job) {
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

  function effectivePreviewUrl(job) {
    if (!job) return "";
    if (previewMode === "final" && job.has_final && job.final_url) return authedUrl(job.final_url);
    if (previewMode === "source" && job.source_url) return authedUrl(job.source_url);
    if (job.has_final && job.final_url && !(job.status?.pending_stages || []).length) {
      return authedUrl(job.final_url);
    }
    return job.source_url ? authedUrl(job.source_url) : "";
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

  async function refreshJobs() {
    try {
      const res = await api("/api/jobs");
      jobsCache = Array.isArray(res.jobs) ? res.jobs : [];
    } catch {
      jobsCache = [];
    }
  }

  async function uploadSingle(file) {
    if (!file || busy) return;
    busy = true;
    statusMsg = L("正在导入视频并启动分析…", "Importing video and starting analysis…");
    statusTone = "";
    render();
    try {
      const query = new URLSearchParams({
        filename: file.name,
        review: "1", // Single video ALWAYS pauses at Script & Subtitles for review/editing.
      });
      const headers = { "X-ReachReel-Token": state.token || "" };
      if (file.type) headers["Content-Type"] = file.type;
      if (briefDraft.trim()) headers["X-ReachReel-Brief"] = encodeURIComponent(briefDraft.trim());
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
      await loadJob(data.id);
      render();
    } catch (err) {
      statusMsg = err.message || String(err);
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
      statusMsg = L("已保存修改，点击「重新生成视频」更新成片", "Saved. Click Rebuild video to update output.");
      statusTone = "ok";
      if (res.job) await loadJob(jobId, { keepSelection: true, automatic: true });
    } catch (err) {
      statusMsg = err.message || String(err);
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
      statusMsg = err.message || String(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function cancelJob(job) {
    if (!job) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, {
        method: "POST",
        body: { run_id: job.active_run_id },
      });
      showToast?.(L("已请求取消", "Cancellation requested"));
    } catch (err) {
      statusMsg = err.message || String(err);
      statusTone = "error";
      render();
    }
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
      chatProposal = res.proposal || res;
      if (chatProposal && chatProposal.reply && !chatProposal.action && !(chatProposal.changes?.lines?.length)) {
        statusMsg = chatProposal.reply;
        chatProposal = null;
      } else {
        statusMsg = "";
      }
    } catch (err) {
      statusMsg = err.message || String(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  async function applyProposal(job) {
    if (!job || !chatProposal || busy) return;
    busy = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(job.id)}/chat/apply`, {
        method: "POST",
        body: {
          plan: chatProposal.plan || chatProposal,
          produce: true,
          ui_language: state.lang || "zh-CN",
        },
      });
      chatProposal = null;
      chatInput = "";
      await loadJob(job.id, { keepSelection: true, automatic: true });
    } catch (err) {
      statusMsg = err.message || String(err);
      statusTone = "error";
    } finally {
      busy = false;
      render();
    }
  }

  function renderHeader(job, phase) {
    const bar = el("div", "ai-bar");
    const intents = el("div", "ai-intents");
    const singleBtn = el("button", "", L("单视频", "Single"));
    singleBtn.type = "button";
    singleBtn.setAttribute("aria-pressed", "true");
    singleBtn.onclick = () => {
      showProjects = false;
      render();
    };
    const batchBtn = el("button", "", L("批量出片", "Batch"));
    batchBtn.type = "button";
    batchBtn.setAttribute("aria-pressed", "false");
    batchBtn.onclick = () => openBatch?.();
    const catBtn = el("button", "", L("只做分析", "Analyze Only"));
    catBtn.type = "button";
    catBtn.setAttribute("aria-pressed", "false");
    catBtn.onclick = () => openCatalog?.();
    intents.append(singleBtn, batchBtn, catBtn);

    const steps = el("div", "ai-steps");
    const defs = [
      ["import", L("1. 导入", "1. Import")],
      ["analyze", L("2. 画面理解", "2. Understand")],
      ["review", L("3. 旁白与字幕", "3. Script & Subs")],
      ["done", L("4. 成片", "4. Export")],
    ];
    const order = { import: 0, analyze: 1, review: 2, render: 3, done: 3 };
    const cur = order[phase] ?? 0;
    defs.forEach(([, label], idx) => {
      const cls = "ai-step" + (idx < cur ? " done" : idx === cur ? " active" : "");
      steps.append(el("span", cls, (idx < cur ? "✓ " : "") + label));
    });

    const rightBtns = el("div", "ai-actions");
    rightBtns.style.display = "flex";
    rightBtns.style.gap = "8px";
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

  function renderProjectsLeft() {
    const scroll = el("div", "ai-left-scroll");
    scroll.append(el("h3", "ai-section-title", L("最近项目", "Recent projects")));
    const list = el("div", "ai-project-list");
    if (!jobsCache.length) {
      list.append(el("p", "ai-muted", L("暂无项目", "No projects yet")));
    }
    for (const card of jobsCache) {
      const row = el("div", "ai-project-item");
      const info = el("div");
      info.append(el("strong", "", card.video?.name || card.id));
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
    const titleText =
      stage === "script"
        ? L("正在根据画面撰写旁白…", "Writing narration from scenes…")
        : L("正在实时分析视频画面…", "Analyzing video scenes…");
    scroll.append(el("h3", "ai-section-title", titleText));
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
        copy.append(
          el(
            "div",
            "ai-feed-meta",
            `#${item.id} · ${fmt(item.start)}${item.end ? " – " + fmt(item.end) : ""}`,
          ),
        );
        copy.append(
          el(
            "div",
            "ai-feed-summary",
            item.summary || L("等待画面描述…", "Waiting for scene description…"),
          ),
        );
        card.append(copy);
        card.onclick = () => seekPreview(item.start);
        scroll.append(card);
      }
    }

    const footer = el("div", "ai-left-footer");
    const cancel = el("button", "btn danger", L("取消", "Cancel"));
    cancel.type = "button";
    cancel.onclick = () => cancelJob(job);
    footer.append(cancel);
    return { scroll, footer };
  }

  function renderScriptWorkspace(job) {
    const scroll = el("div", "ai-left-scroll");
    const pending = job.status?.pending_stages || [];
    const running = job.runtime_state === "running" || job.runtime_state === "queued";
    const waitingReview = !running && pending[0] === "tts";

    const head = el("h3", "ai-section-title");
    head.append(
      el(
        "span",
        "",
        waitingReview
          ? L("旁白与字幕已生成（请确认或直接修改）", "Script & Subtitles ready (review or edit inline)")
          : L("旁白与字幕（随时点击修改）", "Script & Subtitles (always editable)"),
      ),
    );
    scroll.append(head);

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
      timeBtn.onclick = () => {
        activeSegId = seg.id;
        seekPreview(seg.start);
      };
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

    if (chatProposal) {
      const box = el("div", "ai-proposal");
      box.append(el("strong", "", L("AI 修改预览", "AI edit preview")));
      box.append(el("p", "ai-muted", chatProposal.reply || JSON.stringify(chatProposal.changes || {})));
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
    const rightActions = el("div", "ai-actions");
    if (running) {
      const cBtn = el("button", "btn danger", L("取消任务", "Cancel"));
      cBtn.type = "button";
      cBtn.onclick = () => cancelJob(job);
      rightActions.append(cBtn);
    } else if (pending.length) {
      const label = waitingReview
        ? L("确认并生成视频", "Approve & Generate Video")
        : L("重新生成视频", "Rebuild Video");
      const genBtn = el("button", "btn primary", label);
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

  function renderRight(job, phase) {
    const right = el("div", "ai-right");
    const head = el("div", "ai-preview-head");
    const toggles = el("div", "ai-intents");
    if (job) {
      const srcBtn = el("button", "", L("原片预览", "Source"));
      srcBtn.type = "button";
      const finalActive = previewMode === "final" || (previewMode === "auto" && job.has_final && !(job.status?.pending_stages || []).length);
      srcBtn.setAttribute("aria-pressed", String(!finalActive));
      srcBtn.onclick = () => {
        previewMode = "source";
        render();
      };
      const finBtn = el("button", "", L("成片预览", "Output"));
      finBtn.type = "button";
      finBtn.disabled = !job.has_final;
      finBtn.setAttribute("aria-pressed", String(finalActive));
      finBtn.onclick = () => {
        previewMode = "final";
        render();
      };
      toggles.append(srcBtn, finBtn);
    }
    head.append(toggles);
    if (job?.video?.name) head.append(el("span", "ai-muted", job.video.name));
    right.append(head);

    const stage = el("div", "ai-preview-stage");
    if (phase === "analyze" && state.stage === "vlm" && job?.analysis_frames?.length) {
      const activeFrame =
        job.analysis_frames.find((f) => f.id === state.focusScene) || job.analysis_frames.at(-1);
      const img = el("img");
      img.src = authedUrl(activeFrame.url);
      img.alt = "";
      stage.append(img);
      const banner = el(
        "div",
        "ai-analysis-banner",
        `#${activeFrame.id} · ${fmt(activeFrame.start)} — ${activeFrame.summary || L("正在理解画面…", "Analyzing scene…")}`,
      );
      stage.append(banner);
    } else if (job) {
      const src = effectivePreviewUrl(job);
      if (src) {
        const video = document.createElement("video");
        video.id = "ai-video";
        video.controls = true;
        video.playsInline = true;
        video.preload = "metadata";
        video.src = src;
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
      activeSegId = null;
    }
    const phase = phaseOf(job);
    clearRoot();
    root.append(renderHeader(job, phase));
    const body = el("div", "ai-body");
    const left = el("div", "ai-left");
    const content = showProjects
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

  return {
    sync() {
      render();
    },
  };
};
