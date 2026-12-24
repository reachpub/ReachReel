/* Library drafts stay in this page. The saved index and projects live on disk. */
window.bindStudioCatalog = function ({$, state, tr, api, authedUrl, renderNavigation, openProject, closeVoices, refresh, scanStatus}) {
  const el = name => $("cat-" + name);
  const fields = ["theme","preset","quality","orientation","speech","no_people","dedup","limit","mode","basic","review","brief"];
  const filters = fields.slice(0, 8);
  const active = status => ["running","queued"].includes(status);
  const text = (key,n,k) => tr(key).replace("{n}",n).replace("{k}",k);
  const root = "/api/catalogs";
  const post = (path,body) => api(path + "?ui_language=" + state.lang, {method:"POST",body});
  let key = "", files = [], items = [], selected = [], history = [], jobs = [];
  let revision = "", receipt = "", timer, generation = 0, busy = false, working = false, uploading = false;
  let name = "", warning = "", scanPending = false, lastFilters = "", delay;
  const base = () => root + "/" + key;
  const node = (tag,value,cls) => {
    const element = document.createElement(tag);
    if (value != null) element.textContent = value;
    if (cls) element.className = cls;
    return element;
  };
  const button = (name, handler, label = name) => {
    const btn = node("button", name, "btn compact");
    btn.title = btn.ariaLabel = label;
    btn.onclick = handler;
    return btn;
  };
  function read() {
    return Object.fromEntries(fields.map(id => {
      const input = el(id);
      return [id, input.type === "checkbox" ? input.checked : id === "basic" ? input.value === "true"
        : id === "limit" ? Number(input.value) : input.value];
    }));
  }
  function write(controls) {
    for (const id of fields) {
      const input = el(id);
      if (input.type === "checkbox") input.checked = controls[id];
      else input.value = String(controls[id]);
    }
    if (controls.brief) el("direction").open = true;
    if (controls.quality !== "all" || controls.speech !== "any" || controls.no_people) el("more").open = true;
  }
  const defaults = read();
  const filterKey = () => JSON.stringify(filters.map(id => read()[id]));
  function notice(value) { el("notice").textContent = value; }
  function invalidate() {
    clearTimeout(delay);
    generation++;
    receipt = "";
    el("groups").textContent = "";
    el("total").textContent = "";
    el("produce").disabled = true;
  }
  function render() {
    scanStatus?.(uploading ? "importing" : working && scanPending ? "cat_scanning" : "");
    const blocked = busy || working;
    const dirty = revision && lastFilters !== filterKey();
    el("name").textContent = name ? name + " · " + text("cat_count",items.length || files.length) : tr("cat_add");
    el("blank").hidden = Boolean(files.length || key);
    el("arrange").hidden = !revision;
    el("scan").textContent = tr(key ? "cat_rescan" : "cat_start");
    el("scan").disabled = blocked || (!files.length && !key);
    el("pick").disabled = blocked || !revision;
    el("pick").classList.toggle("primary", Boolean(dirty));
    el("clear").disabled = blocked || !selected.length;
    el("send").textContent = tr("chat_send");
    el("input").disabled = busy;
    el("produce").disabled = Boolean(blocked || !receipt || !selected.length || dirty);
    el("send").disabled = blocked;
    el("stop").hidden = !working && !uploading;
    el("only").disabled = !revision;
    for (const id of [...fields,"saved","folder","choose","empty-choose","voice"]) el(id).disabled = blocked;
    for (const input of document.querySelectorAll("#cat-grid input,#cat-order button")) input.disabled = blocked;
    el("input").placeholder = el("input").ariaLabel = tr("cat_ai");
    el("brief").ariaLabel = tr("cat_brief");
    el("saved").ariaLabel = tr("cat_saved");
    el("basic").ariaLabel = tr("cat_start");
    el("voice").ariaLabel = tr("nav_voices");
  }
  async function run(fn) {
    if (busy) return;
    busy = true;
    render();
    try { await fn(); }
    catch (error) {
      if (files.length && key) await abandon().catch(()=>{});
      notice(error.message);
    }
    finally { busy = false; uploading = false; render(); }
  }
  async function libraries() {
    const {collections} = await api(root);
    el("saved").replaceChildren(new Option(tr("cat_saved"), ""));
    for (const item of collections) el("saved").add(new Option(item.name + " · " + item.id.slice(-5),item.id));
    el("saved").value = key;
  }
  function reset() {
    closePreview();
    clearTimeout(timer);
    key = name = revision = warning = lastFilters = "";
    files = []; items = []; selected = []; history = []; jobs = [];
    working = scanPending = false;
    invalidate();
    el("only").checked = false;
    el("input").value = "";
    el("voice").value = "";
    el("dialogue").replaceChildren();
    el("jobs").hidden = true;
    el("saved").value = "";
    write(defaults);
    notice("");
    draw();
  }
  function choose(list) {
    const valid = list.filter(file => file.size && file.size <= state.importOptions.max_bytes &&
      state.importOptions.extensions.some(ext => file.name.toLowerCase().endsWith(ext)) &&
      !(file.webkitRelativePath || file.name).split("/").some(part => part.startsWith(".")));
    if (busy || working) return;
    if (!valid.length) return notice(tr("cat_empty"));
    const draft = read();
    const keepChat = !key && !files.length;
    const previous = history;
    reset();
    if (keepChat) {
      write(draft);
      previous.forEach((value,i) => message(value, i % 2));
    }
    files = valid;
    name = valid[0].webkitRelativePath?.split("/")[0] || valid[0].name;
    notice(tr("cat_tip"));
    draw();
    render();
  }
  let previewId = null;
  function closePreview(restoreFocus = false) {
    if (previewId === null) return;
    const trigger = el("grid").querySelector('[aria-pressed="true"]');
    trigger?.setAttribute("aria-pressed", "false");
    previewId = null;
    el("player").hidden = true;
    const video = el("video");
    video.pause();
    video.onloadedmetadata = video.ontimeupdate = null;
    video.removeAttribute("src");
    video.load();
    if (restoreFocus) (trigger || el("only")).focus();
  }
  function player(item) {
    previewId = item.id;
    for (const button of el("grid").querySelectorAll("[data-preview]")) {
      button.setAttribute("aria-pressed", String(button.dataset.preview === String(item.id)));
    }
    el("current").textContent = (item.id + 1) + " · " + item.name;
    el("player").hidden = false;
    const video = el("video");
    video.src = authedUrl(base() + "/preview/" + revision + "/" + item.id + "/video");
    video.onloadedmetadata = () => { video.currentTime = item.start || 0; };
    video.ontimeupdate = () => { if (item.end && video.currentTime >= item.end) video.pause(); };
    el("player").scrollIntoView({block:"nearest"});
  }
  function draw() {
    const grid = el("grid");
    grid.replaceChildren();
    if (!revision) {
      for (const file of files) {
        const row = node("div",file.webkitRelativePath || file.name,"cat-card");
        row.append(node("small",(file.size/1048576).toFixed(1)+" MiB"));
        grid.append(row);
      }
    }
    for (const item of items) {
      if (el("only").checked && !selected.includes(item.id)) continue;
      const card = node("div",null,"cat-card");
      const preview = button(tr("cat_preview"), () => player(item), tr("cat_preview") + " · " + item.name);
      preview.dataset.preview = item.id;
      preview.setAttribute("aria-pressed", String(previewId === item.id));
      if (item.thumbnail) {
        const image = node("img");
        image.loading = "lazy";
        image.alt = item.name;
        image.src = authedUrl(base() + "/preview/" + item.thumbnail);
        preview.replaceChildren(image);
      }
      const label = node("label"), box = node("input");
      box.type = "checkbox";
      box.checked = selected.includes(item.id);
      box.onchange = () => {
        selected = box.checked ? [...selected,item.id] : selected.filter(id => id !== item.id);
        changed();
      };
      label.append(box,node("span",(item.id+1) + " · " + item.name));
      const info = [item.width + "×" + item.height, item.duration.toFixed(1)+"s"];
      if (item.start != null) info.push(item.start.toFixed(1)+"–"+item.end.toFixed(1)+"s");
      if (item.quality) info.push(tr("cat_"+item.quality));
      card.append(preview,label,node("small",info.join(" · ")));
      if (item.group) card.append(node("b",tr("cat_related")+" "+item.group.replace("grp_","")+" · #"+item.rank));
      if (item.flags.length) card.append(node("small",item.flags.map(f => tr("cat_flag_"+f)).join(" · ")));
      if (item.title !== item.name) card.append(node("span",item.title));
      if (item.tags.length) card.append(node("small",item.tags.join(" · ")));
      card.title = item.description;
      grid.append(card);
    }
    const order = el("order");
    order.replaceChildren();
    selected.forEach((id,i) => {
      const row = node("div"), move = delta => {
        selected.splice(i,1);
        selected.splice(i+delta,0,id);
        changed();
      };
      row.append(node("span",(id+1)+" · "+items[id].name));
      if (i) row.append(button("←",()=>move(-1),tr("cat_move_up")));
      if (i+1 < selected.length) row.append(button("→",()=>move(1),tr("cat_move_down")));
      row.append(button("×",()=>{selected.splice(i,1);changed();},tr("cat_remove")));
      order.append(row);
    });
  }
  function params() {
    return {controls:read(), revision:revision || null, voice_profile:el("voice").value || null};
  }
  async function plan(repick=false, include=false) {
    invalidate();
    const request = generation;
    el("total").textContent = tr("cat_sync");
    const body = {...params(),include_items:include};
    if (!repick) body.selection = [...selected];
    const result = await post(base()+"/plan",body);
    if (request !== generation) return;
    if (include) {
      items = result.items;
      warning = result.summary.failed ? "cat_failed"
        : read().basic ? "cat_basic_done" : items.some(item=>!item.quality) ? "cat_no_sem" : "";
    }
    if (repick) {
      lastFilters = filterKey();
      el("only").checked = false;
    }
    selected = result.selection;
    if (revision !== result.revision) closePreview();
    revision = result.revision;
    receipt = result.confirmation;
    const groups = result.groups;
    el("groups").textContent = groups.map((ids,i) => (i+1) + ". " +
      ids.map(id=>"#"+(id+1)).join(" → ")+" · "+ids.reduce((s,id)=>s+items[id].duration,0).toFixed(1)+"s"
    ).join("\n");
    el("total").textContent = selected.length ? text("cat_status",selected.length,groups.length) : tr("cat_none");
    const noJoins = body.controls.mode === "auto" && selected.length && groups.length === selected.length;
    notice([warning && tr(warning), noJoins ? tr("cat_automatic") : ""].filter(Boolean).join(" "));
    if (repick || include) draw();
    render();
  }
  function changed() {
    invalidate();
    draw();
    render();
    plan().catch(error => notice(error.message));
  }
  function showJobs() {
    el("jobs").hidden = !jobs.length;
    el("jobs").replaceChildren(node("strong",tr("cat_tasks")));
    jobs.forEach((job,i) => {
      const btn = button((i+1)+" · "+tr("cat_state_"+job.status)+(job.ready ? " ↗" : ""),async()=>{
        await refresh();
        close();
        await openProject(job.id);
      });
      btn.disabled = !job.ready;
      el("jobs").append(btn);
      if (!job.ready && !active(job.status) && job.selection && job.revision === revision) {
        el("jobs").append(button(tr("cat_retry_group"), () => {
          selected = [...job.selection];
          el("mode").value = selected.length > 1 ? "join" : "separate";
          lastFilters = filterKey();
          changed();
        }));
      }
    });
  }
  async function poll() {
    clearTimeout(timer);
    const path = base();
    try {
      const result = await api(path);
      if (path !== base()) return;
      jobs = result.jobs;
      showJobs();
      const scanning = active(result.scan.status);
      scanPending = scanning || scanPending;
      working = scanning || jobs.some(job => active(job.status));
      if (scanning) notice(tr("cat_scanning"));
      if (!scanning && result.indexed && !revision) {
        el("basic").value = String(result.basic);
        await plan(true,true);
      }
      if (!working) {
        if (scanPending) await libraries();
        scanPending = false;
        if (jobs.length) await refresh();
        if (revision && !receipt && selected.length) await plan();
        showJobs();
        if (result.scan.status !== "done" || jobs.some(job=>!["done","idle"].includes(job.status))) notice(tr("cat_retry"));
      }
    } catch (error) {
      notice(error.message);
    } finally {
      render();
      if (working && path === base()) timer = setTimeout(poll,1600);
    }
  }
  async function abandon() {
    const path = base();
    key = "";
    await post(path + "/cancel",{});
    notice(tr("cat_state_canceled"));
  }
  async function scan() {
    closePreview();
    if (files.length) {
      const folders = new Map();
      uploading = true;
      render();
      key = (await post(root,{name})).id;
      for (const [i,file] of files.entries()) {
        if (!uploading) return abandon();
        notice(tr("importing")+" "+(i+1)+" / "+files.length);
        const parent = (file.webkitRelativePath || "").split("/").slice(0,-1).join("/");
        if (!folders.has(parent)) folders.set(parent,folders.size);
        const path = base()+"/files?folder="+folders.get(parent)+"&filename="+encodeURIComponent(file.name);
        const response = await fetch(path,{method:"POST",headers:{"X-ReachReel-Token":state.token,
          "Content-Type":"application/octet-stream"},body:file});
        if (!response.ok) throw new Error((await response.json()).error.message);
      }
      if (!uploading) return abandon();
      files = [];
      uploading = false;
    }
    await post(base()+"/scan",{basic:read().basic});
    revision = "";
    items = []; selected = [];
    invalidate();
    draw();
    working = scanPending = true;
    await poll();
  }
  async function produce() {
    if (!receipt || !selected.length || filterKey() !== lastFilters) return;
    await post(base()+"/produce",{...params(),selection:selected,confirmation:receipt});
    invalidate();
    working = true;
    notice(tr("batch_wait"));
    await poll();
  }
  function message(value, ai) {
    history.push(value);
    el("dialogue").append(node("p",value,ai?"ai":""));
    el("dialogue").scrollTop = el("dialogue").scrollHeight;
  }
  async function chat() {
    const request = el("input").value.trim();
    if (!request) return;
    notice(tr("chat_thinking"));
    const result = await post(root+"/chat",{message:request,controls:read(),history:history.slice(-6),
      indexed:Boolean(revision),selected:selected.length,ui_language:state.lang});
    notice("");
    message(request,false);
    el("input").value = "";
    if (result.action === "ask") return message(result.reply,true);
    const needsScan = result.action === "scan" || !revision;
    if (!needsScan) result.controls.basic = read().basic;
    write(result.controls);
    const summary = [el("mode").selectedOptions[0].text];
    for (const id of ["orientation","preset","quality","speech"]) {
      if (!["any","all"].includes(el(id).value)) summary.push(el(id).selectedOptions[0].text);
    }
    if (result.controls.theme) summary.push(result.controls.theme);
    if (result.controls.limit) summary.push(text("cat_count",result.controls.limit));
    for (const id of ["dedup","no_people","review"]) {
      if (el(id).checked) summary.push(el(id).closest("label").textContent.trim());
    }
    // Describe the real draft. Model prose cannot report execution or override the selection.
    if (needsScan) {
      invalidate();
      const next = tr(key ? "cat_rescan" : files.length ? "cat_start" : "cat_intro");
      notice(next);
      message([el("basic").selectedOptions[0].text,summary.join(" · "),next].join("\n"),true);
    } else {
      await plan(result.action === "pick" || filterKey() !== lastFilters || !selected.length);
      message([el("total").textContent,summary.join(" · "),selected.length && tr("cat_no_dirty")]
        .filter(Boolean).join("\n"),true);
    }
  }
  function close() {
    closePreview();
    $("studio").dataset.catalog = "";
    $("catalog").hidden = true;
    $("catalog-open").setAttribute("aria-pressed","false");
    renderNavigation();
  }
  function open() {
    if (!state.importOptions) return;
    closeVoices();
    $("project-video").pause();
    $("video-player").pause();
    $("studio").dataset.catalog = "open";
    $("catalog").hidden = false;
    $("catalog-open").setAttribute("aria-pressed","true");
    renderNavigation();
    const value = el("voice").value;
    el("voice").replaceChildren(...Array.from($("voice-profile").options,opt => new Option(opt.text,opt.value)));
    el("voice").value = value;
    el("more").open = $("studio").dataset.mode === "pro";
    render();
    libraries().catch(error=>notice(error.message));
  }
  $("catalog-open").onclick = open;
  for (const id of ["new-btn","quick-batch","library-toggle","return-btn"]) {
    $(id).addEventListener("click",()=>{ if (!$("catalog").hidden) close(); },true);
  }
  el("folder").onclick = el("empty-choose").onclick = () => el("files").click();
  el("choose").onclick = () => el("many").click();
  for (const id of ["files","many"]) el(id).onchange = () => {
    if (el(id).files.length) choose(Array.from(el(id).files));
    el(id).value = "";
  };
  el("saved").onchange = () => run(async()=>{
    const option = el("saved").selectedOptions[0];
    reset();
    if (!option.value) return render();
    key = el("saved").value = option.value;
    name = option.text;
    await poll();
  });
  el("scan").onclick = ()=>run(scan);
  el("pick").onclick = ()=>run(()=>plan(true));
  el("produce").onclick = ()=>run(produce);
  el("stop").onclick = async()=>{
    if (uploading) { uploading = false; return; }
    try { await post(base()+"/cancel",{}); }
    catch(error) { notice(error.message); }
  };
  el("form").onsubmit = event => { event.preventDefault(); run(chat); };
  el("input").onkeydown = event => {
    if (!event.isComposing && event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      el("form").requestSubmit();
    }
  };
  el("example").onclick = ()=>{ el("input").value = tr("cat_example"); el("input").focus(); };
  el("clear").onclick = ()=>{ selected=[]; changed(); };
  el("only").onchange = draw;
  el("close").onclick = () => closePreview(true);
  for (const id of [...fields,"voice"]) el(id).oninput = () => {
    if (!revision) return;
    invalidate();
    if (filters.includes(id)) {
      notice(tr("cat_filter_hint"));
      render();
      return;
    }
    delay = setTimeout(()=>plan().catch(error=>notice(error.message)),id === "brief" ? 350 : 0);
  };
  return {localize() {
    if (el("saved").options.length) el("saved").options[0].text = tr("cat_saved");
    if (revision && !busy && !working && receipt && lastFilters === filterKey()) {
      plan().catch(error=>notice(error.message));
    } else if (files.length && !busy) notice(tr("cat_tip"));
    draw();
    showJobs();
    render();
  }};

};
