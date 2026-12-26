"""SSE replay contracts and live Studio counter behavior."""
from __future__ import annotations

import fcntl
import json
import shutil
import threading
import unittest
from unittest.mock import patch

from reachreel.core.util import run
from reachreel.domain.models import VideoInfo
from reachreel.server.app import STATIC_DIR

from . import test_studio_server as studio

# Boot the shipped client with only DOM, HTTP and EventSource replaced.
_CLIENT = r"""
const assert = require("node:assert/strict");
const nodes = new Map();
const node = () => ({
  get valueAsNumber(){ return this.value === "" ? NaN : Number(this.value); },
  set valueAsNumber(n){ this.value = Number.isFinite(n) ? String(n) : ""; },
  style: {}, dataset: {}, classList: { toggle(){}, add(){}, remove(){} },
  querySelector(id){ return get(id); }, appendChild(){}, removeAttribute(){}, load(){}, addEventListener(name, f){ this[name] = f; },
});
const get = id => {
  if (!nodes.has(id)) nodes.set(id, node());
  return nodes.get(id);
};
global.document = { ...node(), documentElement:{}, createElement: node, getElementById: get, querySelectorAll: () => [] };
global.window = { ...node(), location: {} };
global.sessionStorage = { getItem: () => "token" };
global.setTimeout = () => 0;
let source;
global.EventSource = class {
  constructor(url) { source = this; this.url = url; }
  close() { this.closed = true; }
  addEventListener(name, f) { this[name] = f; }
  send(type, seq, extra={}) {
    this[type]({data: JSON.stringify({type, seq, job:"job", run_id:"active", stage:"tts", ...extra})});
  }
};
const snapshot = {id:"job", segments:[{id:1,text:"original",start:0,end:1}], runtime_state:"running", events:[
  {type:"job_start", seq:8, run_id:"active"},
  {type:"stage_start", seq:9, run_id:"active", stage:"tts"},
  {type:"progress", seq:10, run_id:"active", stage:"tts", done:5, total:21}
]};
global.fetch = async url => ({ok:true, json:async () => ({
  "/api/health": {default_lang:"en"}, "/api/jobs": {jobs:[{id:"job"}]},
  "/api/jobs/job": JSON.parse(JSON.stringify(snapshot)),
})[url] || {}});
require(process.argv[1]);
(async () => {
  await document.DOMContentLoaded();
"""


class StudioEventStreamTest(unittest.TestCase):
    setUp = studio.StudioServerTest.setUp
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req

    @unittest.skipUnless(shutil.which("node"), "requires Node for the Studio form handlers")
    def test_actual_form_payload_round_trips_to_mix(self) -> None:
        script = _CLIENT + r"""
  const bodies = [];
  global.fetch = async (url, opts) => {
    assert.equal(opts.method, "PUT");
    assert.match(url, /settings$/);
    bodies.push(JSON.parse(opts.body));
    return {ok:true, json:async () => ({job:snapshot})};
  };
  get("set-sub-size").valueAsNumber = 48;
  get("set-sub-margin-v").valueAsNumber = 0;
  get("set-burn-sub").checked = false;
  await get("save-sub-style-btn").click();
  for (const id of ["set-bgm-vol","set-bgm-duck","set-amb-vol"]) get(id).valueAsNumber = 0;
  get("set-lufs").valueAsNumber = -18;
  await get("save-mix-btn").click();
  get("set-lufs").valueAsNumber = NaN;
  get("set-lufs").focus = () => {};
  await get("save-mix-btn").click();
  assert.equal(bodies.length, 2);
  console.log(JSON.stringify(bodies));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = run(["node", "-e", script, STATIC_DIR / "app.js"], check=False, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        path = "/api/jobs/demo_job"
        style, mix = json.loads(completed.stdout)
        for body in (style, mix):
            self.assertEqual(set(body.pop("_expected")), set(body))
        self.assertEqual(style["subtitle_margin_v"], 0)
        self.assertIs(style["burn_subtitles"], False)
        self.assertEqual(mix, {"bgm_volume": 0, "bgm_duck_db": 0, "ambient_volume": 0, "loudness": -18})
        for patch_data in (style, mix):
            code, _, raw = self._req("PUT", path + "/settings", body=patch_data, token=self.token)
            self.assertEqual(code, 200, raw)
            self.assertEqual(json.loads(raw)["updated"], patch_data)
        code, _, raw = self._req("GET", path, token=self.token)
        self.assertEqual(code, 200)
        saved = json.loads((self.workdir / "manifest.json").read_bytes())
        for key, value in {**style, **mix}.items():
            self.assertEqual(json.loads(raw)["settings"][key], value)
            self.assertEqual(saved["settings_snapshot"][key], value)
        with (
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=VideoInfo(**saved["video"])),
            patch("reachreel.pipeline.orchestrator.mix_audio") as mixer,
        ):
            self.state.call_capability("reel.stage.mix", {"workdir": str(self.workdir), "bgm": False})
            self.assertEqual(mixer.call_args.kwargs["settings"].loudness, -18)

    def test_stage_snapshot_survives_a_busy_journal_until_first_progress(self) -> None:
        runner = self.state.runner
        started, resume, written, finish = (threading.Event() for _ in range(4))

        def worker(item, stage):
            started.set()
            resume.wait(5)
            with runner._lock:
                runner._emit_locked(item, "progress", stage=stage, done=7, total=10)
            written.set()
            finish.wait(5)
            return 0, [], {}

        with patch.object(runner, "_run_stage", side_effect=worker):
            try:
                with (self.workdir / "events.jsonl").open("ab") as held:
                    fcntl.flock(held, fcntl.LOCK_EX)
                    runner.enqueue("demo_job", self.workdir, ["mix"])
                    self.assertTrue(started.wait(3))
                    first = self.state.job_detail("demo_job", self.workdir)
                    self.assertEqual(first.get("active_stage"), "mix")
                    self.assertFalse(first["events"])
                resume.set()
                self.assertTrue(written.wait(3))
                after = self.state.job_detail("demo_job", self.workdir)
                self.assertEqual(after["events"][-1]["done"], 7)
                self.assertEqual(after["active_stage"], "mix")
            finally:
                resume.set()
                finish.set()

    def test_reconnect_cursor_and_stream_framing(self) -> None:
        progress = {"seq": 24, "type": "progress", "run_id": "demo", "stage": "tts", "done": 3}
        cases = [
            ("8", "21", 21), ("21", "8", 21), ("-1", "invalid", 0),
            ("0", "9007199254740992", 0), ("1_2", "7", 7), ("8", "3" * 5000, 8),
        ]
        for query, header, cursor in cases:
            with self.subTest(query=query, header=header[:16]), patch.object(
                self.state.runner, "subscribe", return_value=iter((progress, {"type": "heartbeat"})),
            ) as subscribe:
                code, headers, raw = self._req(
                    "GET", f"/api/jobs/demo_job/events?since={query}", token=self.token,
                    headers={"Last-Event-ID": header},
                )
                subscribe.assert_called_once_with("demo_job", self.workdir, since=cursor)
                self.assertEqual(code, 200)
                self.assertEqual(headers["Connection"], "close")
                event, heartbeat, end = raw.decode("utf-8").split("\n\n")
                self.assertEqual(end, "")
                self.assertIn("id: 24", event.splitlines())
                self.assertIn("event: progress", event.splitlines())
                self.assertEqual(json.loads(event.split("data: ")[1]), progress)
                self.assertIn("event: heartbeat", heartbeat.splitlines())
                self.assertNotIn("id:", heartbeat)

    def test_replay_ends_when_subscriber_is_closed(self) -> None:
        records = [
            {"seq": 1, "type": "job_start", "run_id": "old"},
            {"seq": 2, "type": "job_end", "run_id": "old"},
            {"seq": 3, "type": "job_start", "run_id": "current"},
            {"seq": 4, "type": "progress", "run_id": "current", "done": 4, "total": 6},
        ]
        (self.workdir / "events.jsonl").write_text("".join(json.dumps(x) + "\n" for x in records), encoding="utf-8")
        self.state.runner.stop()
        code, _, raw = self._req("GET", "/api/jobs/demo_job/events?since=1", token=self.token,
                                 headers={"Last-Event-ID": "2"})
        self.assertEqual(code, 200)
        data = [json.loads(line[6:]) for line in raw.decode().splitlines() if line.startswith("data: ")]
        self.assertEqual(data, [{**records[2], "active_run_id": None}, records[3]])
        self.assertEqual(self.state.runner.read_events(self.workdir), records)

    def test_replaced_journal_requests_fresh_detail_even_if_cursor_caught_up(self) -> None:
        log = self.workdir / "events.jsonl"
        log.write_bytes(b'{"seq":1,"type":"job_start","run_id":"old"}\n')
        generation = self.state.job_detail("demo_job", self.workdir)["event_stream_id"]
        log.write_bytes(b'{"seq":1,"type":"job_start","run_id":"new"}\n{"seq":2,"type":"stage_start"}\n')
        code, _, raw = self._req(
            "GET", f"/api/jobs/demo_job/events?since=1&generation={generation}", token=self.token,
        )
        self.assertEqual(code, 200)
        self.assertIn(b"event: resync", raw)
        self.assertNotIn(b"id:", raw)

    def test_job_detail_preserves_current_progress_after_a_long_log_tail(self) -> None:
        fields = {"job": "demo_job", "run_id": "active", "stage": "tts"}
        records = [{**fields, "seq": 1, "type": "progress", "done": 3}]
        records.extend({**fields, "seq": i, "type": "log", "msg": "line"} for i in range(2, 102))
        (self.workdir / "events.jsonl").write_text("".join(json.dumps(x) + "\n" for x in records), encoding="utf-8")
        code, _, raw = self._req("GET", "/api/jobs/demo_job", token=self.token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["events"], [records[0], *records[-79:]])


class StudioClientProgressTest(unittest.TestCase):
    def client(self, setup, actions):
        if not shutil.which("node"):
            self.skipTest("requires Node for the Studio client")
        boot = "require(process.argv[1]);"
        script = _CLIENT.replace(boot, setup + "\n" + boot) + actions + """
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = run(["node", "-e", script, STATIC_DIR / "app.js"], check=False, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_task_rail_resizes_restores_and_refreshes_while_collapsed(self) -> None:
        self.client(r"""
const path = require("node:path");
window.innerWidth = 1280;
const prefs = new Map();
global.localStorage = {getItem:key=>prefs.get(key) ?? null, setItem:(key,value)=>prefs.set(key,value)};
const setup = el => Object.assign(el, {
  setAttribute(k,v){this[k]=v;}, getAttribute(k){return this[k];}, contains(){return false;},
  append(){}, replaceChildren(){}, value:"", hidden:false,
});
document.createElement=()=>setup(node());
for (const id of ["rail-grip","rail-split","assistant-heading","tasks-open","task-panel","task-search",
                  "task-filter","task-rows","batch-search"]) setup(get(id));
for (const id of ["guided","right-rail"]) get(id).style.setProperty=()=>{};
get("task-panel").hidden=true;
const dir=path.dirname(process.argv[1]);
require(path.join(dir,"rail.js"));
require(path.join(dir,"tasks.js"));
let poll;
global.setTimeout=(f,ms)=>{if ([4000,20000].includes(ms)) poll=f; return 1;};
const original=global.fetch;
let failed=false;
global.fetch=async(url,options)=>{
  if(url!=="/api/jobs")return original(url,options);
  if(failed)throw Error("offline");
  return {ok:true,json:async()=>({jobs:[{id:"queued",runtime_state:"queued"}]})};
};
""", r"""
  const rail=get("right-rail"), split=get("rail-split"), grip=get("rail-grip");
  get("advanced-btn").click();
  const press=(target,key)=>target.onkeydown({key,preventDefault(){}});
  get("chat-input").value="draft";
  assert.equal(rail.dataset.mode,"ai");
  get("tasks-open").onclick();
  assert.equal(rail.dataset.mode,"split");
  press(split,"ArrowUp");
  assert.equal(split["aria-valuenow"],"44");
  get("task-size").onclick();
  assert.equal(rail.dataset.mode,"tasks");
  assert.equal(get("assistant-heading")["aria-expanded"],"false");
  get("overview-btn").click();
  assert.equal(rail.dataset.mode,"ai");
  assert.equal(get("task-panel").hidden,true);
  get("focus-tasks").onclick();
  assert.equal(rail.dataset.mode,"split");
  assert.equal(JSON.parse(prefs.get("reachreel.rail.split")).mode,"tasks");
  get("advanced-btn").click();
  assert.equal(rail.dataset.mode,"tasks");
  get("task-size").onclick();
  assert.equal(split["aria-valuenow"],"44");
  press(grip,"ArrowLeft");
  assert.equal(prefs.get("reachreel.rail.width"),"400");
  press(split,"End");
  assert.equal(get("task-panel").hidden,true);
  assert.equal(get("chat-input").value,"draft");
  await new Promise(setImmediate);
  failed=true;
  await poll();
  assert.match(get("task-summary").textContent,/rail_offline/);
  failed=false;
  await poll();
  assert.doesNotMatch(get("task-summary").textContent,/rail_offline/);
  assert.match(get("task-summary").textContent,/1/);
  assert.equal(get("task-panel").hidden,true);
  assert.equal(JSON.parse(prefs.get("reachreel.rail.split")).ratio,44);
""")

    def test_live_scene_preview_and_silent_stream_resync_preserve_manual_choice(self) -> None:
        self.client(r'''
let now = 100000;
Date.now = () => now;
const ticks = [];
global.setTimeout = (handler, delay) => { if (delay === 5000) ticks.push(handler); };
Object.assign(snapshot, {
  active_run_id:"active", active_stage:"vlm", has_source:true,
  analysis_frames:[{id:1,start:0,url:"/one.jpg"},{id:2,start:5,url:"/two.jpg"}],
  events:[{type:"stage_start",seq:7,run_id:"active",stage:"vlm"},
          {type:"scene_focus",seq:8,run_id:"active",stage:"vlm",scene_id:1}]
});
''', r'''
  assert.match(get("analysis-frame").src, /^\/one\.jpg/);
  get("analysis-scene").change({target:{value:"2"}});
  assert.match(get("analysis-label").textContent,/analysis_paused/);
  const stalled = source;
  snapshot.events.push({type:"scene_focus",seq:9,run_id:"active",stage:"vlm",scene_id:1},
    {type:"progress",seq:10,run_id:"active",stage:"vlm",done:1,total:2});
  now += 16000;
  ticks.shift()();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(stalled.closed, true);
  assert.notEqual(source, stalled);
  assert.match(get("project-step").textContent,/1 \/ 2/);
  assert.match(get("analysis-frame").src, /^\/two\.jpg/);
  get("analysis-live").click();
  assert.match(get("analysis-frame").src, /^\/one\.jpg/);
  assert.equal(get("analysis-live").hidden,true);
  source.send("scene_focus",11,{stage:"vlm",scene_id:2});
  assert.match(get("analysis-frame").src, /^\/two\.jpg/);
''')

    def test_empty_review_offers_rewrite_without_starting_production(self) -> None:
        self.client(r"""
require(require("node:path").join(require("node:path").dirname(process.argv[1]), "tools.js"));
global.Option = class { constructor(label, value) { this.textContent = label; this.value = value; } };
for (const id of ["tool-nav", "tool-profile", "tool-result"]) {
  Object.assign(get(id), {options:[], add(option){this.options.push(option);},
    replaceChildren(){this.options=[];}, querySelectorAll(){return [];}});
}
get("voice-profile").options = [];
Object.assign(snapshot, {runtime_state:"idle", tools:{}, events:[], segments:[],
  status:{pending_stages:["tts","subtitles","mix","render","qa"], narration_status:"no_grounded_narration"}});
""", r"""
  assert.equal(get("project-title").textContent, "task_silent");
  assert.equal(get("continue-btn").textContent, "task_original");
  assert.equal(get("rewrite-empty").hidden, false);
  get("rewrite-empty").click();
  assert.equal(get("desk").dataset.panel, "production");
  assert.equal(get("tool-nav").value, "script");
  assert.equal(get("tool-nav").options.length, 13);
  assert.equal(get("tool-brief-row").hidden, false);
  get("tool-brief").value = "Keep the opening short";
  get("show-library").click();
  get("show-production").onclick();
  assert.equal(get("tool-brief").value, "Keep the opening short");
  assert.equal(get("project-title").textContent, "task_silent");
""")

    def test_empty_narration_can_be_written_without_importing_a_file(self) -> None:
        self.client("""
Object.assign(snapshot, {runtime_state:"idle", events:[], segments:[], scenes:[{id:1,start:0,end:5}],
  status:{pending_stages:[], narration_status:"no_grounded_narration"}});
get("manual-line").focus = get("continue-btn").focus = () => {};
global.FileReader = class {
  async readAsDataURL(blob) {
    this.result = "data:application/json;base64," + Buffer.from(await blob.text()).toString("base64");
    this.onload();
  }
};
""", """
  assert.equal(get("manual-open").hidden, false);
  get("manual-open").click();
  get("manual-line").value = "Waterfall";
  global.fetch = async (url, opts) => {
    assert.equal(url, "/api/jobs/job/import");
    const data = JSON.parse(opts.body);
    assert.equal(data.kind, "script");
    const content = JSON.parse(Buffer.from(data.content_base64, "base64").toString());
    assert.deepEqual(content.segments, [{id:1,scene_ids:[1],text:"Waterfall"}]);
    return {ok:true,json:async()=>({job:{...snapshot,segments:content.segments,status:{pending_stages:["tts"]}}})};
  };
  await get("manual-narration").submit({preventDefault(){}});
  assert.equal(get("manual-narration").hidden, true);
  assert.equal(get("continue-btn").hidden, false);
  assert.equal(get("manual-line").value, "");
""")

    def test_queued_chat_requires_same_successful_run_and_explicit_submission(self) -> None:
        for outcome, run_id, expected in [("done", "active", 1), ("failed", "active", 0), ("done", "other", 0)]:
            self.client(r"""
snapshot.active_run_id = "active";
""", r"""
  const field = get("chat-input"), form = get("chat-form");
  let sends = 0;
  form.requestSubmit = () => sends++;
  field.value = "Try a shorter line";
  field.input();
  assert.equal(field.readOnly, false);
  await form.submit({preventDefault(){}});
  assert.equal(field.readOnly, true);
  await form.submit({preventDefault(){}});
  assert.equal(field.readOnly, false);
  await form.submit({preventDefault(){}});
  Object.assign(snapshot,{runtime_state:"idle", tools:{}, active_run_id:null,
    task:{run_id:"RUN",outcome:"OUTCOME"}});
  snapshot.events.push({seq:11,type:"job_end",run_id:"active",status:"OUTCOME"});
  source.send("job_end",11,{status:"OUTCOME"});
  await new Promise(setImmediate);
  assert.equal(field.readOnly, false);
  assert.equal(sends, COUNT);
""".replace("OUTCOME", outcome).replace("RUN", run_id).replace("COUNT", str(expected)))

    def test_auto_edit_retries_only_reads_and_protects_manual_work(self) -> None:
        self.client(r"""
Object.assign(snapshot, {runtime_state:"idle", tools:{revision:"r"}, events:[],
  status:{artifacts:{output:"movie.mp4"}}});
document.createElement = () => ({...node(), append(){}});
""", r"""
  let reads = 0, writes = 0, renders = 0;
  get("apply-btn").click = () => renders++;
  global.fetch = async (url, opts) => {
    if (url.endsWith("/chat")) {
      if (++reads === 1) throw new TypeError("connection lost");
      return {ok:true, json:async () => ({stages:["subtitles"], proposal:{
        kind:"settings", before:{subtitle_size:48}, after:{subtitle_size:56},
        expected:{subtitle_size:48}
      }})};
    }
    assert.ok(url.endsWith("/settings"));
    if (++writes > 1) throw new TypeError("lost write response");
    return {ok:true, json:async () => ({job:snapshot})};
  };
  const ask = async () => {
    get("chat-input").value = "Larger subtitles";
    await get("chat-form").submit({preventDefault(){}});
  };
  get("chat-auto").checked = true;
  await ask();
  assert.deepEqual([reads,writes,renders], [2,1,1]);
  get("manual-line").value = "Unsaved";
  await ask();
  assert.equal(get("chat-proposal").hidden, false);
  assert.equal(writes,1);
  get("chat-discard").click();
  get("manual-line").value = "";
  await ask();
  assert.equal(get("chat-auto").checked,false);
  assert.deepEqual([reads,writes,renders], [4,2,1]);
""")

    def test_auto_combined_commit_queues_one_continuation_and_one_explicit_chain(self) -> None:
        self.client(r"""
Object.assign(snapshot, {runtime_state:"idle", tools:{revision:"r"}, events:[],
  status:{artifacts:{output:"movie.mp4"}}});
document.createElement = () => ({...node(), append(){}});
""", r"""
  let saves = 0, queued = 0, stages = 0;
  const lines = {kind:"lines", before:{"1":"original"}, after:{"1":"saved"}};
  const settings = {kind:"settings", before:{subtitle_size:48}, after:{subtitle_size:52},
    expected:{subtitle_size:48}};
  get("apply-btn").click = () => queued++;
  const order = ["tts","subtitles","mix","render","qa"];
  global.fetch = async (url, opts) => {
    if (url.endsWith("/chat")) return {ok:true,json:async () => ({
      stages:order, proposal:saves ? {kind:"produce", start:"tts", revision:"r"} : {kind:"combined",lines,settings}
    })};
    if (url.endsWith("/revise-narration")) {
      assert.deepEqual(JSON.parse(opts.body), {before:lines.before, after:lines.after,
        changes:settings.after, expected:settings.expected});
      saves++;
    }
    if (url.endsWith("/stages")) {
      const body = JSON.parse(opts.body);
      assert.equal(body.stages, "produce");
      assert.equal(body.start, "tts");
      assert.equal(body.revision, "r");
      stages++;
      return {ok:true, json:async () => ({stages:order})};
    }
    return {ok:true,json:async () => url.endsWith("/job") ? snapshot : {job:snapshot}};
  };
  get("chat-auto").checked = true;
  for (const text of ["New line and subtitles", "Rebuild from narration"]) {
    get("chat-input").value = text;
    await get("chat-form").submit({preventDefault(){}});
  }
  assert.deepEqual([saves,queued,stages],[1,1,1]);
""")

    def test_follow_up_keeps_last_preview_and_can_restore_it_without_writing(self) -> None:
        self.client(r"""
Object.assign(snapshot, {runtime_state:"idle", tools:{}, events:[]});
document.createElement = () => ({...node(), append(){}});
""", r"""
  const requests = [];
  global.fetch = async (url, opts) => {
    assert.equal(url, "/api/jobs/job/chat");
    const request = JSON.parse(opts.body);
    requests.push(request);
    if (request.message === "invalid") throw new Error("model unavailable");
    return {ok:true, json:async () => ({stages:["subtitles"], proposal:{
      kind:"settings", before:{subtitle_size:48}, after:{subtitle_size:Number(request.message)},
      expected:{subtitle_size:48}
    }})};
  };
  const ask = async message => {
    get("chat-input").value = message;
    await get("chat-form").submit({preventDefault(){}});
  };
  await ask("62");
  await ask("66");
  assert.equal(requests[1].draft.after.subtitle_size, 62);
  await ask("invalid");
  assert.match(get("chat-diff").textContent, /66/);
  assert.equal(get("chat-input").value, "invalid");
  get("chat-back").click();
  assert.match(get("chat-diff").textContent, /62/);
  assert.equal(get("chat-back").hidden, true);
  await ask("60");
  assert.equal(requests[3].draft.after.subtitle_size, 62);
  get("chat-discard").click();
  await ask("52");
  assert.equal(requests[4].draft, undefined);
  assert.equal(requests[4].history.some(line => line.includes("66")), false);
""")

    def test_library_labels_only_current_qa_failures(self) -> None:
        self.client(r"""
const qaLabels = new Map();
document.createElement = () => {
  const element = node();
  element.children = [];
  element.appendChild = child => element.children.push(child);
  return element;
};
get("job-list").appendChild = button => {
  const [title, label] = button.children;
  qaLabels.set(title.textContent, label.textContent);
};
const originalFetch = global.fetch;
global.fetch = async (url, options) => url === "/api/jobs" ? {ok:true, json:async () => ({jobs:[
  {id:"job"},
  {id:"fresh", qa:{status:"fail", stale:false}, pending_stages:[]},
  {id:"stale", qa:{status:"fail", stale:true}, pending_stages:["mix","render","qa"]},
]})} : originalFetch(url, options);
""", r"""
  assert.equal(qaLabels.get("fresh"), "qa_fail · fresh");
  assert.equal(qaLabels.get("stale"), "needs_attention · stale");
""")

    def test_runner_stage_recovers_after_a_missed_start_and_heartbeat(self) -> None:
        self.client("""
snapshot.active_run_id = "active";
snapshot.active_stage = "mix";
snapshot.events.push({type:"stage_end",stage:"tts",seq:11,run_id:"active"},
  {type:"progress",stage:"mix",done:7,total:10,seq:12,run_id:"active"});
""", r"""
  assert.match(get("runtime-pill").textContent, /7\s*\/\s*10/);
  snapshot.active_stage = "render";
  source.send("heartbeat", undefined, {active_run_id:"active", active_stage:"render"});
  await new Promise(setImmediate);
  assert.match(get("runtime-pill").textContent, /Render/);
  assert.doesNotMatch(get("runtime-pill").textContent, /7\s*\/\s*10/);
""")

    def test_invalid_or_stale_report_cannot_show_green_or_break_reconnect(self) -> None:
        self.client("snapshot.qa = {checks:42};", """
  assert.ok(source);
  snapshot.status = {qa:{stale:true}};
  snapshot.qa = {summary:{pass:1},checks:[{id:"audio",status:"pass",message:"ok"}]};
  source.send("resync");
  await new Promise(setImmediate);
  assert.notEqual(get("qa-summary-badge").className, "pill ok");
""")

    def test_save_preserves_other_drafts_and_refresh_merges_clean_fields(self) -> None:
        self.client("""
snapshot.settings = {loudness:-14, bgm_volume:0.2};
snapshot.subtitles = [{start:0,end:1,text:"original"}];
""", """
  get("seg-text").value = "draft";
  get("set-sub-margin-v").value = "0";
  get(".cue-text").input({target:{value:"draft cue"}});
  get("set-bgm-vol").value = "0.11";
  snapshot.settings.loudness = -18;
  source.send("resync");
  await new Promise(setImmediate);
  assert.equal(Number(get("set-lufs").value), -18);
  const bodies = [];
  global.fetch = async (url, opts) => {
    bodies.push(JSON.parse(opts.body));
    snapshot.settings.bgm_volume = 0.11;
    return {ok:true,json:async () => ({job:snapshot})};
  };
  await get("save-mix-btn").click();
  await get("save-mix-btn").click();
  assert.deepEqual(bodies, [{bgm_volume:0.11,_expected:{bgm_volume:0.2}}]);
  assert.equal(get("seg-text").value, "draft");
  assert.equal(get("set-sub-margin-v").value, "0");
  await get("save-cues-btn").click();
  assert.equal(bodies[1].cues[0].text, "draft cue");
  assert.equal(get("seg-text").value, "draft");
""")

    def test_timeline_scale_does_not_change_clip_or_analysis_boundaries(self) -> None:
        self.client("""
get("timeline-scroll").clientWidth = 908;
snapshot.video = {duration:120};
snapshot.scenes = [{id:1,start:0,end:60},{id:2,start:60,end:120}];
const clips = [], scenes = [];
get("cuts-track").appendChild = el => clips.push(el);
get("scenes-track").appendChild = el => scenes.push(el);
""", """
  const fullWidth = parseFloat(clips.at(-1).style.width);
  assert.equal(fullWidth, 798);
  assert.equal(scenes.length, 2);
  get("timeline-more").click();
  assert.equal(parseFloat(clips.at(-1).style.width), 1598);
  assert.equal(scenes.at(-1).style.left, "800px");
  get("timeline-fit").click();
  assert.equal(parseFloat(clips.at(-1).style.width), fullWidth);
  assert.equal(get("timeline-scroll").scrollLeft, 0);
  assert.equal(snapshot.scenes.length, 2);
""")

    def test_segment_draft_stays_with_its_owner_during_drag(self) -> None:
        self.client("""
get("timeline-scroll").clientWidth = 970;
snapshot.segments.push({id:2,text:"two",start:1,end:2});
const blocks = [];
get("segments-track").appendChild = el => blocks.push(el);
""", """
  get("seg-text").value = "one modified";
  const writes = [];
  global.fetch = async (url, opts) => {
    const body = JSON.parse(opts.body);
    writes.push([url, body]);
    Object.assign(snapshot.segments[url.endsWith("/2") ? 1 : 0], body);
    return {ok:true,json:async()=>({job:structuredClone(snapshot)})};
  };
  async function drag(block) {
    block.setPointerCapture = block.releasePointerCapture = () => {};
    block.pointerdown({clientX:0});
    block.pointermove({clientX:60});
    await block.pointerup({});
  }
  await drag(blocks[1]);
  assert.deepEqual(writes[0], ["/api/jobs/job/segments/2", {start_override:2}]);
  assert.equal(get("seg-text").value, "one modified");
  await drag(blocks.at(-2));
  await get("seg-save-btn").click();
  assert.equal(writes[2][0], "/api/jobs/job/segments/1");
  assert.equal(writes[2][1].text, "one modified");
  assert.equal(Number(writes[2][1].start_override), 1);
  assert.equal(snapshot.segments[1].text, "two");
""")

    def test_import_picker_preserves_preview_and_clears_stale_results_on_type_change(self) -> None:
        self.client("""
get("import-kind").value = "subtitles";
global.FileReader = class {
  readAsDataURL(){this.result = "data:text/plain;base64,dGVzdA=="; this.onload();}
};
""", """
  const requests = [];
  global.fetch = async (url, opts) => {
    requests.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({dry_run:true,affected_stages:["render"],warnings:[]})};
  };
  const input = get("import-file");
  assert.equal(input.accept, ".srt");
  assert.equal(get("import-run-btn").disabled, true);
  input.files = [{name:"captions.srt"}];
  input.change();
  assert.equal(get("import-file-name").textContent, "captions.srt");
  assert.equal(get("import-run-btn").disabled, false);
  await get("import-dryrun-btn").click();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].dry_run, true);
  assert.equal(requests[0].kind, "subtitles");
  assert.match(get("import-result").textContent, /captions.srt/);
  get("import-kind").value = "timeline";
  input.files = [];
  get("import-kind").change();
  assert.equal(input.accept, ".xml,.fcpxml");
  assert.equal(get("import-result").hidden, true);
  assert.equal(get("import-run-btn").disabled, true);
""")

    def test_switching_projects_discards_old_files_and_late_audio_and_export_results(self) -> None:
        self.client("", r"""
  const pending = {};
  const next = {...snapshot, id:"next", segments:[{id:1, text:"New", audio_url:"/next.wav"}]};
  global.fetch = async (url, opts) => {
    if (opts.method === "GET") return {ok:true, json:async()=>next};
    return new Promise(resolve => {pending[url.split("/").pop()] = resolve;});
  };
  get("seg-audio-file").value = "old.wav";
  get("import-file").value = "old.srt";
  get("import-result").textContent = "old";
  get("export-status").textContent = "old";
  const audition = get("seg-audition-btn").click();
  const exportJob = get("export-btn").click();
  get("job-select").change({target:{value:"next"}});
  await new Promise(setImmediate);
  pending.audition({ok:true, json:async()=>({audio_url:"/old.wav"})});
  pending.export({ok:true, json:async()=>({output:"old"})});
  await Promise.all([audition, exportJob]);
  assert.match(get("seg-audio-player").src, /^\/next\.wav\?/);
  for (const id of ["seg-audio-file","import-file"]) assert.equal(get(id).value, "");
  for (const id of ["import-result","export-status"]) assert.equal(get(id).textContent, "");
""")

    def test_failed_navigation_never_retargets_the_visible_editor(self) -> None:
        self.client("", """
  let rejectLoad;
  const writes = [], oldSource = source;
  global.fetch = async (url, opts) => {
    if (opts.method === "GET") return new Promise((_, reject) => {rejectLoad = reject;});
    writes.push(url);
    return {ok:true,json:async()=>({job:structuredClone(snapshot)})};
  };
  const selector = get("job-select");
  selector.value = "job2";
  selector.change({target:selector});
  await new Promise(setImmediate);
  get("seg-text").value = "still editing job";
  await get("seg-save-btn").click();
  rejectLoad(new Error("unavailable"));
  await new Promise(setImmediate);
  await get("seg-save-btn").click();
  assert.deepEqual(writes, ["/api/jobs/job/segments/1", "/api/jobs/job/segments/1"]);
  assert.equal(selector.value, "job");
  assert.equal(oldSource.closed, undefined);
""")

    def test_delayed_put_cannot_replace_a_newer_save(self) -> None:
        self.client("snapshot.settings={loudness:-14,subtitle_margin_v:36};", """
  let release;
  const before = structuredClone(snapshot);
  before.settings.loudness = -18;
  const after = structuredClone(before);
  after.settings.subtitle_margin_v = 0;
  global.fetch = async (url, opts) => {
    if (opts.method === "GET") return {ok:true,json:async()=>after};
    if ("loudness" in JSON.parse(opts.body)) {
      return new Promise(res => {release = () => res({ok:true,json:async()=>({job:before})});});
    }
    return {ok:true,json:async()=>({job:after})};
  };
  get("set-lufs").value = "-18";
  const mix = get("save-mix-btn").click();
  await new Promise(setImmediate);
  get("set-sub-margin-v").value = "0";
  await get("save-sub-style-btn").click();
  release();
  await mix;
  await new Promise(setImmediate);
  assert.equal(Number(get("set-sub-margin-v").value), 0);
  assert.equal(Number(get("set-lufs").value), -18);
""")

    def test_save_does_not_cancel_a_later_terminal_refresh(self) -> None:
        self.client("snapshot.settings={loudness:-14};", """
  let saved, refreshed;
  const before = structuredClone(snapshot);
  before.settings.loudness = -18;
  before.status = {pending_stages:["mix","render"]};
  const after = structuredClone(before);
  after.events.push({type:"job_end",seq:11,run_id:"active"});
  after.runtime_state = "idle";
  after.status = {pending_stages:[]};
  global.fetch = (url, opts) => new Promise(resolve => {
    if (opts.method === "GET") refreshed = () => resolve({ok:true,json:async()=>after});
    else saved = () => resolve({ok:true,json:async()=>({job:before})});
  });
  get("set-lufs").value = "-18";
  const write = get("save-mix-btn").click();
  source.send("job_end",11,{status:"done"});
  saved();
  await write;
  refreshed();
  await new Promise(setImmediate);
  assert.equal(get("dirty-pill").className, "pill ok");
  assert.equal(Number(get("set-lufs").value), -18);
""")

    def test_old_read_cannot_replace_a_newer_successful_save(self) -> None:
        self.client("snapshot.settings = {loudness:-14};", """
  let release;
  const old = JSON.parse(JSON.stringify(snapshot));
  global.fetch = async (url, opts) => opts.method === "PUT"
    ? {ok:true,json:async () => ({job:snapshot})}
    : new Promise(res => {release = () => res({ok:true,json:async () => old});});
  source.send("resync");
  await new Promise(setImmediate);
  snapshot.settings.loudness = -18;
  get("set-lufs").value = "-18";
  await get("save-mix-btn").click();
  release();
  await new Promise(setImmediate);
  assert.equal(Number(get("set-lufs").value), -18);
""")

    @unittest.skipUnless(shutil.which("node"), "requires Node to exercise Studio recovery")
    def test_automatic_refresh_keeps_edits_and_reloads_only_changed_preview(self) -> None:
        script = _CLIENT + r"""
  let loads = 0;
  Object.defineProperty(get("video-player"), "src", {set(){ loads++; }});
  Object.assign(snapshot, {
    has_final:true, final_url:"/final.mp4", final_revision:"first",
    subtitles:[{start:0,end:1,text:"original"}], configured_settings:["bgm_volume"],
    settings:{loudness:-14, subtitle_margin_v:36, bgm_volume:0.4}
  });
  get("refresh-btn").click();
  await new Promise(setImmediate);
  assert.equal(loads, 1);
  get("seg-text").value = "changed";
  get("set-lufs").value = "-18";
  get("set-sub-margin-v").value = "0";
  get("set-burn-sub").checked = false;
  get(".cue-text").value = "draft";
  get(".cue-text").input({target:get(".cue-text")});
  const checkDraft = () => {
    assert.equal(get("seg-text").value, "changed");
    assert.equal(get("set-lufs").value, "-18");
    assert.equal(get("set-sub-margin-v").value, "0");
    assert.equal(get("set-burn-sub").checked, false);
    assert.equal(get(".cue-text").value, "draft");
    assert.equal(get("set-bgm-vol").disabled, true);
  };
  source.onerror();
  source.onopen();
  await new Promise(setImmediate);
  checkDraft();
  assert.equal(loads, 1);
  Object.assign(snapshot, {runtime_state:"idle", active_run_id:null, final_revision:"second"});
  source.send("resync");
  await new Promise(setImmediate);
  checkDraft();
  assert.equal(loads, 2);
  assert.match(get("runtime-pill").className, /hidden/);
  source.send("job_queued",11,{run_id:"foreign"});
  source.send("job_start",12,{run_id:"foreign",active_run_id:null});
  source.send("stage_start",13,{run_id:"foreign"});
  source.send("progress",14,{run_id:"foreign",done:50});
  assert.match(get("runtime-pill").className, /hidden/);
  source.send("job_start",15,{run_id:"active",active_run_id:"active"});
  assert.match(get("runtime-pill").className, /running/);
  snapshot.events = [{seq:16,type:"job_end",run_id:"active"}];
  source.send("job_end",16,{status:"done"});
  await new Promise(setImmediate);
  checkDraft();
  assert.equal(loads, 2);
  const originalFetch = global.fetch;
  global.fetch = async url => url.endsWith("/cancel")
    ? {ok:true,json:async () => ({canceled:false})} : originalFetch(url);
  await get("cancel-btn").click();
  assert.match(get("toast").textContent, /no active/i);
  checkDraft();
  let saved;
  global.fetch = async (url, opts) => {
    saved = JSON.parse(opts.body);
    return {ok:true, json:async () => ({job:snapshot})};
  };
  await get("save-cues-btn").click();
  assert.equal(saved.cues[0].text, "draft");
  get("set-bgm-duck").valueAsNumber = 0;
  get("set-amb-vol").valueAsNumber = 0;
  get("set-lufs").valueAsNumber = -18;
  await get("save-mix-btn").click();
  assert.equal(saved._expected.loudness, -14);
  delete saved._expected;
  assert.deepEqual(saved, {bgm_duck_db:0, ambient_volume:0, loudness:-18});
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = run(["node", "-e", script, STATIC_DIR / "app.js"], check=False, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    @unittest.skipUnless(shutil.which("node"), "requires Node to exercise Studio's JavaScript client")
    def test_restore_deduplicate_and_clear_counts_on_stage_changes(self) -> None:
        script = _CLIENT + r"""
  assert.match(source.url, /since=10&/);
  const display = () => get("runtime-pill").textContent;
  assert.match(display(), /5\s*\/\s*21/);
  const old = display();
  get("ui-language").change({target:{value:"zh-CN"}});
  assert.notEqual(display(), old);
  assert.equal(document.documentElement.lang, "zh-CN");
  get("ui-language").change({target:{value:"en"}});
  assert.equal(document.documentElement.lang, "en");
  source.send("progress", 10, {done:7});
  source.send("progress", 11, {run_id:"previous", done:7});
  source.send("progress", 12, {stage:"vlm", done:7});
  source.send("progress", 13, {done:7,total:2});
  assert.equal(display(), old);
  source.send("progress", 14, {done:18});
  assert.match(display(), /18/);
  assert.ok(!display().includes("/"));
  source.send("progress", 15, {done:21, total:21});
  assert.match(display(), /21\s*\/\s*21/);
  assert.ok(get("runtime-pill").className.includes("running"));
  assert.ok(!get("log-console").textContent.includes('"done"'));
  source.send("job_start", 16, {run_id:"foreign"});
  source.send("stage_start", 17, {run_id:"foreign"});
  source.send("progress", 18, {run_id:"foreign",done:77});
  assert.match(display(), /21\s*\/\s*21/);
  source.send("stage_end", 19, {ok:true});
  assert.ok(!display().includes("21"));
  snapshot.runtime_state = "idle";
  snapshot.events = [{type:"job_end", seq:20, run_id:"active"}];
  source.send("job_end",20,{status:"done"});
  await new Promise(setImmediate);
  source.send("job_queued",21,{run_id:"next",active_run_id:"next"});
  source.send("job_start",22,{run_id:"next",active_run_id:"next"});
  source.send("stage_start",23,{run_id:"next"});
  source.send("progress",24,{done:77});
  assert.ok(!display().includes("77"));
  source.send("progress",25,{run_id:"next",done:4,total:9});
  assert.match(display(), /4\s*\/\s*9/);
  source.send("log",26,{run_id:"next", msg:"unique"});
  source.send("log",26,{run_id:"next", msg:"unique"});
  assert.equal(get("log-console").textContent.split("unique").length, 2);
  const previous = source;
  snapshot.runtime_state = "running";
  snapshot.active_run_id = "next";
  snapshot.events = [
    {type:"progress", seq:25, run_id:"next", stage:"tts", done:4, total:9},
    {type:"log", seq:26, run_id:"next", stage:"tts", msg:"unique"},
  ];
  get("refresh-btn").click();
  await new Promise(setImmediate);
  assert.ok(previous.closed);
  assert.match(source.url, /since=26&/);
  previous.send("progress",27,{run_id:"next", done:87});
  source.send("job_end",27,{status:"done"});
  assert.match(display(), /4\s*\/\s*9/);
  snapshot.runtime_state = "idle";
  snapshot.events.push({type:"job_end", seq:28, run_id:"next"});
  source.send("job_end",28,{run_id:"next",status:"done"});
  await new Promise(setImmediate);
  assert.match(source.url, /since=28&/);
  assert.ok(get("runtime-pill").className.includes("hidden"));
  snapshot.runtime_state = "running";
  snapshot.active_run_id = "new";
  snapshot.event_stream_id = "replacement";
  snapshot.events = [
    {type:"progress", seq:1, run_id:"new", stage:"mix", done:8, total:11},
    {type:"job_start", seq:2, run_id:"other"}
  ];
  source.send("resync");
  await new Promise(setImmediate);
  assert.match(source.url, /since=2&/);
  assert.match(source.url, /generation=replacement/);
  assert.match(display(), /8\s*\/\s*11/);
  snapshot.runtime_state = "idle";
  source.send("heartbeat", undefined, {active_run_id: null});
  await new Promise(setImmediate);
  assert.ok(get("runtime-pill").className.includes("hidden"));
  source.send("job_start",3,{run_id:"new",active_run_id:"new"});
  assert.ok(get("runtime-pill").className.includes("running"));
  source.onerror();
  source.onopen();
  await new Promise(setImmediate);
  assert.ok(get("runtime-pill").className.includes("hidden"));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = run(["node", "-e", script, STATIC_DIR / "app.js"], check=False, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
