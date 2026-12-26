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
  const undo = [];
  let previewClip = null, cutting = false, dragging = false;
  const sourceRange = item => ({id:item.id, start:item.start || 0, end:item.end ?? item.duration});
  const frame = item => 1 / (item.fps || 30);
  const clipFor = id => selected.find(clip => clip.id === id);
  const clipIndex = () => selected.indexOf(previewClip);
  const timeLabel = value => value.toFixed(2) + " s";
  let reasons = new Map(), ranking = null, pickAfterScan = false, joinAfterScan = false;
  let pickedFilters = {};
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
      else input.value = id === "limit" && controls[id] === 0 ? "" : String(controls[id]);
    }
    if (controls.brief) el("direction").open = true;
    if (controls.limit || controls.quality !== "all" || controls.speech !== "any" || controls.no_people) el("more").open = true;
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
    const validLimit = el("limit").validity.valid;
    const hint = el("limit-help");
    hint.textContent = tr(validLimit ? "cat_limit_help" : "cat_limit_error");
    hint.classList.toggle("problem", !validLimit);
    el("limit").setAttribute("aria-invalid", String(!validLimit));
    const dirty = revision && lastFilters !== filterKey();
    el("filter-hint").hidden = !selected.length;
    el("name").textContent = name ? name + " · " + text("cat_count",items.length || files.length) : tr("cat_add");
    el("blank").hidden = Boolean(files.length || key);
    el("arrange").hidden = !revision;
    el("edit-row").hidden = el("mode").value !== "join";
    const editOnly = !el("edit-row").hidden && el("edit-only").checked;
    el("direction").hidden = el("review").parentElement.hidden = editOnly;
    el("produce").textContent = tr(editOnly ? "cat_edit_only" : "cat_confirm");
    for (const id of ["import","edit-only","in","out","reset-trim"]) el(id).disabled = blocked;
    el("undo").disabled = blocked || dragging || !undo.length;
    el("cut").disabled = blocked || !previewClip || previewClip.end - previewClip.start < 3 * frame(items[previewId]);
    el("cut").setAttribute("aria-pressed", String(cutting));
    for (const id of ["cut-hint","remove-range","cancel-cut"]) el(id).hidden = !cutting;
    el("reset-trim").hidden = cutting || selected.some(clip => clip.id === previewId && clip !== previewClip);
    el("trim").querySelector("button[type=submit]").hidden = cutting;
    el("in").parentElement.querySelector("span").textContent = tr(cutting ? "cat_cut_in" : "cat_in");
    el("out").parentElement.querySelector("span").textContent = tr(cutting ? "cat_cut_out" : "cat_out");
    for (const submit of el("trim").querySelectorAll("button[type=submit]")) submit.disabled = blocked;
    el("scan").textContent = tr(key ? "cat_rescan" : "cat_start");
    el("scan").disabled = blocked || !validLimit || (!files.length && !key);
    el("pick").disabled = blocked || !revision || !validLimit;
    el("select-clip").disabled = blocked;
    el("select-clip").textContent = tr(clipIndex() >= 0 ? "cat_remove_clip" : "cat_add_clip");
    el("select-clip").setAttribute("aria-pressed", String(clipIndex() >= 0));
    el("pick").textContent = tr(selected.length ? "cat_select" : "cat_pick_now");
    el("pick").classList.toggle("primary", Boolean(dirty));
    el("clear").disabled = blocked || !selected.length;
    el("send").textContent = tr("chat_send");
    el("input").disabled = busy;
    el("produce").disabled = Boolean(blocked || !validLimit || !receipt || dragging || !selected.length || dirty);
    el("send").disabled = blocked || !validLimit;
    el("stop").hidden = !working && !uploading;
    el("only").disabled = !revision || !selected.length;
    for (const id of [...fields,"saved","folder","choose","empty-choose","voice"]) el(id).disabled = blocked;
    for (const input of document.querySelectorAll("#cat-grid input,#cat-order button")) input.disabled = blocked;
    el("input").placeholder = el("input").ariaLabel = tr("cat_ai");
    el("brief").ariaLabel = tr("cat_brief");
    el("saved").ariaLabel = tr("cat_saved");
    el("basic").ariaLabel = tr("cat_start");
    el("voice").ariaLabel = tr("nav_voices");
  }
  async function run(fn) {
    if (busy || dragging) return;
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
    undo.length = 0;
    reasons.clear();
    pickedFilters = {};
    ranking = null;
    pickAfterScan = joinAfterScan = false;
    el("edit-only").checked = false;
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
    const requested = pickAfterScan;
    const editOnly = el("edit-only").checked;
    const quickJoin = el("choose").dataset.quickJoin === "true";
    delete el("choose").dataset.quickJoin;
    reset();
    if (quickJoin) {
      el("basic").value = "true";
      el("mode").value = "join";
      el("edit-only").checked = true;
      joinAfterScan = true;
      el("dedup").checked = false;
    } else if (keepChat) {
      pickAfterScan = requested;
      write(draft);
      el("edit-only").checked = editOnly;
      previous.forEach((value,i) => message(value, i % 2));
    }
    files = valid;
    name = valid[0].webkitRelativePath?.split("/")[0] || valid[0].name;
    notice(tr(quickJoin ? "setup_join_tip" : "cat_tip"));
    draw();
    render();
  }
  let previewId = null;
  function closePreview(restoreFocus = false) {
    if (previewId === null) return;
    const trigger = el("grid").querySelector('[aria-pressed="true"]');
    trigger?.setAttribute("aria-pressed", "false");
    previewId = previewClip = null;
    cutting = false;
    el("player").hidden = true;
    const video = el("video");
    video.pause();
    video.onloadedmetadata = video.ontimeupdate = null;
    delete video.dataset.source;
    video.removeAttribute("src");
    video.load();
    for (const row of el("order").children) row.classList.remove("current");
    if (restoreFocus) (trigger || el("only")).focus();
  }
  function setFields(clip) {
    el("in").value = clip.start;
    el("out").value = clip.end;
  }
  function player(item, clip = clipFor(item.id) || sourceRange(item)) {
    previewId = item.id;
    previewClip = clip;
    cutting = false;
    for (const button of el("grid").querySelectorAll("[data-preview]")) {
      button.setAttribute("aria-pressed", String(button.dataset.preview === String(item.id)));
    }
    for (const [i, row] of Array.from(el("order").children).entries()) {
      row.classList.toggle("current", selected[i] === clip);
    }
    el("current").textContent = (item.id + 1) + " · " + item.name;
    el("player").hidden = false;
    const video = el("video");
    const url = authedUrl(base() + "/preview/" + revision + "/" + item.id + "/video");
    const bounds = sourceRange(item);
    el("in").min = el("out").min = bounds.start;
    el("in").max = el("out").max = bounds.end;
    setFields(clip);
    video.pause();
    video.onloadedmetadata = () => { video.currentTime = previewClip.start; };
    if (video.dataset.source !== revision + "/" + item.id) {
      video.dataset.source = revision + "/" + item.id;
      video.src = url;
    }
    else if (video.readyState) video.currentTime = clip.start;
    video.ontimeupdate = () => {
      if (!dragging && !cutting && video.currentTime >= previewClip.end) video.pause();
    };
    render();
  }

  function remember(controls = read()) {
    undo.push({selected:[...selected], previewClip, reasons:new Map(reasons), ranking, pickedFilters,
      controls, editOnly:el("edit-only").checked, lastFilters});
    if (undo.length > 40) undo.shift();
  }
  function restore() {
    if (working || busy || dragging || !undo.length) return;
    const previous = undo.pop();
    selected = previous.selected;
    reasons = previous.reasons;
    ranking = previous.ranking;
    pickedFilters = previous.pickedFilters;
    write(previous.controls);
    el("edit-only").checked = previous.editOnly;
    lastFilters = previous.lastFilters;
    if (previous.previewClip) player(items[previous.previewClip.id], previous.previewClip);
    else closePreview();
    changed();
  }
  function removeClip(clip) {
    if (busy || working || dragging || !selected.includes(clip)) return;
    remember();
    selected = selected.filter(other => other !== clip);
    if (!clipFor(clip.id)) reasons.delete(clip.id);
    if (previewClip === clip) player(items[clip.id]);
    ranking = null;
    changed();
  }
  function changeClip(id, include, replace = null) {
    if (busy || working || dragging) return;
    if (include && !clipFor(id) && selected.length >= 500 && replace === null) {
      draw();
      notice(tr("cat_selection_full"));
      return;
    }
    remember();
    if (include) {
      const clip = sourceRange(items[id]);
      if (replace !== null) {
        const position = selected.findIndex(other => other.id === replace);
        selected = selected.filter(other => other.id !== replace);
        selected.splice(position, 0, clip);
        reasons.delete(replace);
        if (previewId === replace) closePreview();
      } else selected.push(clip);
      if (previewId === id) player(items[id], clip);
      reasons.set(id, ["manual"]);
    } else {
      selected = selected.filter(clip => clip.id !== id);
      reasons.delete(id);
      if (previewId === id) player(items[id]);
    }
    ranking = null;
    lastFilters = filterKey();
    changed();
  }

  function editRange(clip, start, end, remove = false) {
    const item = items[clip.id], bounds = sourceRange(item);
    const minimum = frame(item) - 0.000001;
    const others = selected.filter(other => other.id === clip.id && other !== clip);
    if (start < bounds.start || end > bounds.end || !(end - start >= minimum)
        || others.some(other => start < other.end && end > other.start)) {
      return notice(tr("cat_trim_invalid"));
    }
    if (remove && (start - clip.start < minimum || clip.end - end < minimum)) {
      return notice(tr("cat_cut_invalid"));
    }
    if (selected.length + Number(remove) + Number(!selected.includes(clip)) > 500) {
      return notice(tr("cat_selection_full"));
    }
    const position = selected.indexOf(clip);
    remember();
    const pieces = remove ? [{...clip, end:start}, {...clip, start:end}] : [{id:clip.id, start, end}];
    if (position < 0) {
      selected.push(...pieces);
      reasons.set(clip.id, ["manual"]);
    } else selected.splice(position, 1, ...pieces);
    const join = remove && el("mode").value !== "join";
    if (join) {
      el("mode").value = "join";
      el("edit-only").checked = false;
    }
    ranking = null;
    lastFilters = filterKey();
    player(item, pieces[0]);
    changed(join ? tr("cat_join_split") : "");
  }
  function moveClip(clip, target) {
    const index = selected.indexOf(clip);
    if (index < 0 || target === index || target < 0 || target >= selected.length) return;
    remember();
    selected.splice(index, 1);
    selected.splice(target, 0, clip);
    changed();
    el("order").children[target].querySelector(".cat-order-clip").focus({preventScroll:true});
  }

  function draw() {
    const grid = el("grid");
    if (!selected.length) el("only").checked = false;
    grid.replaceChildren();
    if (!revision) {
      for (const file of files) {
        const row = node("div",file.webkitRelativePath || file.name,"cat-card");
        row.append(node("small",(file.size/1048576).toFixed(1)+" MiB"));
        grid.append(row);
      }
    }
    const positions = new Map();
    selected.forEach((clip, i) => {
      if (!positions.has(clip.id)) positions.set(clip.id, []);
      positions.get(clip.id).push(i);
    });
    const groups = new Map();
    const groupNumbers = new Map();
    for (const {id} of selected) {
      const group = items[id]?.group;
      if (group && !groups.has(group)) groups.set(group, id);
    }
    for (const item of items) {
      if (item.group && !groupNumbers.has(item.group)) groupNumbers.set(item.group, groupNumbers.size + 1);
      if (el("only").checked && !positions.has(item.id)) continue;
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
      box.checked = positions.has(item.id);
      box.onchange = () => changeClip(item.id, box.checked);
      label.append(box,node("span",(item.id+1) + " · " + item.name));
      const info = [item.width + "×" + item.height, item.duration.toFixed(1)+"s"];
      const ranges = positions.get(item.id)?.map(i => selected[i]) || [sourceRange(item)];
      if (item.start != null || ranges.length > 1 || ranges[0].start !== 0 || ranges[0].end !== item.duration) {
        info.push(ranges.map(({start, end}) => start.toFixed(2) + "–" + end.toFixed(2) + "s").join(" · "));
      }
      if (item.quality) info.push(tr("cat_"+item.quality));
      card.append(preview,label,node("small",info.join(" · ")));
      if (box.checked) {
        const why = reasons.get(item.id) || ["manual"];
        const description = why.map(key => {
          if (Object.hasOwn(pickedFilters, key) && key !== "theme") return pickedFilters[key];
          if (key === "theme") return tr("cat_reason_theme") + " “" + pickedFilters.theme + "”";
          return tr("cat_reason_" + key);
        }).join(" · ");
        card.append(node("b", positions.get(item.id).map(i => text("cat_selected", i + 1)).join(" / ") + " · " + description));
      }
      if (item.group) {
        card.append(node("small",text("cat_related", groupNumbers.get(item.group), item.rank)));
        const other = groups.get(item.group);
        if (!box.checked && other != null) {
          card.append(button(tr("cat_replace") + " #" + (other + 1), () => changeClip(item.id, true, other)));
        }
      }
      if (item.flags.length) card.append(node("small",item.flags.map(f => tr("cat_flag_"+f)).join(" · ")));
      if (item.title !== item.name) card.append(node("span",item.title));
      if (item.tags.length) card.append(node("small",item.tags.join(" · ")));
      card.title = item.description;
      grid.append(card);
    }
    drawStrip();
  }

  function updateDuration(clip = null, draft = null) {
    const duration = selected.reduce((sum, current) => {
      const range = current === clip ? draft : current;
      return sum + range.end - range.start;
    }, 0);
    const count = new Set(selected.map(current => current.id)).size;
    const label = count === selected.length ? text("cat_order", count, items.length)
      : text("cat_split_order", selected.length, count);
    el("order-summary").textContent = label + " · " + timeLabel(duration);
  }
  function thumbnail(clip, index) {
    const item = items[clip.id];
    const row = node("div");
    row.classList.toggle("current", clip === previewClip);
    row.style.setProperty("--clip-width", (clip.end - clip.start) * 12 + "px");
    const label = text("cat_selected", index + 1) + " · " + item.name + " · " + timeLabel(clip.start) + " – " + timeLabel(clip.end);
    const open = button("", () => player(item, clip), label);
    open.classList.add("cat-order-clip");
    const frames = item.keyframes.filter(frame => frame.time >= clip.start && frame.time < clip.end);
    if (!frames.length && item.keyframes.length) {
      const center = (clip.start + clip.end) / 2;
      const distance = frame => Math.abs(center - frame.time);
      frames.push(item.keyframes.reduce((a, b) => distance(a) < distance(b) ? a : b));
    }
    const count = Math.min(frames.length, Math.max(1, Math.floor((clip.end - clip.start) * 12 / 105)));
    for (let i = 0; i < count; i++) {
      const frame = frames[Math.floor((i + 0.5) * frames.length / count)];
      const image = node("img");
      image.src = authedUrl(base() + "/preview/" + frame.path);
      image.alt = "";
      image.loading = "lazy";
      image.draggable = false;
      open.append(image);
    }
    if (!frames.length) open.append(node("small", item.name));
    const duration = node("span", timeLabel(clip.end - clip.start));
    open.append(node("b", String(index + 1)), duration);
    open.onkeydown = event => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      moveClip(clip, index + (event.key === "ArrowLeft" ? -1 : 1));
    };
    open.onpointerdown = event => reorder(event, clip, row);
    const remove = button("×", () => removeClip(clip), tr("cat_remove_clip") + " · " + label);
    remove.classList.add("cat-remove");
    row.append(open, remove);
    for (const edge of ["start","end"]) {
      const handle = button("⋮", () => player(item, clip), tr("cat_handle_" + edge) + " · " + label);
      handle.classList.add("cat-handle", edge);
      handle.onpointerdown = event => trimEdge(event, clip, edge, row, duration);
      handle.onkeydown = event => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        const delta = frame(item) * (event.key === "ArrowLeft" ? -1 : 1);
        const next = {...clip, [edge]:clip[edge] + delta};
        editRange(clip, next.start, next.end);
        el("order").children[index].querySelector("." + edge).focus({preventScroll:true});
      };
      row.append(handle);
    }
    return row;
  }
  function drawStrip() {
    const order = el("order");
    const offset = order.scrollLeft;
    updateDuration();
    el("explanation").textContent = ranking
      ? text("cat_explain", ranking.matches, selected.length)
      : tr(selected.length ? "cat_strip_hint" : "cat_manual_hint");
    order.replaceChildren(...selected.map(thumbnail));
    order.scrollLeft = offset;
    if (clipIndex() >= 0) order.children[clipIndex()].scrollIntoView({block:"nearest", inline:"nearest"});
  }

  function gesture(event, onMove, finish) {
    if (busy || working || dragging || event.button !== 0) return;
    const target = event.currentTarget;
    const origin = event.clientX;
    let moved = false;
    target.setPointerCapture(event.pointerId);
    target.onpointermove = next => {
      if (!moved && Math.abs(next.clientX - origin) < 4) return;
      if (!moved) {
        moved = dragging = true;
        el("produce").disabled = el("undo").disabled = true;
      }
      onMove(next.clientX, next.clientX - origin);
    };
    target.onlostpointercapture = () => {
      target.onpointerup = target.onpointermove = target.onlostpointercapture = null;
      if (!moved) return;
      dragging = false;
      finish(false);
      render();
    };
    target.onpointerup = () => {
      target.onpointerup = null;
      if (!moved) return;
      target.onlostpointercapture = target.onpointermove = null;
      dragging = false;
      // Suppress only the synthetic click generated by this pointer release.
      const suppress = e => e.stopImmediatePropagation();
      target.addEventListener("click", suppress, {capture:true, once:true});
      setTimeout(() => target.removeEventListener("click", suppress, true), 0);
      finish(true);
      render();
    };
  }
  function reorder(event, clip, row) {
    const order = el("order"), index = selected.indexOf(clip);
    let target = index, marker;
    gesture(event, x => {
      const bounds = order.getBoundingClientRect();
      if (x < bounds.left + 30) order.scrollLeft -= 18;
      if (x > bounds.right - 30) order.scrollLeft += 18;
      row.classList.add("moving");
      marker?.classList.remove("insert-before", "insert-after");
      const elements = Array.from(order.children);
      const insertion = elements.findIndex(element => {
        const box = element.getBoundingClientRect();
        return x < box.left + box.width / 2;
      });
      const slot = insertion < 0 ? elements.length : insertion;
      marker = elements[slot] || elements.at(-1);
      marker.classList.add(insertion < 0 ? "insert-after" : "insert-before");
      target = slot > index ? slot - 1 : slot;
    }, commit => {
      marker?.classList.remove("insert-before", "insert-after");
      row.classList.remove("moving");
      if (commit) moveClip(clip, target);
    });
  }
  function trimEdge(event, clip, edge, row, duration) {
    const item = items[clip.id], bounds = sourceRange(item);
    const width = row.getBoundingClientRect().width;
    const span = clip.end - clip.start;
    const draft = {...clip};
    const step = frame(item);
    const siblings = selected.filter(other => other !== clip && other.id === clip.id);
    const lower = edge === "start" ? Math.max(bounds.start, ...siblings.filter(c => c.end <= clip.start).map(c => c.end))
      : clip.start + step;
    const upper = edge === "end" ? Math.min(bounds.end, ...siblings.filter(c => c.start >= clip.end).map(c => c.start))
      : clip.end - step;
    gesture(event, (x, delta) => {
      if (previewClip !== clip || cutting) player(item, clip);
      const value = Math.round((clip[edge] + delta * span / width) / step) * step;
      draft[edge] = Math.max(lower, Math.min(upper, value));
      setFields(draft);
      el("video").currentTime = draft[edge];
      duration.textContent = timeLabel(draft.end - draft.start);
      updateDuration(clip, draft);
      row.style.setProperty("--trim", Math.max(0, (draft[edge] - clip[edge]) * (edge === "start" ? 1 : -1) / span * 100) + "%");
      row.dataset.edge = edge;
    }, commit => {
      delete row.dataset.edge;
      if (commit && draft[edge] !== clip[edge]) {
        editRange(clip, draft.start, draft.end);
        if (edge === "end" && el("video").readyState) el("video").currentTime = Math.max(draft.start, draft.end - step);
      }
      else {
        setFields(clip);
        duration.textContent = timeLabel(span);
        updateDuration();
      }
    });
  }

  function params() {
    const edit_only = el("mode").value === "join" && el("edit-only").checked;
    const trims = [];
    selected.forEach((clip, position) => {
      const bounds = sourceRange(items[clip.id]);
      if (clip.start !== bounds.start || clip.end !== bounds.end) {
        trims.push({index:clip.id, position, start:clip.start, end:clip.end});
      }
    });
    return {controls:read(), revision:revision || null, edit_only, trims,
      voice_profile:edit_only ? null : el("voice").value || null};
  }
  async function plan(repick=false, include=false, message="") {
    if (!el("limit").validity.valid) {
      invalidate();
      render();
      return;
    }
    invalidate();
    const request = generation;
    el("total").textContent = tr("cat_sync");
    const body = {...params(),include_items:include};
    if (!repick) body.selection = include ? [] : selected.map(clip => clip.id);
    if (repick || include) body.trims = [];
    const result = await post(base()+"/plan",body);
    if (request !== generation) return;
    if (include) {
      items = result.items;
      pickAfterScan = false;
      warning = result.summary.failed ? "cat_failed"
        : read().basic ? "cat_basic_done" : items.some(item=>!item.quality) ? "cat_no_sem" : "";
    }
    if (repick && !include) remember();
    if (include || repick) {
      lastFilters = filterKey();
      el("only").checked = false;
      ranking = result.ranking ?? null;
      reasons.clear();
    }
    if (repick) {
      pickedFilters = {theme: body.controls.theme};
      for (const key of ["orientation", "speech", "quality", "preset"]) {
        pickedFilters[key] = el(key).selectedOptions[0].text;
      }
      reasons = new Map(Object.entries(ranking.reasons).map(([id, keys]) => [Number(id), keys]));
    }
    if (include || repick) selected = result.selection.map(id => sourceRange(items[id]));
    if (revision !== result.revision || repick) closePreview();
    revision = result.revision;
    receipt = result.confirmation;
    const groups = result.groups;
    el("groups").textContent = result.group_positions.map((slots,i) => (i+1) + ". " +
      slots.map(slot=>"#"+(slot+1)).join(" → ")+" · "+timeLabel(slots.reduce((s,slot)=>s+result.clip_durations[slot],0))
    ).join("\n");
    el("total").textContent = selected.length ? text("cat_status",selected.length,groups.length) : tr("cat_none");
    const noJoins = body.controls.mode === "auto" && selected.length && groups.length === selected.length;
    notice([message, warning && tr(warning), noJoins ? tr("cat_automatic") : ""].filter(Boolean).join(" "));
    if (repick || include) draw();
    render();
  }
  function changed(message="") {
    draw();
    render();
    plan(false, false, message).catch(error => notice(error.message));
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
      if (job.edit_only) {
        const link = node("a", tr("cat_download_edit"), "btn compact");
        link.href = authedUrl("/api/jobs/" + encodeURIComponent(job.id) + "/source-video");
        link.download = "compilation.mp4";
        el("jobs").append(link);
      }
      if (!job.ready && !active(job.status) && job.selection && job.revision === revision) {
        el("jobs").append(button(tr("cat_retry_group"), () => {
          remember();
          closePreview();
          selected = job.selection.map((id, position) => {
            const range = job.trims?.find(trim => trim.position == null ? trim.index === id : trim.position === position);
            return range ? {id, start:range.start, end:range.end} : sourceRange(items[id]);
          });
          ranking = null;
          reasons.clear();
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
        await plan(pickAfterScan, true);
        if (joinAfterScan && revision) {
          joinAfterScan = false;
          if (items.length > 500) return notice(tr("cat_selection_full"));
          selected = items.map(sourceRange);
          reasons = new Map(items.map(item => [item.id, ["manual"]]));
          draw();
          await plan();
        }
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
    undo.length = 0;
    items = []; selected = [];
    invalidate();
    draw();
    working = scanPending = true;
    await poll();
  }
  async function produce() {
    if (dragging || !receipt || !selected.length || filterKey() !== lastFilters) return;
    await post(base()+"/produce",{...params(),selection:selected.map(clip => clip.id),confirmation:receipt});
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
    const before = read();
    const editOnly = el("edit-only").checked;
    el("edit-only").checked = result.action === "edit_only";
    write(result.controls);
    const summary = [el("edit-only").checked ? tr("cat_edit_only") : el("mode").selectedOptions[0].text];
    for (const id of ["orientation","preset","quality","speech"]) {
      if (!["any","all"].includes(el(id).value)) summary.push(el(id).selectedOptions[0].text);
    }
    if (result.controls.theme) summary.push(result.controls.theme);
    if (result.controls.limit) summary.push(text("cat_max_clips",result.controls.limit));
    for (const id of ["dedup","no_people","review"]) {
      if (el(id).checked) summary.push(el(id).closest("label").textContent.trim());
    }
    // Describe the real draft. Model prose cannot report execution or override the selection.
    if (needsScan) {
      pickAfterScan = result.action === "pick";
      render();
      invalidate();
      const next = tr(key ? "cat_rescan" : files.length ? "cat_start" : "cat_intro");
      notice(next);
      message([el("basic").selectedOptions[0].text,summary.join(" · "),next].join("\n"),true);
    } else {
      await plan(result.action === "pick");
      if (result.action === "pick" && undo.length) {
        undo.at(-1).controls = before;
        undo.at(-1).editOnly = editOnly;
      }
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
  el("many").addEventListener("cancel", () => { delete el("choose").dataset.quickJoin; });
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
  el("undo").onclick = restore;
  el("clear").onclick = () => {
    remember();
    selected = [];
    ranking = null;
    reasons.clear();
    lastFilters = filterKey();
    closePreview();
    changed();
  };
  el("select-clip").onclick = () => {
    if (clipIndex() >= 0) removeClip(previewClip);
    else if (previewId !== null) changeClip(previewId, true);
  };
  function setCutMode(enabled) {
    if (!previewClip) return;
    cutting = enabled;
    if (enabled) {
      el("in").value = el("out").value = "";
      el("in").focus();
    } else setFields(previewClip);
    render();
  }
  el("cut").onclick = () => setCutMode(!cutting);
  el("cancel-cut").onclick = () => setCutMode(false);
  for (const [id, field] of [["set-start", "in"], ["set-end", "out"]]) {
    el(id).onclick = () => {
      const time = Math.round(el("video").currentTime * 1000) / 1000;
      const control = el(field);
      control.value = Math.min(Number(control.max), Math.max(Number(control.min), time));
    };
  }
  el("only").onchange = draw;
  el("close").onclick = () => closePreview(true);
  el("trim").onsubmit = event => {
    event.preventDefault();
    if (!previewClip || busy || working || dragging) return;
    editRange(previewClip, el("in").valueAsNumber, el("out").valueAsNumber, cutting);
  };
  el("reset-trim").onclick = () => {
    if (!previewClip || busy || working || dragging) return;
    const bounds = sourceRange(items[previewId]);
    editRange(previewClip, bounds.start, bounds.end);
  };
  el("edit-only").onchange = () => { if (revision) changed(); else render(); };
  el("import").onclick = () => el("selection").click();
  el("selection").onchange = () => {
    const file = el("selection").files[0];
    el("selection").value = "";
    if (file && revision) run(() => importSelection(file));
  };
  async function importSelection(file) {
    const invalid = () => new Error(tr("cat_import_invalid"));
    if (file.size > 2 * 1024 * 1024) throw invalid();
    let data;
    try { data = JSON.parse(await file.text()); } catch { throw invalid(); }
    if (data?.schema_version !== 1 || !Array.isArray(data.items) || !data.items.length || data.items.length > 500) {
      throw invalid();
    }
    const picks = [], ranges = new Map();
    for (const entry of data.items) {
      if (typeof entry?.video_key !== "string" || !entry.video_key) throw invalid();
      const start = entry.start_sec, end = entry.end_sec;
      const whole = start == null && end == null;
      if (!whole && !(Number.isFinite(start) && Number.isFinite(end) && start < end)) throw invalid();
      const matches = items.filter(item => item.video_key === entry.video_key && (whole
        ? item.start == null && item.end == null
        : start >= (item.start || 0) && end <= (item.end ?? item.duration)));
      if (matches.length !== 1 || picks.includes(matches[0].id)) throw invalid();
      const id = matches[0].id;
      picks.push(id);
      if (!whole) ranges.set(id, {start, end});
    }
    remember();
    closePreview();
    selected = picks.map(id => ({...sourceRange(items[id]), ...ranges.get(id)}));
    ranking = null;
    reasons = new Map(picks.map(id => [id, ["import"]]));
    lastFilters = filterKey();
    el("only").checked = false;
    draw();
    await plan();
  }
  for (const id of [...fields,"voice"]) el(id).oninput = () => {
    if (id === "mode") {
      el("edit-only").checked = false;
      render();
    }
    if (!revision) { render(); return; }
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
