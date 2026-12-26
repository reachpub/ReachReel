/* Unified Voice Center: Built-in voices, default voice, in-app mic cloning, and AI VoiceDesign. */
window.bindVoiceCenter = function ({ state, api, showToast, openVoices, closeVoices, loadProfiles }) {
  const $ = (id) => document.getElementById(id);
  const isZh = () => String(state.lang || "zh").toLowerCase().startsWith("zh");
  const L = (zh, en) => (isZh() ? zh : en);

  const PROMPTS_ZH = [
    "大家好，今天带大家一起看看这段旅途里最难忘的瞬间。阳光洒在海面上，微风吹过，整个下午都显得特别轻松自在。",
    "欢迎来到我的频道，今天我们用几分钟时间，聊聊这趟出行里最值得分享的风景和故事，希望你会喜欢这一期内容。",
    "清晨的街道刚刚苏醒，空气里带着一点淡淡的咖啡香。放慢脚步仔细观察，生活里其实藏着很多温柔的小细节。",
    "其实拍视频最重要的不是多贵的设备，而是把当时的心情和画面真实地记录下来，多年以后再回看依然会觉得很珍贵。",
  ];
  const PROMPTS_EN = [
    "Hey everyone, welcome back. Today I want to share a few favorite moments from this trip, from quiet morning walks to the golden light by the water.",
    "Thanks for tuning in. Over the next few minutes, let's take a relaxed look at the places, sounds, and little details that made this day special.",
    "Good storytelling doesn't need fancy gear. Sometimes a clear voice and an honest moment are all it takes to bring a video to life.",
  ];

  const VOICE_LABELS_ZH = {
    zf_xiaoxiao: "小晓（清晰自然）",
    zf_xiaobei: "小北（明亮有活力）",
    zf_xiaoni: "小妮（温暖柔和）",
    zf_xiaoyi: "小艺（沉稳叙事）",
    zm_yunjian: "云健（稳重解说）",
    zm_yunxi: "云希（年轻随性）",
    zm_yunxia: "云夏（轻快活泼）",
    zm_yunyang: "云扬（低沉纪录片）",
    Serena: "Serena（自然女声）",
    Vivian: "Vivian（清亮女声）",
    Uncle_Fu: "Uncle_Fu（沉稳男声）",
    Dylan: "Dylan（自然男声）",
    Eric: "Eric（磁性男声）",
  };

  const INSTRUCT_CHIPS_ZH = [
    "温暖自然，像朋友聊天一样轻松",
    "轻快有活力，节奏明快",
    "沉稳舒缓，纪录片旁白感",
    "亲切真诚，语速稍慢",
  ];
  const INSTRUCT_CHIPS_EN = [
    "Warm, natural, conversational",
    "Bright, energetic, upbeat",
    "Calm, steady documentary narrator",
    "Friendly, relaxed, gentle pace",
  ];

  let catalogData = null; // { voices, details, default }
  let activeTab = "builtin"; // "builtin" | "clone" | "design"
  let filterLang = "zh"; // "zh" | "en" | "all"
  let filterGender = "all"; // "all" | "female" | "male"
  let filterEngine = "all"; // "all" | "kokoro" | "qwen3"
  let selectedBuiltin = { engine: "kokoro", voice: "zf_xiaoxiao", lang: "zh" };
  let promptIdx = 0;

  // Mic recording state
  let recStream = null;
  let recCtx = null;
  let recSource = null;
  let recProc = null;
  let recAnalyser = null;
  let recChunks = [];
  let recStartMs = 0;
  let recTimer = null;
  let recSampleRate = 48000;
  let recordedPcm = null; // Int16Array at 24kHz mono
  let recordedDuration = 0;
  let previewAudioUrl = "";
  let auditionAudioUrl = "";

  function stopMic(keepData = true) {
    if (recTimer) {
      clearInterval(recTimer);
      recTimer = null;
    }
    try { recProc?.disconnect(); } catch {}
    try { recSource?.disconnect(); } catch {}
    try { recAnalyser?.disconnect(); } catch {}
    if (recStream) {
      for (const track of recStream.getTracks()) track.stop();
    }
    try { recCtx?.close(); } catch {}
    recStream = recCtx = recSource = recProc = recAnalyser = null;

    const btn = $("voice-rec-toggle");
    const meter = $("voice-rec-meter-fill");
    if (btn) {
      btn.dataset.recording = "false";
      btn.textContent = L("开始录音", "Start Recording");
      btn.classList.remove("danger");
    }
    if (meter) meter.style.width = "0%";

    if (!keepData || !recChunks.length) return;
    const totalLen = recChunks.reduce((sum, arr) => sum + arr.length, 0);
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of recChunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    recChunks = [];
    const resampled = resampleTo24k(merged, recSampleRate);
    recordedPcm = floatToInt16(resampled);
    recordedDuration = recordedPcm.length / 24000;

    // Clear any previously selected file so recorded audio is active
    const fileInput = $("voice-file");
    if (fileInput) fileInput.value = "";
    const fileName = $("voice-file-name");
    if (fileName) {
      fileName.textContent = L(
        `已录制麦克风干声（${recordedDuration.toFixed(1)} 秒）`,
        `Recorded mic sample (${recordedDuration.toFixed(1)}s)`,
      );
    }

    // Play back immediately in #voice-preview
    const wavBlob = encodeWav24k(recordedPcm);
    const preview = $("voice-preview");
    if (preview) {
      if (preview.src) URL.revokeObjectURL(preview.src);
      preview.src = URL.createObjectURL(wavBlob);
      preview.hidden = false;
    }
    const clearBtn = $("voice-rec-clear");
    if (clearBtn) clearBtn.hidden = false;
    const auditionBtn = $("voice-clone-audition");
    if (auditionBtn) auditionBtn.disabled = recordedDuration < 5 || recordedDuration > 18;

    const timer = $("voice-rec-timer");
    if (timer) {
      if (recordedDuration < 5) {
        timer.textContent = L(
          `已录 ${recordedDuration.toFixed(1)} 秒（需至少 5 秒，建议 8–12 秒）`,
          `Recorded ${recordedDuration.toFixed(1)}s (need 5–18s, 8–12s recommended)`,
        );
        timer.dataset.tone = "warn";
      } else {
        timer.textContent = L(
          `录音完成：${recordedDuration.toFixed(1)} 秒，可回放试听或直接保存`,
          `Recorded ${recordedDuration.toFixed(1)}s — ready to preview or save`,
        );
        timer.dataset.tone = "ok";
      }
    }
  }

  function clearRecorded() {
    stopMic(false);
    recordedPcm = null;
    recordedDuration = 0;
    const clearBtn = $("voice-rec-clear");
    if (clearBtn) clearBtn.hidden = true;
    const timer = $("voice-rec-timer");
    if (timer) {
      timer.textContent = L("建议朗读 8–12 秒，保持环境安静", "Aim for 8–12 seconds in a quiet room");
      timer.dataset.tone = "";
    }
    const audition = $("voice-clone-audition-audio");
    if (audition) {
      audition.pause();
      audition.hidden = true;
    }
    const auditionStatus = $("voice-clone-audition-status");
    if (auditionStatus) auditionStatus.textContent = "";
  }

  function resampleTo24k(samples, srcRate) {
    if (srcRate === 24000) return samples;
    const ratio = srcRate / 24000;
    const outLen = Math.max(1, Math.round(samples.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const a = samples[idx] || 0;
      const b = samples[Math.min(idx + 1, samples.length - 1)] || a;
      out[i] = a + (b - a) * frac;
    }
    return out;
  }

  function floatToInt16(samples) {
    const out = new Int16Array(samples.length);
    for (let i = 0; i < samples.length; i++) {
      const v = Math.max(-1, Math.min(1, samples[i]));
      out[i] = v < 0 ? v * 32768 : v * 32767;
    }
    return out;
  }

  function encodeWav24k(int16) {
    const buf = new ArrayBuffer(44 + int16.byteLength);
    const v = new DataView(buf);
    const str = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
    str(0, "RIFF");
    v.setUint32(4, 36 + int16.byteLength, true);
    str(8, "WAVE");
    str(12, "fmt ");
    v.setUint32(16, 16, true);
    v.setUint16(20, 1, true);
    v.setUint16(22, 1, true);
    v.setUint32(24, 24000, true);
    v.setUint32(28, 48000, true);
    v.setUint16(32, 2, true);
    v.setUint16(34, 16, true);
    str(36, "data");
    v.setUint32(40, int16.byteLength, true);
    new Int16Array(buf, 44).set(int16);
    return new Blob([buf], { type: "audio/wav" });
  }

  async function pcmToBase64(int16) {
    const blob = new Blob([int16.buffer]);
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        resolve(res.slice(res.indexOf(",") + 1));
      };
      reader.onerror = () => reject(new Error(L("音频编码失败", "Failed to encode audio")));
      reader.readAsDataURL(blob);
    });
  }

  async function toggleMic() {
    if (recStream) {
      stopMic(true);
      return;
    }
    const errEl = $("voice-error");
    if (errEl) errEl.hidden = true;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (errEl) {
        errEl.textContent = L("当前环境不支持麦克风录音，请使用上传音频文件。", "Microphone recording is not available here. Please upload an audio file.");
        errEl.hidden = false;
      }
      return;
    }
    try {
      recStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      recCtx = new AudioCtx();
      recSampleRate = recCtx.sampleRate || 48000;
      recSource = recCtx.createMediaStreamSource(recStream);
      recAnalyser = recCtx.createAnalyser();
      recAnalyser.fftSize = 256;
      recProc = recCtx.createScriptProcessor(4096, 1, 1);
      recChunks = [];
      recProc.onaudioprocess = (e) => {
        const ch = e.inputBuffer.getChannelData(0);
        recChunks.push(new Float32Array(ch));
      };
      recSource.connect(recAnalyser);
      recAnalyser.connect(recProc);
      recProc.connect(recCtx.destination);

      recStartMs = Date.now();
      const btn = $("voice-rec-toggle");
      if (btn) {
        btn.dataset.recording = "true";
        btn.textContent = L("停止录音", "Stop Recording");
        btn.classList.add("danger");
      }
      const dataArr = new Uint8Array(recAnalyser.frequencyBinCount);
      recTimer = setInterval(() => {
        const sec = (Date.now() - recStartMs) / 1000;
        const timer = $("voice-rec-timer");
        if (timer) {
          timer.textContent = L(
            `正在录音 ${sec.toFixed(1)} 秒 / 建议 8–12 秒`,
            `Recording ${sec.toFixed(1)}s / 8–12s recommended`,
          );
          timer.dataset.tone = sec >= 5 ? "ok" : "";
        }
        if (recAnalyser) {
          recAnalyser.getByteTimeDomainData(dataArr);
          let peak = 0;
          for (let i = 0; i < dataArr.length; i++) {
            const amp = Math.abs(dataArr[i] - 128) / 128;
            if (amp > peak) peak = amp;
          }
          const fill = $("voice-rec-meter-fill");
          if (fill) fill.style.width = Math.min(100, Math.round(peak * 180)) + "%";
        }
        if (sec >= 17.5) stopMic(true);
      }, 100);
    } catch (err) {
      stopMic(false);
      if (errEl) {
        errEl.textContent = L(
          "无法访问麦克风，请在系统设置 → 隐私与安全性 → 麦克风 中允许 ReachReel Studio。",
          "Microphone access denied. Enable microphone permission for ReachReel Studio in System Settings.",
        );
        errEl.hidden = false;
      }
    }
  }

  function syncReadingPrompt(force = false) {
    const lang = $("profile-lang")?.value || (isZh() ? "zh" : "en");
    const list = lang === "en" ? PROMPTS_EN : PROMPTS_ZH;
    const text = list[promptIdx % list.length];
    const display = $("voice-prompt-text");
    if (display) display.textContent = text;
    const area = $("profile-text");
    if (area && (force || !area.value.trim() || PROMPTS_ZH.includes(area.value.trim()) || PROMPTS_EN.includes(area.value.trim()))) {
      area.value = text;
    }
  }

  async function loadCatalog() {
    try {
      catalogData = await api("/api/voices");
    } catch {
      catalogData = null;
    }
    renderDefaultBanner();
    renderBuiltinGrid();
    renderTunePanel();
    window.dispatchEvent(new CustomEvent("reachreel:voices-updated", { detail: catalogData }));
  }

  function friendlyVoiceName(voice, engine) {
    if (isZh() && VOICE_LABELS_ZH[voice]) return VOICE_LABELS_ZH[voice];
    const meta = catalogData?.details?.[voice];
    if (meta?.tone) return `${voice} (${meta.tone})`;
    return `${voice} · ${engine}`;
  }

  function defaultSummaryText() {
    const def = catalogData?.default;
    if (!def) return L("默认音色：系统自动", "Default voice: Auto");
    if (def.voice_profile) {
      return L(`当前默认音色：${def.voice_profile}（我的克隆音色）`, `Default voice: ${def.voice_profile} (Custom profile)`);
    }
    const label = friendlyVoiceName(def.voice || def.say_voice || "zf_xiaoxiao", def.engine || "kokoro");
    return L(`当前默认音色：${label} · ${def.engine || "kokoro"}`, `Default voice: ${label} · ${def.engine || "kokoro"}`);
  }

  function renderDefaultBanner() {
    const banner = $("voice-default-banner");
    if (banner) banner.textContent = defaultSummaryText();
  }

  function listBuiltinVoices() {
    const out = [];
    const groups = catalogData?.voices || {};
    const details = catalogData?.details || {};
    for (const [engine, langMap] of Object.entries(groups)) {
      for (const [locale, names] of Object.entries(langMap || {})) {
        const lang = locale.startsWith("zh") ? "zh" : "en";
        for (const name of names || []) {
          if (out.some((x) => x.engine === engine && x.voice === name)) continue;
          const meta = details[name] || {};
          out.push({
            engine,
            voice: name,
            lang,
            locale,
            gender: meta.gender || (name.startsWith("zm_") || name.startsWith("am_") || name.startsWith("bm_") ? "male" : "female"),
            tone: meta.tone || "",
          });
        }
      }
    }
    return out;
  }

  function renderBuiltinGrid() {
    const grid = $("voice-builtin-grid");
    if (!grid) return;
    grid.textContent = "";
    const def = catalogData?.default || {};
    const items = listBuiltinVoices().filter((v) => {
      if (filterLang !== "all" && v.lang !== filterLang) return false;
      if (filterGender !== "all" && v.gender !== filterGender) return false;
      if (filterEngine !== "all" && v.engine !== filterEngine) return false;
      return true;
    });
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "vc-muted";
      empty.textContent = L("当前筛选条件下没有音色", "No voices match the current filters");
      grid.appendChild(empty);
      return;
    }
    for (const item of items) {
      const isDefault = !def.voice_profile && def.engine === item.engine && def.voice === item.voice;
      const isSelected = selectedBuiltin.engine === item.engine && selectedBuiltin.voice === item.voice;
      const card = document.createElement("div");
      card.className = "vc-card" + (isSelected ? " selected" : "") + (isDefault ? " is-default" : "");
      card.onclick = () => {
        selectedBuiltin = item;
        renderBuiltinGrid();
        renderTunePanel();
      };

      const top = document.createElement("div");
      top.className = "vc-card-top";
      const name = document.createElement("strong");
      name.textContent = isZh() && VOICE_LABELS_ZH[item.voice] ? VOICE_LABELS_ZH[item.voice].split("（")[0] : item.voice;
      const badge = document.createElement("span");
      badge.className = "vc-badge";
      badge.textContent = (item.gender === "male" ? L("男声", "Male") : L("女声", "Female")) + " · " + item.engine;
      top.append(name, badge);
      card.appendChild(top);

      const desc = document.createElement("p");
      desc.className = "vc-card-desc";
      desc.textContent = item.tone || item.locale;
      card.appendChild(desc);

      const actions = document.createElement("div");
      actions.className = "vc-card-actions";
      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "btn compact";
      playBtn.textContent = L("试听", "Preview");
      playBtn.onclick = (e) => {
        e.stopPropagation();
        selectedBuiltin = item;
        renderBuiltinGrid();
        renderTunePanel();
        auditionBuiltin(item, playBtn);
      };

      const defBtn = document.createElement("button");
      defBtn.type = "button";
      defBtn.className = "btn compact" + (isDefault ? " primary" : "");
      defBtn.textContent = isDefault ? L("当前默认", "Default") : L("设为默认", "Set Default");
      defBtn.disabled = isDefault;
      defBtn.onclick = (e) => {
        e.stopPropagation();
        selectedBuiltin = item;
        saveDefaultBuiltin(item, defBtn);
      };
      actions.append(playBtn, defBtn);
      card.appendChild(actions);
      grid.appendChild(card);
    }
  }

  function renderTunePanel() {
    const title = $("vc-tune-title");
    if (!title) return;
    title.textContent = L(
      `调音与试听：${friendlyVoiceName(selectedBuiltin.voice, selectedBuiltin.engine)}`,
      `Tune & Preview: ${friendlyVoiceName(selectedBuiltin.voice, selectedBuiltin.engine)}`,
    );
    const instructWrap = $("vc-instruct-wrap");
    if (instructWrap) {
      instructWrap.hidden = selectedBuiltin.engine !== "qwen3";
    }
    const chips = $("vc-instruct-chips");
    if (chips && !chips.childElementCount) {
      const list = isZh() ? INSTRUCT_CHIPS_ZH : INSTRUCT_CHIPS_EN;
      for (const text of list) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "vc-chip";
        chip.textContent = text;
        chip.onclick = () => {
          const inp = $("vc-tune-instruct");
          if (inp) inp.value = text;
        };
        chips.appendChild(chip);
      }
    }
  }

  async function fetchWavBlob(payload) {
    const resp = await fetch("/api/voices/preview", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-ReachReel-Token": state.token || "",
      },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.message || err.error || resp.statusText);
    }
    return resp.blob();
  }

  async function auditionBuiltin(item, triggerBtn) {
    const status = $("vc-tune-status");
    const audio = $("voice-builtin-audio");
    const origText = triggerBtn?.textContent || "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = L("合成中…", "Generating…");
    }
    if (status) status.textContent = L("正在生成试听音频（首次使用该引擎可能需要加载模型）…", "Generating preview…");
    try {
      const speed = Number($("vc-tune-speed")?.value || 1.0);
      const instruct = item.engine === "qwen3" ? ($("vc-tune-instruct")?.value || "").trim() : "";
      const blob = await fetchWavBlob({
        kind: "builtin",
        engine: item.engine,
        voice: item.voice,
        content_language: item.lang === "en" ? "en" : "zh",
        speed,
        instruct,
      });
      if (previewAudioUrl) URL.revokeObjectURL(previewAudioUrl);
      previewAudioUrl = URL.createObjectURL(blob);
      if (audio) {
        audio.src = previewAudioUrl;
        audio.hidden = false;
        audio.play().catch(() => {});
      }
      if (status) status.textContent = L("试听已就绪", "Preview ready");
    } catch (err) {
      if (status) status.textContent = err.message || L("试听失败", "Preview failed");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = origText;
      }
    }
  }

  async function saveDefaultBuiltin(item, triggerBtn) {
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      const speed = Number($("vc-tune-speed")?.value || 1.0);
      const instruct = item.engine === "qwen3" ? ($("vc-tune-instruct")?.value || "").trim() : "";
      catalogData = await api("/api/voices/default", {
        method: "POST",
        body: {
          kind: "builtin",
          engine: item.engine,
          voice: item.voice,
          speed,
          instruct,
        },
      });
      renderDefaultBanner();
      renderBuiltinGrid();
      window.dispatchEvent(new CustomEvent("reachreel:voices-updated", { detail: catalogData }));
      showToast?.(L("已设为默认旁白音色", "Saved as default narration voice"));
    } catch (err) {
      showToast?.(err.message || L("保存默认音色失败", "Failed to save default voice"));
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }

  async function saveDefaultProfile(name) {
    try {
      catalogData = await api("/api/voices/default", {
        method: "POST",
        body: { kind: "profile", voice_profile: name },
      });
      renderDefaultBanner();
      renderBuiltinGrid();
      window.dispatchEvent(new CustomEvent("reachreel:voices-updated", { detail: catalogData }));
      showToast?.(L(`已将「${name}」设为默认音色`, `Set "${name}" as default voice`));
    } catch (err) {
      showToast?.(err.message || L("设置默认音色失败", "Failed to set default voice"));
    }
  }

  async function auditionCloneDraft() {
    const btn = $("voice-clone-audition");
    const status = $("voice-clone-audition-status");
    const audio = $("voice-clone-audition-audio");
    const errEl = $("voice-error");
    if (errEl) errEl.hidden = true;
    let pcmB64 = "";
    try {
      if (recordedPcm && recordedPcm.length) {
        if (recordedDuration < 5 || recordedDuration > 18) {
          throw new Error(L("录音时长需在 5–18 秒之间", "Recording must be between 5 and 18 seconds"));
        }
        pcmB64 = await pcmToBase64(recordedPcm);
      } else {
        const file = $("voice-file")?.files?.[0];
        if (!file) throw new Error(L("请先录制或选择一段 5–18 秒的音频", "Record or pick a 5–18s audio sample first"));
        const ctx = new OfflineAudioContext(1, 1, 24000);
        const decoded = await ctx.decodeAudioData(await file.arrayBuffer());
        if (decoded.duration < 5 || decoded.duration > 18) {
          throw new Error(L("音频时长需在 5–18 秒之间", "Audio must be between 5 and 18 seconds"));
        }
        const mono = new Float32Array(decoded.length);
        for (let c = 0; c < decoded.numberOfChannels; c++) {
          const s = decoded.getChannelData(c);
          for (let i = 0; i < mono.length; i++) mono[i] += s[i] / decoded.numberOfChannels;
        }
        pcmB64 = await pcmToBase64(floatToInt16(mono));
      }
      const engine = $("profile-engine")?.value || "qwen3";
      const refText = ($("profile-text")?.value || "").trim();
      if (engine === "qwen3" && !refText) {
        throw new Error(L("Qwen3 克隆需要填写录音对应的朗读文本", "Qwen3 cloning requires the reference transcript"));
      }
      if (btn) btn.disabled = true;
      if (status) status.textContent = L("正在用你的声音合成试听句（首次需要加载克隆模型）…", "Synthesizing clone preview…");
      const blob = await fetchWavBlob({
        kind: "clone_draft",
        engine,
        content_language: $("profile-lang")?.value || "zh",
        pcm: pcmB64,
        reference_text: refText,
        speed: Number($("profile-speed")?.value || 1.0),
        pitch: Number($("profile-pitch")?.value || 0),
        voice_polish: $("profile-polish")?.value || "crisp",
      });
      if (auditionAudioUrl) URL.revokeObjectURL(auditionAudioUrl);
      auditionAudioUrl = URL.createObjectURL(blob);
      if (audio) {
        audio.src = auditionAudioUrl;
        audio.hidden = false;
        audio.play().catch(() => {});
      }
      if (status) status.textContent = L("克隆效果试听已就绪，满意即可保存", "Clone preview ready — save when happy");
    } catch (err) {
      if (status) status.textContent = err.message || L("试听失败", "Preview failed");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function switchTab(tab) {
    activeTab = tab;
    const tabs = {
      builtin: $("voice-tab-builtin"),
      clone: $("voice-tab-clone"),
      design: $("voice-tab-design"),
    };
    for (const [k, btn] of Object.entries(tabs)) {
      if (btn) btn.setAttribute("aria-pressed", String(k === tab));
    }
    const builtinPanel = $("voice-builtin");
    const libPanel = $("voice-library");
    const clonePanel = $("voice-clone");
    const designPanel = $("voice-design");
    const detailsPanel = $("voice-details");

    if (builtinPanel) builtinPanel.hidden = tab !== "builtin";
    if (libPanel) libPanel.hidden = tab !== "clone";
    if (clonePanel) clonePanel.hidden = tab !== "clone";
    if (designPanel) designPanel.hidden = tab !== "design";
    if (detailsPanel && tab !== "clone") detailsPanel.hidden = true;

    if (tab === "builtin") {
      loadCatalog();
    } else if (tab === "clone") {
      syncReadingPrompt(false);
    }
  }

  function bindEvents() {
    $("voice-tab-builtin")?.addEventListener("click", () => switchTab("builtin"));
    $("voice-tab-clone")?.addEventListener("click", () => switchTab("clone"));
    $("voice-tab-design")?.addEventListener("click", () => switchTab("design"));
    $("voice-workspace-close")?.addEventListener("click", () => {
      stopMic(false);
      closeVoices(true);
    });

    // Filters
    for (const el of document.querySelectorAll("[data-vc-lang]")) {
      el.addEventListener("click", () => {
        filterLang = el.dataset.vcLang;
        for (const b of document.querySelectorAll("[data-vc-lang]")) b.setAttribute("aria-pressed", String(b === el));
        renderBuiltinGrid();
      });
    }
    for (const el of document.querySelectorAll("[data-vc-gender]")) {
      el.addEventListener("click", () => {
        filterGender = el.dataset.vcGender;
        for (const b of document.querySelectorAll("[data-vc-gender]")) b.setAttribute("aria-pressed", String(b === el));
        renderBuiltinGrid();
      });
    }
    for (const el of document.querySelectorAll("[data-vc-engine]")) {
      el.addEventListener("click", () => {
        filterEngine = el.dataset.vcEngine;
        for (const b of document.querySelectorAll("[data-vc-engine]")) b.setAttribute("aria-pressed", String(b === el));
        renderBuiltinGrid();
      });
    }

    $("vc-tune-speed")?.addEventListener("input", () => {
      const val = $("vc-tune-speed-val");
      if (val) val.textContent = Number($("vc-tune-speed").value).toFixed(2) + "x";
    });
    $("vc-tune-preview")?.addEventListener("click", () => auditionBuiltin(selectedBuiltin, $("vc-tune-preview")));
    $("vc-tune-save-default")?.addEventListener("click", () => saveDefaultBuiltin(selectedBuiltin, $("vc-tune-save-default")));

    // Clone prompt & mic recorder
    $("voice-prompt-next")?.addEventListener("click", () => {
      promptIdx++;
      syncReadingPrompt(true);
    });
    $("profile-lang")?.addEventListener("change", () => syncReadingPrompt(true));
    $("voice-rec-toggle")?.addEventListener("click", toggleMic);
    $("voice-rec-clear")?.addEventListener("click", clearRecorded);
    $("voice-clone-audition")?.addEventListener("click", auditionCloneDraft);
    $("voice-file")?.addEventListener("change", () => {
      if ($("voice-file")?.files?.[0]) {
        recordedPcm = null;
        recordedDuration = 0;
        const clearBtn = $("voice-rec-clear");
        if (clearBtn) clearBtn.hidden = true;
      }
    });
  }

  bindEvents();
  syncReadingPrompt(true);
  loadCatalog();

  return {
    switchTab,
    loadCatalog,
    saveDefaultProfile,
    getDefaultProfile: () => catalogData?.default?.voice_profile || "",
    hasRecordedAudio: () => Boolean(recordedPcm && recordedPcm.length > 0),
    getRecordedDuration: () => recordedDuration,
    getRecordedPcmBase64: () => (recordedPcm ? pcmToBase64(recordedPcm) : Promise.resolve("")),
    clearRecorded,
    stopMic,
    onOpen(section) {
      if (section === "voice-clone") switchTab("clone");
      else if (section === "voice-design") switchTab("design");
      else if (section === "voice-details" && $("voice-details-title")?.textContent) switchTab("clone");
      else switchTab("builtin");
    },
  };
};
