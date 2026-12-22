[English](../en/BGM.md) | **简体中文**

# BGM

`inputs/bgm/` 是**本地 BGM 输入目录**，位于可见的素材目录（默认 `~/reach-workspace/reachreel/inputs/bgm/`），不在代码仓库中。用 `reachreel doctor` 查看确切路径。

## 输入目录布局

```text
<data_root>/inputs/
  bgm/      # 背景音乐（当前管线使用）
  fonts/    # 预留：自定义字幕字体
  models/   # 预留：本地模型文件
```

当前只有 `inputs/bgm/` 被管线读取；`fonts/` 与 `models/` 是 `data_root` 下的预留约定，代码尚未使用。

## 用途

`reachreel make` 默认从 `<data_root>/inputs/bgm/` 随机选一首音频，循环播放到视频结束，并在旁白播放时自动压低音乐。

- `inputs/bgm/` 不存在或为空时，管线不混 BGM，正常出片。
- `--background-music FILE` 指定某一首。用 `--background-music-dir DIR` 指定选曲目录。
- `--no-bgm` 让成片不加背景音乐。
- 目录会在首次运行时自动创建。
- 续跑任务并重做混音时，如果已保存的曲目仍可使用，ReachReel 会沿用该曲目。如果文件已丢失，ReachReel 会在音乐目录中重新选曲。目录为空时，会继续制作不含背景音乐的视频。

## 支持格式

`.mp3` `.wav` `.m4a` `.aac` `.flac` `.ogg` `.opus`

## 命名与选择

按情绪命名，方便手动指定：

```text
~/reach-workspace/reachreel/inputs/bgm/
  calm-morning.mp3
  mountain-air.mp3
  river-walk.mp3
```

```bash
reachreel make video.mp4 --background-music ~/Music/calm-morning.mp3
```

## 仓库不附带曲目

不附带任何 BGM。把曲目放进 `data_root` 下的 `inputs/bgm/`；每次混音都从这个目录读取，曲子始终留在本机，不会进入任何仓库。

## 曲目目录

`inputs/bgm/manifest.json` 是可选的。除保存授权元数据外，在旅行/街拍等携带情绪提示的模式下，自动选曲也会匹配其中的 `mood` / `tags` 字段（或曲目文件名词干）。给每首曲子补一条记录，既便于按氛围选曲，也能在发布前导出授权清单：

```json
{
  "tracks": [
    {
      "file": "calm-morning.mp3",
      "title": "Calm Morning",
      "author": "Example Artist",
      "source": "https://example.com/calm-morning",
      "license": "CC0-1.0",
      "duration": 152.3,
      "mood": ["calm", "morning"]
    }
  ]
}
```

`mix` 会把匹配的记录写进 `manifest.json` 的 `bgm_metadata`，`reachreel licenses <workdir>` 再把它渲染成 `licenses.md`。

## 音量与结尾淡出

如果只想调整已有任务的声音，先用 `mix` 重做混音，再用 `make` 更新成片。

```bash
reachreel mix output/my-job --background-music-volume 0.15 --original-audio-volume 0.25
reachreel make output/my-job
```

两个音量参数都按倍率设置。例如 `0.25` 表示混音前把该音轨调到输入音量的四分之一。背景音乐默认是 `0.20`，原声默认是 `0.16`。

用 `--background-music-fade-out SECONDS` 设置音乐在结尾逐渐减小的时长。默认是 `2.0` 秒，设为 `0` 可关闭淡出。

用 `--background-music-reduction` 和 `--original-audio-reduction` 调整旁白播放时压低背景音乐和原声的程度。可在 `-48` 到 `0` dB 之间尝试，例如 `-20` 比 `-10` 压得更低。背景音乐默认为 `-16.0`，原声默认为 `-10.0`。[混音器怎样使用这两个值](CONFIGURATION.md#audio-mixing)

## 授权

请使用 CC0 或明确允许商用的曲目，并在发布前逐首确认授权。没有做过独立授权审查前，不要在本仓库重新分发第三方曲目。

## 本地验证用过的曲目

以下曲目仅用于本地验证，**不随仓库分发**：

| 文件 | 曲名 | 来源 | 元数据授权 |
|---|---|---|---|
| `niagara-ambient.mp3` | Endless Ethereal Ambient Texture with Glockenspiel, Floating Pads and Water | https://archive.org/details/soundica-fs-868373-endless-ethereal-ambient-texture-with-glockenspi | CC0 1.0 |
| `ski-ukulele.mp3` | UKULELE BALLAD BUTTERFLY | https://archive.org/details/UkuleleBalladButterfly | CC0 1.0 |

Internet Archive 的元数据目前把两首曲子标为 CC0 1.0，但这不能证明上传者有权做公共领域 dedication。没有做过独立授权审查前，不要重新分发。
