[English](https://github.com/reachpub/ReachReel/blob/main/README.md) | **简体中文**

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/reachpub/ReachReel/main/docs/assets/logo-wordmark-dark.svg">
    <img alt="ReachReel" src="https://raw.githubusercontent.com/reachpub/ReachReel/main/docs/assets/logo-wordmark.svg" width="320">
  </picture>
</h1>

**把随手拍的旅行、风景和日常素材，做成可以分享的短视频。**

给 ReachReel 一条视频或一个素材文件夹，它可以帮你看片、挑片、合剪、写旁白、配音和加字幕，最后导出 MP4。适合想把拍过的素材做成作品的个人创作者。默认在 Apple 芯片 Mac 上处理，原片留在本机。

## 拿你的素材举个例子

| 你手上有什么 | ReachReel 能帮你做什么 |
| --- | --- |
| 一段旅行随拍 | 找到整段最值得讲的看点，选适合这段内容的说法。比如缆车掉头，可以用朋友聊天的口吻，只在有内容可讲时加一句。 |
| 一段风景或有趣的现场声 | 让画面多停一会儿，少说几句，或者全片保留原声。 |
| 同一件事分开拍了两三段 | 让 ReachReel 尝试把相关镜头分组，或者自己指定片段、顺序和保留范围。先预览接点，再决定要不要让两边的原声短暂交叠。 |
| 一整个文件夹，拍完还没挑片 | 在网页上看缩略图、播放原片、勾选要做的片段。批量做完后，在一个网页里看封面、播成片和查看检查结果。 |

**每条片可以用不同的说法。** ReachReel 先看整段，再建议适合的剪辑方向、文案口吻和理由。旅行可以像分享见闻，街头素材可以用纪实口吻，比赛则可以讲关键进展。

**想自己决定的地方，可以先看再改。** 生成前可以补充背景，写完后可以先审旁白，再选男声、女声和朗读风格。做中文或英文成片都可以。要继续精剪，也可以导出素材包给常用剪辑软件。

## 做出第一条视频

**1. 安装。** 只需要一台 Apple 芯片 Mac。打开「终端」，粘贴并运行下面这行——FFmpeg、Python、Ollama 和本地模型都由安装器自动下载；只有安装 Ollama 应用时才可能要求输入密码。安装时可选择成片语言，要做英文配音就选装英文配音包。

```bash
curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash
```

**2. 放入一条原片。** 把最后一对引号里的路径换成你的视频位置，保留双引号。出现确认提示时，核对原片和输出位置后输入 `y`。

```bash
"$HOME/.local/share/reachreel/.venv/bin/reachreel" make "$HOME/Movies/Trip.mp4"
```

**3. 播放成片。** 终端会打印成片的完整路径。用上面的例子，文件名是 `Trip_narrated.mp4`，默认保存在 `~/reach-workspace/reachreel/output/` 下的任务目录里。想单独用字幕，打开同目录下的 `subtitles.srt`。

## 下一步，按你想做的事选

| 我想做什么 | 看这里 |
| --- | --- |
| 从一整个素材文件夹挑片并批量出片 | [从素材文件夹自动出片](docs/zh-CN/USER_GUIDE.md#automatic-production) |
| 合并两三段视频，先看看接点自然不自然 | [把相关素材剪成一条视频](docs/zh-CN/USER_GUIDE.md#把相关素材剪成一条视频) |
| 在浏览器里播原片、选素材、看成片 | [素材审片](docs/zh-CN/USER_GUIDE.md#scan-and-pick) · [批次预览](docs/zh-CN/USER_GUIDE.md#batch-production) |
| 先审阅或修改旁白，再开始配音 | [第一次完整制作](docs/zh-CN/USER_GUIDE.md#first-full-run) · [修改任务](docs/zh-CN/USER_GUIDE.md#edit-job) |
| 听内置音色、克隆参考音色或调整语速 | [选择音色](docs/zh-CN/USER_GUIDE.md#choose-voice) · [克隆声音与音色档案](docs/zh-CN/USER_GUIDE.md#voice-profiles) · [调整配音](docs/zh-CN/USER_GUIDE.md#adjust-voiceover) |
| 导入剪辑软件，或准备封面和发布文案 | [导出剪辑素材包](docs/zh-CN/USER_GUIDE.md#editor-export) · [准备发布](docs/zh-CN/USER_GUIDE.md#prepare-post) |
| 给同一个视频发布多种语言的字幕 | [导出多语言字幕文件](docs/zh-CN/USER_GUIDE.md#export-translated-subtitles) |

[完整使用指南](docs/zh-CN/USER_GUIDE.md) · [安装选项](docs/zh-CN/USER_GUIDE.md#manual-installation) · [文档索引](docs/README.md) · [更新记录](CHANGELOG.zh-CN.md) · [开发指南](docs/zh-CN/DEVELOPMENT.md)

## 许可

ReachReel 使用 Apache-2.0 许可。背景音乐的使用条件见[背景音乐指南](docs/zh-CN/BGM.md)。
