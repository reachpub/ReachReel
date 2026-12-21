[English](../en/MEDIA_CATALOG_AND_SELECTION.md) | **简体中文**

# 素材整理与挑片

本文定义 ReachReel 的上游素材整理能力：面向创作者大量原始素材目录的全本地快速初筛、画质体检、重复镜头去重与按主题挑片。

相关文档：[开发文档](DEVELOPMENT.md)（全局 CLI 输出目录与交互约定见 §5.12）、[视频分析与裁剪](VIDEO_ANALYSIS_AND_CUTTING.md)、[桌面版与多前端架构](DESKTOP_ARCHITECTURE.md)、[配置参考](CONFIGURATION.md)、[路线图](ROADMAP.md)。

---

## 1. 产品定位与边界

### 1.1 要解决的问题

旅游博主与内容创作者通常不是从一条现成视频开始工作。一趟旅行或一次拍摄往往产生 50–300 条零散素材（常与照片混放在手机导出目录、SD 卡或移动硬盘里），夹杂着 1 秒误触、失焦模糊、剧烈抖动、镜头遮挡，以及同一街景或菜品连拍 3–5 遍的重复镜头。

ReachReel 现有主流水线（`probe -> profile -> vlm -> script -> tts -> subtitles -> mix -> render -> qa`）解决的是**选定素材之后**的制作交付。素材整理与挑片能力把 ReachReel 向**上游**延伸一步，补齐进剪辑软件或进入解说制作前最耗时的初筛与选片环节，同时严格遵守既定架构红线：

- **全本地优先**：素材与分析结果不出本机，默认不依赖云端 API。
- **磁盘即真相**：所有素材索引状态落盘为显式文件（`catalog.json`、缩略图、审片页、选片结果）。
- **原素材严格只读**：绝不删除、重命名或修改用户的原始素材文件。
- **不做时间线编辑器**：定位依然是原始素材与下游制作/剪辑软件之间的自动化交接层，挑片后直接对接 `reachreel analyze` / `reachreel make` 或通过 `reachreel export` 导出到 Premiere Pro、DaVinci Resolve、FCPXML、剪映与 CapCut。

### 1.2 与第一阶段深度视频分析的严格解耦

第一阶段视频分析（[VIDEO_ANALYSIS_AND_CUTTING.md](VIDEO_ANALYSIS_AND_CUTTING.md)）追求的是**取证级、可回查的帧级事实核验**（主体跟踪、物理接触与动作阶段逐帧确认、剪点保护），单条 8–18 秒实拍冷跑耗时在 100–1,750 秒量级。

如果对 200 条原始素材直接跑第一阶段深分析，耗时会拉长到数天，违背「快速整理」的目标。因此，素材整理与深分析必须分层解耦：

| 层级 | 定位 | 目标耗时 | 产出 |
|---|---|---|---|
| **Tier 0** | 客观技术体检、元数据读取、重复镜头分组 | 毫秒至约 1 秒/条（零 VLM） | 原始技术指标、硬伤标记、重复镜头组、缩略图 |
| **Tier 1** | 轻量语义建索引（`scan`） | 约 1–3 秒/条（单次 VLM 速览） | 标题、描述、结构化标签、景别/运镜、推荐档位 |
| **Tier 2** | 现有第一阶段深分析（`analyze` / `make`） | 分钟级/条（仅跑入选素材） | 带时间证据的动作核验、安全裁剪建议、旁白成片 |

---

## 2. 三级漏斗架构

```text
原始素材目录（只读：本机目录 / 相对路径 / 移动硬盘 / SD 卡）
  │
  ├─► Tier 0：零 VLM 极速技术与元数据体检
  │     • ffprobe 元数据（时长、显示/编码分辨率、帧率、拍摄时间、音轨）
  │     • 清晰度/模糊度、抖动度、曝光异常、黑场与静止区间检测
  │     • 实况伴生视频识别 + 同场景连拍重复镜头分组
  │     • 抽取 1–3 张去重后的轻量缩略图（640px）并记录精确原片时间
  │
  ├─► Tier 1：轻量语义建索引（一次扫描，多次复用）
  │     • 基于缓存缩略图执行单次结构化 VLM 速览
  │     • 落盘 title、description、tags、shot_type、has_people、quality_tier
  │     • 生成 catalog.json 与本地静态审片页 review.html
  │
  ├─► 快速主题挑片与筛选（pick —— 秒级响应，不重解码原片）
  │     • 基于 catalog.json 按主题、预设、硬伤标记、同组择优筛选排序
  │     • 可选对初筛候选的描述/缩略图做一次 VLM/LLM 精排
  │     • 输出 selections/<name>.json + 软链/复制/剪辑包交接
  │
  └─► Tier 2：深度分析与成片制作（仅针对挑出的少数正片）
        • reachreel analyze / reachreel make / reachreel export
```

**核心原则**：**建索引（`scan`）与挑片（`pick`）必须分离。** 创作者对一次旅行素材只需扫描一次，随后可以反复秒级查询「美食特写」「日落无人空镜」「适合做开头 3 秒 Hook 的动感镜头」，无需重复解码原片。

---

## 3. 界定“好视频”：拒绝黑盒单一总分

创作者不信任没有解释的黑盒打分（例如“A 74 分、B 68 分”），因为“好不好”强依赖用途：手持晃动对建筑空镜是硬伤，对滑雪 POV 却是临场感；画面略糊的片段里可能恰好录到了珍贵的笑声或对话。

ReachReel 把视频质量拆成**三个透明、可独立筛选的维度**：

1. **原始客观指标 + 派生硬伤标记（Tier 0）**
   - 落盘原始数值（`sharpness`、`shake`、`exposure_mean`、`clipped_highlight_ratio`、`black_ratio`、`static_ratio`、`speech_present`）以及由此派生的标记（`too_short`、`blurry`、`severe_shake`、`underexposed`、`overexposed`、`black_or_covered`、`static_only`、`live_photo_companion`）。
   - 因为保留了原始数值，切换筛选预设（如 `--preset broll`、`--preset vlog`、`--preset all`）只需毫秒级重算规则，**无需重扫原片**。
2. **同场景重复镜头分组与组内择优**
   - 旅游博主最常见的拍摄习惯是对同一建筑、同一道菜在几分钟内连拍 3–5 遍。
   - 结合相近的 `captured_at`（或文件顺序）与关键帧视觉相似度聚合出 `duplicate_group`，并在组内按清晰度、稳定性与画面完整度排出 `group_rank`（第 1 名为组内最佳）。
   - 同一拍摄对象多条对比择优客观可验，远比绝对美学打分实用。
3. **语义匹配 + 三档推荐 + 关键帧证据（Tier 1）**
   - 给出 `pick` / `keep` / `reject` 三档推荐及一句话理由（`aesthetic_note` / 选片理由），并始终配 1–3 张缓存缩略图呈现，延续 ReachReel「结论可回查证据」的设计原则。

---

## 4. 原素材读取、外部存储与混合目录处理

### 4.1 任意输入路径与只读扫描外部设备

- 绝不要求用户把素材拷贝到 `inputs/` 目录。用户可直接传入任意本机路径、相对路径（如 `../resources/tercel-honor`）或已挂载的外部存储路径（`/Volumes/TravelSSD/DCIM`、SD 卡、NAS 挂载目录）。
- **直接只读扫描，不强制全量拷贝**：一次旅行素材动辄几十到上百 GB，强迫先拷进本机硬盘既慢又占空间。Tier 0/1 仅读取元数据并跳帧解码少量关键帧，不会顺序读完整条大文件；用户可在外接盘上先挑出精选，再只把入选素材拷回本机或导入剪辑软件。
- **外置存储 I/O 保护**：扫描外接卷/可移动介质时限制并发解码数，避免把 SD 卡或普通 USB 移动硬盘打满。
- **手机 USB 直连说明**：macOS 下手机通过 USB 直连走 PTP/MTP 协议，不会挂载成普通 POSIX 目录，FFmpeg 无法直接读取。需先导出或同步到本地/外置盘可读目录再扫描。
- **离线挑片与重连（relink）**：因为 `catalog.json` 和轻量缩略图保存在本地输出目录，即使拔掉移动硬盘或 SD 卡，依然可以随时离线看 `review.html`、跑 `pick` 挑片；等重新插上硬盘后，按 `video_key` 与 `relative_path` 自动关联原片并导出/拷贝选中文件。

### 4.2 图片与视频混合目录

手机和相机导出的目录（例如 `../resources/tercel-honor`）几乎总是照片与视频混放：

- **优雅跳过非视频文件**：第一版聚焦视频整理，自动忽略图片和其他非视频文件并在摘要中清晰汇报（例如 `42 videos; 118 images skipped`），绝不报错中断。
- **实况伴生视频（Live Photo companion）识别**：若同目录下存在与静帧照片（`.heic` / `.jpg` / `.jpeg` / `.dng`）同名且时长极短（如 `<= 3.5 s`）的视频，自动打上 `live_photo_companion` 标记，默认不混入视频选片结果（可通过 `--include-live-photos` 显式纳入），避免大量 2 秒实况短视频刷屏。
- **向前兼容的媒体类型字段**：索引记录统一预留 `media_type`（第一版为 `"video"`，预留 `"image"`），后续扩展“一起挑封面图/小红书配图”时无需推翻数据结构。
- **超长单条素材**：第一版默认按单文件建条目；超过可配置时长阈值（如 `> 30 s`）的一镜到底长素材，可选调用现有 `media.scenes.detect_scenes` 拆成镜头段建索引，便于从长视频里挑出高光片段。

---

## 5. 素材索引输出目录布局

`reachreel scan` 遵循 [开发文档 §5.12](DEVELOPMENT.md) 定义的全局 CLI 输出目录解析、交互式 `Y/n` 确认、源目录内写入警告以及 `-y`/`-q`/`--json` 约定。

素材索引特有的补充约定：

- **默认子目录**：`<workspace>/catalogs/<source_name>/`（不带时间戳后缀，便于对同一素材库反复增量刷新，而不重复产生多份目录）：

  ```text
  <workspace>/catalogs/<source_name>/
  ├── catalog.json
  ├── thumbs/
  │   └── <video_key>/
  │       ├── 01_1.20s.jpg
  │       └── 02_5.60s.jpg
  ├── review.html
  └── selections/
      └── <selection_name>.json
  ```

- **交互确认预览**：在交互终端创建索引目录前，`scan` 一并展示只读源路径、发现的媒体文件统计与最终输出路径：

  ```text
  Source (read-only): /Users/tercel/Workspace/reachpub/resources/tercel-honor
                      (42 videos; 118 images skipped)
  Output directory:   /Users/tercel/Projects/vlog/output/catalogs/tercel-honor
  Create output directory and start scan? [Y/n]
  ```

- **索引随盘携带**时，把 `--workspace` 指向素材盘上的目录。如果直接选择素材目录，索引写入 `<source_dir>/catalogs/<source_name>/`，递归扫描会排除该索引目录。

---

## 6. 数据模型、持久化与缓存策略

### 6.1 单条素材标准结构（`catalog.json`）

`catalog.json` 统一通过 `core.util.atomic_write_json` 原子写入，顶层记录 `schema_version`、`created_at`、`updated_at`、`source_root`、`source_volume`、`summary`，`items` 列表中每条记录明确拆为四块（原片信息、Tier 0 技术指标、Tier 1 语义摘要、人工标注）：

```json
{
  "video_key": "a1b2c3d4e5f6g7h8i9j0",
  "media_type": "video",
  "source": {
    "filename": "IMG_4821.MOV",
    "relative_path": "Day2/IMG_4821.MOV",
    "size_bytes": 48291044,
    "mtime_ns": 1760258538000000000,
    "captured_at": "2026-10-12T17:42:18+09:00",
    "gps_coarse": null
  },
  "tier0_technical": {
    "analyzer_version": 1,
    "duration": 9.4,
    "width": 1080,
    "height": 1920,
    "coded_width": 1920,
    "coded_height": 1080,
    "rotation": 90.0,
    "fps": 60.0,
    "has_audio": true,
    "sharpness": 182.5,
    "shake": 0.18,
    "exposure_mean": 0.52,
    "clipped_highlight_ratio": 0.01,
    "black_ratio": 0.0,
    "static_ratio": 0.12,
    "speech_present": false,
    "visual_signature": "f3a19c08...",
    "flags": [],
    "duplicate_group": "grp_014",
    "group_rank": 1
  },
  "tier1_semantic": {
    "vision_model": "qwen3-vl:8b-instruct",
    "prompt_version": "catalog_skim_v2",
    "content_language": "zh",
    "title": "落日海边木栈道缓推",
    "description": "黄昏暖光下镜头沿海岸木栈道缓慢前推，右侧为平静海面与晚霞，画面稳定无路人。",
    "tags": ["海边", "日落", "空镜", "木栈道", "暖色调"],
    "shot_type": "slow_push",
    "mood": "calm",
    "has_people": false,
    "aesthetic_note": "构图工整、光线层次好",
    "quality_tier": "pick"
  },
  "keyframes": [
    {"time_sec": 1.2, "path": "thumbs/a1b2c3d4e5f6g7h8i9j0/01_1.20s.jpg"},
    {"time_sec": 5.6, "path": "thumbs/a1b2c3d4e5f6g7h8i9j0/02_5.60s.jpg"}
  ],
  "user_curation": {
    "decision": null,
    "title": null,
    "tags": [],
    "note": ""
  }
}
```

技术指标来自有限的抽样窗口，窗口记录在 `sample_windows` 中。`black_intervals` 和 `static_intervals` 使用原片秒数。缩略图采样包含窗口起点，排除终点。`speech_present` 是语音活动估计，采样不可用时可为 null。分段条目共享原片指纹，并记录 `source.start_sec` 和 `source.end_sec`。

`summary.elapsed_seconds` 记录最近一次扫描截至写入索引前的总耗时，包含查找素材和重复镜头分组等全局处理。`summary.video_elapsed_seconds` 以发现的视频相对路径为键，记录计算指纹、技术体检以及对该视频所有场景进行语义速览或检查速览缓存的累计耗时。失败的尝试和缓存检查均计入耗时。两个字段都使用单调时钟按秒计量，旧索引可以缺少这些字段。`scan --json` 返回相同的 `summary`。

### 6.2 持久化与缓存不变量

1. **按内容指纹识别（`video_key`）**：复用 `core.cache.video_key()`（文件大小 + 首尾各 1 MiB SHA-1）。用户给原片改名或移动到子目录后，Tier 0 与 Tier 1 缓存依然命中，无需重跑。
2. **Tier 0 与 Tier 1 独立失效**：
   - `tier0_technical` 与缩略图只绑定 `video_key` 和 `analyzer_version`——切换 VLM 模型或切换 `content_language` 时不重新解码原片。
   - `tier1_semantic` 绑定 `(video_key, vision_model, prompt_version, content_language)`，并直接复用已缓存的缩略图。
   - 两层结果均可对接本机共享缓存（`core.cache.cache_root()`），跨目录复用。
3. **人工标注独立保护**：`user_curation`（人工留用/排除、自定义标题、标签和备注）与 `tier1_semantic` 分离存储。后续升级更强 VLM 执行 `scan --refresh` 刷新语义结果时，绝不覆盖用户手工编辑内容。
4. **缩略图体积控制**：每条素材保留 1–3 张 640px 宽 JPEG/WebP（单张约 20–40 KB；300 条素材总计约 15–30 MB），换取离线秒开审片页与免重解码精排。
5. **隐私与安全**：
   - 所有路径校验防止路径穿越与符号链接越界逃逸。
   - `catalog.json` 绝不写入任何密钥、Token 或凭证。
   - 如读取 GPS 元数据用于地点聚类，仅在本地保留粗粒度聚类信息，对外导出选片或剪辑素材包时一律剥离精确经纬度。

---

## 7. CLI 契约与下游交接

### 7.1 `reachreel scan`

```bash
reachreel scan <source_dir> \
  [--config <file>] \
  [--workspace <dir>] \
  [--basic] \
  [--include-live-photos] \
  [--long-clip-split-seconds 30] \
  [--content-language zh|en] \
  [--vision-model <model>] \
  [--refresh] \
  [-y | --yes] \
  [-q | --quiet] \
  [--json]
```

行为说明：
- `--workspace <dir>` 将索引写入 `<dir>/catalogs/<source_name>/`。根目录的取值优先级见[开发文档 §5.12](DEVELOPMENT.md)。
- 递归发现 `<source_dir>` 下的视频文件（自动跳过隐藏/系统目录和自身输出目录，统计跳过的图片与实况伴生视频）。
- 执行 Tier 0 技术体检、代表帧缩略图抽取与重复镜头分组。
- 除非传入 `--basic`，对通过基础读取的素材执行 Tier 1 轻量 VLM 索引（默认增量复用缓存，`--refresh` 强制刷新）。
- 原子写入 `catalog.json` 并生成本地静态审片页 `review.html`，展示缩略图、硬伤标签、重复组对比、标题、描述与标签。播放器引用可访问的原片，分段条目链接到已保存的原片时间范围。

### 7.2 `reachreel pick`

```bash
reachreel pick <catalog_dir> \
  [--config <file>] \
  [--theme "日落 海边 空镜"] \
  [--preset broll|vlog|all] \
  [--quality pick|keep|all] \
  [--exclude-flags blurry,severe_shake,too_short] \
  [--best-per-group] \
  [--orientation vertical|horizontal] \
  [--no-people] \
  [--speech | --no-speech] \
  [--top 15] \
  [--rerank] \
  [--name sunset_broll] \
  [--source-root <dir>] \
  [--handoff-mode symlink|copy --handoff-dir <dir>] \
  [--export-for-editing <dir> [--video-format mp4|mov]] \
  [--format text|json]
```

行为说明：
- 仅读取 `catalog.json`（秒级完成，不重新解码原片）。
- 执行确定性的结构化筛选（`--preset`、`--quality`、`--exclude-flags`、`--best-per-group`、`--orientation`、`--no-people`、`--speech/--no-speech`）。
- `--theme` 匹配索引文本与素材路径。启用 `--rerank` 时，模型使用相同的索引字段，并记录每条的 `selection_reason`。若同时启用 `--best-per-group`，每个重复组只送一个符合条件的镜头参与精排。
- 落盘 `selections/<name>.json` 并更新 `review.html` 的筛选视图。
- 支持四种下游交接：
  1. **离线审片**：浏览器直接打开 `review.html` 核对结果。
  2. **目录交接**：`--handoff-mode symlink --handoff-dir <dir>`（本机零额外占空间）或 `--handoff-mode copy --handoff-dir <dir>`（只把挑中的正片从外置盘拷回本机；支持外置盘重新挂载后通过 `--source-root <dir>` 自动重连）。
  3. **剪辑软件交接**：`--export-for-editing <dir>` 复用 `media/edit_export.py` 导出统一剪辑素材包（同时包含 Premiere Pro / DaVinci Resolve XML、FCPXML 以及剪映/CapCut 素材，可选 `--video-format mp4|mov`）。 素材文件按选片顺序编号并保留原片名，例如 `clips/0001_Dunes.mp4`。时间线和交接清单引用实际文件路径。
  4. **成片制作交接**：把选片文件传给 `reachreel make`，逐条制作解说成片（Tier 2）。

具名选片在 `selections/` 下记录素材身份、原片区间、筛选条件和理由。更新索引时使用建议锁，扫描覆盖 JSON 前也会检查分析过程中是否有人编辑了索引。

离线审片页支持勾选、取消勾选，并复制制作命令。命令用 `make --keep-clips` 传递所选条目的编号。编号由原片身份和选中区间计算，更新选片结果后不会悄悄制作别的片段。审片过程中原片和已保存的选片文件保持只读。

### 7.3 批量制作交接

`make` 按原有顺序读取选片条目，使用索引定位源目录并辅助重连。重连时核对原片指纹，搜索范围限于记录的源目录或显式传入的 `--source-root`。有入选区间时，以原片时间写入新任务的 `cuts.json`。同一套 `Pipeline` 分析原片，符合条件时复用共享分析缓存，并将裁剪应用到旁白和成片。后续的人工裁剪修改会保留。见[批量制作命令说明](USER_GUIDE.md#batch-production)。

### 7.4 自动合剪候选

`run` 开启 `--auto-join` 后可以把一组有顺序的素材交给一个制作任务。候选来自现有扫描和挑片规则筛出的素材，沿用已选区间和重复镜头处理。初版寻找看起来来自同一次拍摄或同一事件的两条或三条不同镜头。

- 在同一素材目录和画面方向内归组。后段与前段结束最多相隔 12 秒，并为拍摄时间误差允许最多 1.5 秒重叠。每对素材至少有两个共同的语义标签，其中至少一个同时出现在两条索引标题中。三段组合须两两通过匹配。缺少拍摄时间或内容依据时独立出片。用原声和多机位画面的实际连续性做进一步核验属于后续工作。
- 保留前后互补的画面，冗余镜头继续按现有规则去重。按拍摄时间排序并保留已有选片范围。手动合剪直接采用创作者指定的顺序与范围，无索引也可以使用。
- 每个候选引用既有的原片身份和区间。索引无需复制原片。分组理由、建议顺序与保留范围交给制作预览和批量报告。批量编排负责分组制作与失败恢复，索引提供线索和原片重连。见[多段合剪与旁白需求](VIDEO_ANALYSIS_AND_CUTTING.md)。

---

## 8. 架构分层与模块落点

严格遵守项目单向依赖约束（`cli -> pipeline -> {generation, engines, media, domain} -> core`），不把多素材集合逻辑硬塞进单视频 `Pipeline` 编排器：

| 模块 | 所属层级 | 职责 |
|---|---|---|
| `src/reachreel/domain/catalog.py` | `domain/` | 纯数据结构（`Catalog`、`CatalogItem`、`TechnicalMetrics`、`SemanticSummary`、`UserCuration`、`SelectionResult`）、预设阈值判定、重复镜头分组与确定性筛选排序；零 I/O、零外部依赖。 |
| `src/reachreel/media/inspect.py` | `media/` | Tier 0 体检工具：批量读取元数据、清晰度/曝光/抖动测量（复用 `media/scenes.py` 与 `media/scene_changes.py`）、实况伴生视频识别与轻量缩略图抽取。 |
| `src/reachreel/engines/vlm.py` | `engines/` | 新增轻量单次结构化速览 `skim_clip()`，配套多语言提示词放在 `src/reachreel/prompts/<lang>/`；与第一阶段逐帧动作核验回路严格隔离。 |
| `src/reachreel/pipeline/catalog.py` | `pipeline/` | `CatalogPipeline` 编排 `scan`、跨目录缓存合并（`core/cache.py`）、`pick`、静态 `review.html` 生成、软链/复制/重连以及剪辑素材包导出。 |
| `src/reachreel/pipeline/batch.py` | `pipeline/` | `BatchPipeline` 管理跨任务的顺序、检查点和失败处理。素材索引负责挑片和重连，单视频流水线负责任务阶段和产物。 |
| `src/reachreel/cli/main.py` | `cli/` | `scan`、`pick`、`make` 的薄入口、全局 `-q/--quiet` 与共享输出目录确认。 |
| `src/reachreel/locales/{en,zh-CN}.toml` | `locales/` | 提示语、确认文案、摘要提示与硬伤标记的国际化词条（通过 `reachreel.i18n.t()` 渲染）。 |

---

## 9. 分阶段实施与验收计划

### 阶段 A —— 统一 CLI 输出路径与确认机制（[开发文档 §5.12](DEVELOPMENT.md)）

- 将 `analyze` 与 `make` 统一迁移到共享输出目录解析（`--workspace <父根目录>` > `config.toml` 显式 `workspace` > `<CWD>/output/...` 配合交互终端 `Y/n` 确认及源目录内 `[y/N]` 警告）。已有工作目录直接传给 `make` 或 `analyze`。在 `CHANGELOG.zh-CN.md`、`USER_GUIDE.md`、`CONFIGURATION.md` 中同步记录旧 `--workdir` 与 `--out` 的迁移说明。
- 补齐 `-y/--yes` 与全局 `-q/--quiet`。
- **验收测试**覆盖交互终端确认、非交互场景不阻塞、`--json`、显式根目录覆盖、默认输出落在源目录内的提醒，以及父目录不可写报错。`--workspace` 指向素材目录时，素材发现会排除索引目录。

### 阶段 B —— MVP 1：`reachreel scan`（Tier 0 + Tier 1 + `review.html`）

- 实现 `domain/catalog.py`、`media/inspect.py`、轻量 VLM `skim_clip()` 及双语提示词包、`pipeline/catalog.py` 与 `reachreel scan`。
- 完整支持图片/视频混合目录、实况伴生视频过滤、重复镜头分组、按 `video_key` 复用共享缓存，以及静态审片页 `review.html`。
- **验收**：
  - 合成素材单元测试覆盖模糊/清晰区分、黑场/静止检测、极短误触过滤、实况配对识别、重复组排名、路径穿越拦截、改名后缓存命中，以及 `--refresh` 保留 `user_curation`。
  - 真实混合素材目录验收：验证原目录零改动、单条平均耗时达标、混合照片视频不报错。

### 阶段 C —— MVP 2：`reachreel pick` 与下游交付闭环

- 实现结构化筛选、预设切换（`broll` / `vlog` / `all`）、`--theme` 检索与可选 `--rerank`、`selections/*.json`、`--handoff-mode symlink|copy --handoff-dir` 含离线重连，以及对接剪辑包导出。
- **验收**：单元与集成测试验证 `pick` 全程不重解码视频、断开外置盘后可离线选片、重新挂载后正确重连并产出可用的软链/复制目录与剪辑素材包。
- 批量交接测试覆盖已保存选片重连、按区间分别渲染、逐条报告失败和重试时复用已完成的任务。

### 阶段 D —— 后续演进

- 扩展照片/图片整理（`media_type: "image"`），支持封面与图集挑选。
- 面向 1,000+ 条超大规模素材库接入可选本地多模态向量索引（CLIP/SigLIP），加速海量语义召回。
- 在 `reachreel studio` Web 面板中直接提供交互式素材库浏览、星标与一键送入制作（见 [DESKTOP_ARCHITECTURE.md](DESKTOP_ARCHITECTURE.md)）。
