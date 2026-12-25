"""Studio browser imports, private production capability and upload boundaries."""
from __future__ import annotations

import base64
import json
import socket
import unittest
import wave
from http.client import HTTPConnection
from unittest.mock import patch
from urllib.parse import quote

from apcore_kit.core import ModuleError

from reachreel.capabilities import create_runtime
from reachreel.domain.models import VideoInfo
from reachreel.pipeline.context import job_video, resolve_workdir_context
from reachreel.server.app import MAX_VIDEO_BYTES

from . import test_studio_progress as progress
from . import test_studio_server as studio

_VIDEO = b"\x00\x00\x00\x18ftypisom" + b"V" * 32


class StudioImportTest(unittest.TestCase):
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req
    client = progress.StudioClientProgressTest.client

    def setUp(self):
        studio.StudioServerTest.setUp(self)
        self.state.work_root = self.work_root / "empty"
        self.enterContext(patch("reachreel.pipeline.context.default_config", return_value=None))
        self.enterContext(patch("reachreel.core.config.Settings.environment_values", return_value={}))
        self.state.fixed_language = None
        self.probe = self.enterContext(patch(
            "reachreel.pipeline.orchestrator.probe_video",
            side_effect=lambda path: VideoInfo(str(path), 4, 320, 180, 24, False),
        ))
        self.enqueue_run = self.state.runner.enqueue
        self.enqueue = self.enterContext(patch.object(
            self.state.runner, "enqueue",
            side_effect=lambda name, wd, stages, **kwargs: {"job_id": name, "stages": stages, "queued": True},
        ))

    def upload(self, query="filename=Trip.mp4", body=_VIDEO, headers=None, truncate=False):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/jobs?" + query, body, {
                "Content-Type": "application/octet-stream", "X-ReachReel-Token": self.token, **(headers or {}),
            })
            if truncate:
                conn.sock.shutdown(socket.SHUT_WR)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_private_capability_rejects_escape_and_reinitialization(self):
        public = create_runtime()
        self.addCleanup(public.close)
        capability = "reel.internal.prepare_video"
        self.assertIsNone(public.registry.get_definition(capability))
        directory = self.state.work_root / "job"
        source = directory / "source" / "test.mp4"
        source.parent.mkdir(parents=True)
        source.symlink_to(self.work_root / "clip.mp4")
        inputs = {"workdir": str(directory), "filename": source.name}
        with self.assertRaises(ModuleError):
            self.state.runtime.call(capability, inputs)
        source.unlink()
        source.write_bytes(_VIDEO)
        result = self.state.runtime.call(capability, inputs)
        self.assertEqual(result["stages"], ["profile", "vlm", "script", "tts", "subtitles", "mix", "render", "qa"])
        with self.assertRaises(ModuleError):
            self.state.runtime.call(capability, inputs)
        self.probe.assert_called_once()
        source.unlink()
        source.symlink_to(self.work_root / "clip.mp4")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(job_video(directory, manifest), {})

    def test_analysis_only_capability_and_stale_selection(self):
        group = "a" * 32
        directory = self.state.work_root / "batch-video"
        source = directory / "source" / "selected.mp4"
        source.parent.mkdir(parents=True)
        source.write_bytes(_VIDEO)
        prepared = self.state.runtime.call("reel.internal.prepare_video", {
            "workdir": str(directory), "filename": source.name, "analysis_only": True, "batch_id": group,
        })
        self.assertEqual(prepared["stages"], ["profile", "vlm"])
        self.assertEqual(self.state.job_card(directory.name, directory)["batch_id"], group)
        code, _, _ = self._req("POST", f"/api/jobs/{directory.name}/stages",
                               body={"stages": "after_analysis"}, token=self.token)
        self.assertEqual(code, 409)
        self.enqueue.assert_not_called()

    def test_distinct_projects_and_review_gate_after_interrupted_analysis(self):
        filename = "Trip \u65c5\u884c.MOV"
        query = "filename=" + quote(filename) + "&language=en"
        code, review = self.upload(query + "&review=1", body=_VIDEO + b"x" * (1024 * 1024),
                                   headers={"X-ReachReel-Brief": "A%20quiet%20lake."})
        self.assertEqual(code, 202, review)
        self.assertEqual(review["stages"], ["profile", "vlm", "script"])
        name = review["job_id"]
        directory = self.state.work_root / name
        self.assertEqual((directory / "source" / filename).stat().st_size, len(_VIDEO) + 1024 * 1024)
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["settings_snapshot"]["content_language"], "en")
        self.assertEqual(manifest["settings_snapshot"]["brief"], "A quiet lake.")
        self.assertTrue(manifest["studio_import"]["review_script"])
        code, _, raw = self._req("POST", f"/api/jobs/{name}/stages", body={"stages": "pending"}, token=self.token)
        self.assertEqual(code, 202, raw)
        self.assertEqual(json.loads(raw)["stages"][-1], "script")
        code, full = self.upload(query)
        self.assertEqual(code, 202, full)
        self.assertNotEqual(name, full["job_id"])
        self.assertEqual(full["stages"][-1], "qa")
        self.assertEqual(len(self.state.discover_jobs()), 2)

    def test_untrusted_inputs_are_rejected_and_incomplete_uploads_removed(self):
        for query, headers, status in [
            ("filename=clip.mp4", {"X-ReachReel-Token": ""}, 401),
            ("filename=clip.mp4", {"Origin": "https://example.org"}, 403),
            ("filename=clip.mp4", {"Content-Type": "application/json"}, 400),
            ("filename=clip.mp4", {"Content-Length": str(MAX_VIDEO_BYTES + 1)}, 413),
            ("filename=clip.mp4&capability_id=reel.job.make", {}, 400),
            ("filename=clip.mp4&review=2", {}, 400),
            ("filename=clip.mp4&analysis=2", {}, 400),
            ("filename=clip.mp4&batch=../bad", {}, 400),
            ("filename=clip.mp4&language=fr", {}, 400),
            ("filename=..%2fclip.mp4", {}, 400),
            ("filename=C%3A%5Cclip.mp4", {}, 400),
            ("filename=clip.mp4&filename=other.mp4", {}, 400),
            ("filename=manifest.json", {}, 400),
        ]:
            with self.subTest(query=query, status=status):
                self.assertEqual(self.upload(query, headers=headers)[0], status)
        self.assertEqual(self.upload(body=b"")[0], 400)
        self.assertEqual(self.upload(body=b"not a video")[0], 400)
        self.assertEqual(self.upload(headers={"Content-Length": "190"}, truncate=True)[0], 400)
        self.probe.assert_not_called()
        self.probe.side_effect = RuntimeError("unreadable stream")
        self.assertEqual(self.upload()[0], 400)
        self.assertEqual(list(self.state.work_root.iterdir()), [])
        self.enqueue.assert_not_called()

    def test_upload_is_removed_when_the_runner_has_stopped(self):
        self.state.runner.stop()
        self.enqueue.side_effect = self.enqueue_run
        code, result = self.upload()
        self.assertEqual(code, 400, result)
        self.assertEqual(result["error"]["code"], "import_failed")
        self.probe.assert_called_once()
        self.enqueue.assert_called_once()
        self.assertEqual(list(self.state.work_root.iterdir()), [])
        self.assertEqual(self.state.discover_jobs(), {})

    def test_upload_becomes_visible_after_enqueue(self):
        before_enqueue = []

        def enqueue(name, workdir, stages, **kwargs):
            before_enqueue.append(((workdir / "manifest.json").is_file(), self.state.resolve_job(name)))
            return {"job_id": name, "stages": stages, "queued": True}

        self.enqueue.side_effect = enqueue
        code, result = self.upload()
        self.assertEqual(code, 202, result)
        self.assertEqual(before_enqueue, [(True, None)])
        self.assertIn(result["job_id"], self.state.discover_jobs())

    def test_voice_upload_is_scoped_and_applies_to_each_project(self):
        config = self.work_root / "studio.toml"
        config.write_text(f'data_root = "{self.work_root}"\n', encoding="utf-8")
        self.state.config_path = config
        endpoint = "/api/voice-profiles"
        pcm = b"\x01\x00" * (24000 * 5)
        recording = {"name": "host", "authorized": True, "voice_engine": "indextts", "content_language": "en",
                     "speed": 1.1, "pitch": 1.5, "pcm": base64.b64encode(pcm).decode("ascii")}

        def master(path, dest, **kwargs):
            with wave.open(str(path), "rb") as clip:
                self.assertEqual((clip.getnchannels(), clip.getframerate(), clip.getsampwidth()), (1, 24000, 2))
                self.assertEqual(clip.readframes(clip.getnframes()), pcm)
            dest.write_bytes(path.read_bytes())
            return 5

        with patch("reachreel.pipeline.voice_profiles.master_reference_audio", side_effect=master) as create:
            for invalid in ({"authorized": False}, {"authorized": 1}, {"pcm": "YQ=="}, {"pcm": "!"}, {"pitch": 9},
                            {"name": "../host"}, {"overwrite": True}, {"audio_path": "/file"}, {"voice_engine": "qwen3"}):
                code, _, _ = self._req("POST", endpoint, body={**recording, **invalid}, token=self.token)
                self.assertEqual(code, 400, invalid)
            create.assert_not_called()
            for expected in (200, 409):
                code, _, raw = self._req("POST", endpoint, body=recording, token=self.token)
                self.assertEqual(code, expected, raw)
            create.assert_called_once()
        code, _, raw = self._req("GET", endpoint, token=self.token)
        self.assertEqual(json.loads(raw)["profiles"], [{"name": "host", "engine": "indextts"}])
        self.assertEqual(self.upload(headers={"X-ReachReel-Voice": "../host"})[0], 400)
        for filename in ("Trip.mp4", "Trip2.mp4"):
            code, result = self.upload("filename=" + filename, headers={"X-ReachReel-Voice": "host"})
            self.assertEqual(code, 202, result)
            directory = self.state.work_root / result["job_id"]
            settings = json.loads((directory / "manifest.json").read_bytes())["settings_snapshot"]
            self.assertEqual(settings["voice_profile"], "host")
            self.assertEqual(settings["tts_engine"], "indextts")
            self.assertEqual((settings["tts_speed"], settings["tts_pitch"]), (1.1, 1.5))
        self.assertEqual(self.enqueue.call_count, 2)
        with patch("reachreel.pipeline.context.default_config", return_value=config):
            _, _, resumed, _ = resolve_workdir_context(directory)
        self.assertEqual(resumed.voice_profile, "host")
        self.assertEqual(resumed.tts_speed, 1.1)
        self.assertEqual(resumed.tts_ref_audio, str(self.work_root / "voices/host/reference.wav"))

    def test_creation_starts_with_a_brief_unless_work_is_pinned_or_active(self):
        setup = r"""
get("studio").dataset.view = "start";
document.createElement = () => Object.assign(node(), {setAttribute(){}, append(){}});
const original = global.fetch;
const result = {jobs:[{id:"job",runtime_state:"idle"}],import_options:{
  translations:{en:{}}, extensions:[".mp4"], max_bytes:1000}};
global.fetch = async path => path === "/api/jobs"
  ? {ok:true,json:async()=>result} : original(path);
"""
        self.client(setup, r"""
  assert.equal(get("studio").dataset.focus, "true");
  assert.equal(get("studio").dataset.view, "start");
  assert.equal(get("studio").dataset.attached, "false");
  assert.equal(get("focus-pick").hidden, false);
  let picked = 0;
  get("video-file").click = () => picked++;
  const enter = options => get("video-brief").keydown({key:"Enter", preventDefault(){}, ...options});
  enter({isComposing:true});
  enter({shiftKey:true});
  assert.equal(picked, 0);
  enter({});
  assert.equal(picked, 1);
  get("video-brief").value = "My story";
  get("focus-options").onclick();
  get("advanced-btn").click();
  get("overview-btn").click();
  assert.equal(get("creation-options").open, true);
  assert.equal(get("video-brief").value, "My story");
  get("import-pane").drop({preventDefault(){}, dataTransfer:{files:[{name:"one.mp4",size:20}]}});
  assert.equal(get("studio").dataset.attached, "true");
  assert.equal(get("focus-pick").hidden, true);
  assert.equal(get("generate-btn").disabled, false);
  get("import-pane").drop({preventDefault(){}, dataTransfer:{files:[
    {name:"one.mp4",size:20},{name:"two.mp4",size:20}]}});
  assert.equal(get("studio").dataset.workspace, "batch");
  assert.equal(get("video-brief").value, "My story");
  assert.match(get("scan-count").textContent, /2 \/ 2/);
""")
        self.client(setup + 'result.pinned_job = "job";', r"""
  assert.equal(get("studio").dataset.view, "project");
  assert.equal(get("project-progress").hidden, false);
""")

    def test_browser_sends_file_once_and_opens_the_accepted_project(self):
        self.client(r"""
const original = global.fetch;
const file = {name:"Trip & lake.mp4",size:500};
let posts=0;
global.fetch = async (path, opts) => {
  if(path === "/api/jobs") return {ok:true,json:async()=>({jobs:[],import_options:{
    translations:{en:{}, "zh-CN":{}}, extensions:[".mp4"], max_bytes:1000}})};
  if(path.startsWith("/api/jobs?")) {
    posts++;
    assert.equal(opts.body,file);
    assert.equal(opts.headers["X-ReachReel-Token"], "token");
    const query=new URL(path,"http://localhost").searchParams;
    assert.equal(query.get("filename"),file.name);
    assert.equal(query.get("language"),"en");
    assert.equal(query.get("review"),"1");
    return {ok:true,json:async()=>({ok:true, job_id:"job"})};
  }
  return original(path,opts);
};
""", r"""
  const drop = files => get("drop-video").drop({preventDefault(){},dataTransfer:{files}});
  drop([file,file]);
  assert.equal(get("generate-btn").disabled,true);
  drop([file]);
  assert.equal(get("studio").dataset.mode,"ai");
  assert.equal(get("desk").dataset.sidebar,"closed");
  get("video-brief").value="A travel story.";
  get("advanced-btn").click();
  assert.equal(get("creation-options").open,true);
  assert.equal(get("desk").dataset.sidebar,"open");
  get("overview-btn").click();
  assert.equal(get("video-brief").value,"A travel story.");
  get("review-first").checked=true;
  get("video-lang").value="en";
  const submit=()=>get("import-form").submit({preventDefault(){}});
  await Promise.all([submit(), submit()]);
  assert.equal(posts,1);
  assert.equal(get("studio").dataset.view,"project");
  assert.equal(get("project-progress").value,5);
  assert.equal(get("project-progress").max,21);
  assert.equal(get("download-video").hidden,true);
""")

    def test_folder_scan_and_batch_review_keep_independent_jobs(self):
        self.client(r"""
const original = global.fetch;
const uploads=[];
const rejected = new Set(["broken.mp4"]);
const enrich = el => Object.assign(el, {setAttribute(){}, append(){}, appendChild(){}});
const previousCreate = document.createElement;
document.createElement = tag => enrich(previousCreate(tag));
global.fetch = async (path, opts) => {
  if (path === "/api/jobs") return {ok:true,json:async()=>({jobs:[],import_options:{
    translations:{en:{}, "zh-CN":{}}, extensions:[".mp4"], max_bytes:1000}})};
  if (path.startsWith("/api/jobs?")) {
    const query = new URL(path,"http://localhost").searchParams;
    assert.equal(query.get("filename"),opts.body.name);
    assert.equal(query.get("review"),"1");
    assert.equal(opts.headers["X-ReachReel-Voice"],"host");
    uploads.push(opts.body.name);
    if (rejected.delete(opts.body.name)) return {ok:false,json:async()=>({ok:false})};
    return {ok:true,json:async()=>({ok:true, job_id:"studio-"+uploads.length})};
  }
  return original(path,opts);
};
""", r"""
  get("studio").dataset.view="start";
  get("quick-batch").click();
  assert.equal(get("desk").dataset.sidebar, "open");
  const files = ["one.mp4","readme.md","broken.mp4","two.mp4",".secret.mp4"].map(name=>({
    name, size:500, webkitRelativePath:"folder/subdir/"+name,
  }));
  get("folder-files").change({target:{files}});
  assert.equal(uploads.length,0);
  assert.match(get("scan-count").textContent,/3 \/ 3/);
  get("batch-all").change({target:{checked:false}});
  assert.equal(get("generate-btn").disabled,true);
  get("batch-all").change({target:{checked:true}});
  get("voice-profile").value="host";
  get("review-first").checked=true;
  const submit = () => get("import-form").submit({preventDefault(){}});
  await submit();
  assert.deepEqual(uploads,["one.mp4","broken.mp4","two.mp4"]);
  await submit();
  assert.deepEqual(uploads,["one.mp4","broken.mp4","two.mp4","broken.mp4"]);
  assert.equal(get("generate-btn").disabled,true);
""")

    def test_batch_search_only_continues_selected_analysis_without_uploading_again(self):
        self.client(r"""
const jobs=[], revived=[];
const before = document.createElement;
document.createElement = tag => Object.assign(before(tag), {setAttribute(){}, append(){}});
const original = global.fetch;
global.fetch = async (path, opts) => {
  if (path === "/api/jobs") return {ok:true,json:async()=>({jobs:[...jobs],import_options:{
    translations:{en:{}, "zh-CN":{}}, extensions:[".mp4"], max_bytes:1000}})};
  if (path.startsWith("/api/jobs?")) {
    const query = new URL(path,"http://localhost").searchParams;
    const batch_id = query.get("batch");
    assert.match(batch_id,/^[a-f0-9]{32}$/);
    assert.equal(query.get("analysis"),"1");
    const id = "studio-" + jobs.length;
    jobs.push({id,batch_id,video:{path:opts.body.name},runtime_state:"idle",pending_stages:["script"],
               scene_summary:jobs.length ? "River" : "Forest"});
    return {ok:true,json:async()=>({ok:true,job_id:id})};
  }
  if (path === "/api/catalogs/chat") {
    assert.equal(JSON.parse(opts.body).message, "Select one river clip");
    return {ok:true,json:async()=>({action:"pick",controls:{theme:"river",limit:1,mode:"separate",
      dedup:false,quality:"all",orientation:"any",speech:"any",preset:"all"}})};
  }
  if (path.endsWith("/stages")) {
    assert.equal(JSON.parse(opts.body).stages,"after_analysis");
    revived.push(path);
    return {ok:true,json:async()=>({ok:true,queued:true})};
  }
  return original(path,opts);
};
""", r"""
  get("studio").dataset.view="start";
  get("quick-batch").click();
  const files=["one.mp4","two.mp4"].map(name=>({name,size:500}));
  get("folder-files").change({target:{files}});
  await get("analyze-btn").click({preventDefault(){}});
  await new Promise(setImmediate);
  assert.equal(jobs.length,2);
  assert.equal(jobs[0].batch_id,jobs[1].batch_id);
  assert.equal(get("batch-results").hidden,false);
  assert.equal(get("batch-chat").hidden,false);
  let apply;
  get("batch-answer").append=(_,button)=>{apply=button;};
  get("batch-input").value="Select one river clip";
  await get("batch-chat").submit({preventDefault(){}});
  assert.equal(get("produce-analyzed").disabled,true);
  assert.equal(revived.length,0);
  apply.remove=()=>{};
  apply.onclick();
  assert.equal(get("batch-search").value,"river");
  assert.equal(get("produce-analyzed").disabled,false);
  assert.equal(revived.length,0);
  get("batch-search").value="river";
  get("batch-search").input();
  get("select-analyzed").change({target:{checked:true}});
  await get("produce-analyzed").click();
  assert.equal(jobs.length,2);
  assert.deepEqual(revived,["/api/jobs/studio-1/stages"]);
""")

    def test_workspace_selects_new_lines_and_keeps_the_draft_during_layout_changes(self):
        self.client(r"""
const prefs = new Map();
window.localStorage = {getItem:k=>prefs.get(k), setItem:(k,v)=>prefs.set(k,v)};
snapshot.segments = [];
snapshot.status = {artifacts:{},pending_stages:["script"]};
get("chat-input").value = "";
get("chat-input").focus = () => {};
const base = global.fetch;
global.fetch = async (path, opts) => path === "/api/jobs"
  ? {ok:true, json:async()=>({jobs:[{id:"job",runtime_state:"running"}],import_options:{
      translations:{en:{line_prompt:"Edit #{id}."}}, extensions:[".mp4"], max_bytes:1000}})}
  : base(path, opts);
""", r"""
  assert.equal(get("studio").dataset.view, "project");
  assert.equal(get("desk").dataset.panel, "library");
  assert.equal(get("chat-send").disabled, true);
  snapshot.segments = [{id:7,text:"First draft",start:0}];
  snapshot.status = {artifacts:{script:"script.json"},pending_stages:["tts"]};
  snapshot.runtime_state = "idle";
  snapshot.events.push({seq:11,type:"job_end",run_id:"active",status:"done"});
  source.send("job_end",11,{status:"done"});
  await new Promise(setImmediate);
  assert.equal(get("chat-send").disabled, false);
  assert.equal(get("seg-text").value, "First draft");
  assert.equal(get("ask-line").hidden, false);
  get("ask-line").click();
  assert.equal(get("chat-input").value.trim(), "Edit #7.");
  get("show-tools").click();
  get("seg-text").value = "Manual draft";
  const preview = get("project-video"), player = get("video-player");
  Object.assign(preview, {currentTime:1.5, readyState:1});
  Object.assign(player, {src:"video.mp4", readyState:0});
  get("advanced-btn").click();
  assert.equal(get("studio").dataset.view, "edit");
  assert.equal(prefs.get("studio.mode"), "pro");
  preview.currentTime=0;
  get("overview-btn").click();
  assert.equal(preview.currentTime,1.5);
  get("advanced-btn").click();
  player.loadedmetadata();
  assert.equal(player.currentTime,1.5);
  player.currentTime=2;
  get("overview-btn").click();
  assert.equal(preview.currentTime,2);
  assert.equal(get("studio").dataset.view, "project");
  assert.equal(prefs.get("studio.mode"), "ai");
  assert.equal(get("desk").dataset.sidebar, "closed");
  get("library-toggle").click();
  assert.equal(get("desk").dataset.sidebar, "open");
  get("desk-layout").value = "stack";
  get("desk-layout").change();
  assert.equal(get("desk").dataset.layout, "stack");
  get("show-library").click();
  get("show-tools").click();
  assert.equal(get("seg-text").value, "Manual draft");
  assert.equal(get("chat-input").value.trim(), "Edit #7.");
  assert.equal(get("desk").dataset.panel, "tools");
""")

    def test_switching_tasks_keeps_independent_imports_and_the_open_project(self):
        self.client(r"""
window.confirm = () => { throw new Error("Unexpected discard prompt"); };
""", r"""
  get("show-tools").click();
  get("seg-text").value = "Manual draft";
  get("chat-input").value = "Shorter please";
  Object.assign(get("project-video"), {currentTime:2, readyState:1});
  get("new-btn").click();
  assert.equal(get("studio").dataset.workspace, "single");
  get("video-brief").value = "Travel";
  get("review-first").checked = true;
  get("video-lang").value = "en";
  get("voice-profile").value = "narrator";
  get("quick-batch").click();
  assert.equal(get("studio").dataset.workspace, "batch");
  assert.equal(get("video-brief").value, "");
  assert.equal(get("review-first").checked, false);
  get("video-brief").value = "Walkthrough";
  get("new-btn").click();
  assert.equal(get("video-brief").value, "Travel");
  assert.equal(get("review-first").checked, true);
  assert.equal(get("video-lang").value, "en");
  assert.equal(get("voice-profile").value, "narrator");
  get("quick-batch").click();
  assert.equal(get("video-brief").value, "Walkthrough");
  get("return-btn").click();
  assert.equal(get("studio").dataset.workspace, "project");
  assert.equal(get("desk").dataset.panel, "tools");
  assert.equal(get("seg-text").value, "Manual draft");
  assert.equal(get("chat-input").value, "Shorter please");
  assert.equal(get("project-video").currentTime, 2);
""")

    def test_environment_uses_request_language_for_incomplete_reports(self):
        from reachreel.i18n import current_language, t, translated_section

        original = current_language()

        def report(settings):
            return {"ok": False, "checks": [{
                "id": "platform", "label": t("doctor.platform"), "value": "unsupported",
                "status": "missing", "ok": False, "required": True,
            }]}

        with patch("reachreel.pipeline.diagnostics.doctor_report", side_effect=report):
            for language in ("zh-CN", "en"):
                code, _, raw = self._req("GET", "/api/doctor?ui_language=" + language, token=self.token)
                self.assertEqual(code, 200, raw)
                data = json.loads(raw)
                self.assertFalse(data["ok"])
                self.assertEqual(data["checks"][0]["label"], translated_section("doctor", language)["platform"])
                self.assertEqual(current_language(), original)

    def test_environment_prioritizes_required_checks_and_can_retry(self):
        self.client(r"""
const rows = [];
document.createElement = () => ({...node(), append(...children){ this.children = children; }});
get("doctor-list").appendChild = row => rows.push(row);
get("doctor-dialog").showModal = () => {};
let attempts = 0;
const base = global.fetch;
global.fetch = async url => url.startsWith("/api/doctor?")
  ? {ok:true, json:async()=>({ok:++attempts > 1, checks:[
      {ok:false, required:false, label:"Optional"},
      {ok:attempts > 1, required:true, label:"Required"},
  ]})}
  : base(url);
""", r"""
  await get("doctor-open").click();
  assert.equal(rows.length, 2);
  assert.equal(rows[0].children[1].textContent, "Required");
  assert.equal(get("doctor-retry").disabled, false);
  await get("doctor-retry").click();
  assert.equal(attempts, 2);
  assert.equal(rows[2].children[1].textContent, "Optional");
""")

    def test_remembered_workspace_and_blocked_storage(self):
        self.client(r"""
window.localStorage = {getItem:key=>key === "studio.mode" ? "pro" : "auto"};
""", r"""
  assert.equal(get("studio").dataset.mode, "pro");
  assert.equal(get("studio").dataset.view, "edit");
  assert.equal(get("desk").dataset.panel, "library");
  assert.equal(get("chat-panel").hidden, false);
  get("overview-btn").click();
  assert.equal(get("studio").dataset.mode, "ai");
""")
        self.client(r"""
Object.defineProperty(window, "localStorage", {get(){throw new Error("Storage blocked")}});
Object.defineProperty(global, "sessionStorage", {get(){throw new Error("Storage blocked")}});
window.location.hash = "#token=valid";
global.history = {replaceState(){window.location.hash = "";}};
""", r"""
  assert.equal(window.location.hash, "");
  assert.equal(get("studio").dataset.mode, "ai");
  get("advanced-btn").click();
  assert.equal(get("studio").dataset.view, "edit");
""")
