**English** | [简体中文](https://github.com/reachpub/ReachReel/blob/main/README.zh-CN.md)

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/reachpub/ReachReel/main/docs/assets/logo-wordmark-dark.svg">
    <img alt="ReachReel" src="https://raw.githubusercontent.com/reachpub/ReachReel/main/docs/assets/logo-wordmark.svg" width="320">
  </picture>
</h1>

**Turn travel, scenery, and everyday footage into short videos you can share.**

Give ReachReel a clip or a folder of footage. It can watch the footage, pick and join clips, write and record a voiceover, add subtitles, and export an MP4. It's built for individual creators who want to make something out of the footage they've already shot. By default, your footage stays on your Apple silicon Mac.

## Start with footage you already have

| What you've shot | What ReachReel can do with it |
| --- | --- |
| A moment from a trip | Find the detail worth sharing and suggest how to talk about it. A cable car turning around might warrant one conversational line, with room to watch it happen. |
| A landscape or a scene with interesting sound | Give the picture room to breathe with a few words, or let the original sound carry the whole clip. |
| Two or three takes of the same moment | Let ReachReel look for related takes, or choose the clips, order, and ranges yourself. Preview how they meet and decide whether to overlap the original sound at the cut. |
| A whole folder you haven't sorted yet | Browse thumbnails, play the originals, and choose clips in your browser. Once the batch is ready, see the posters, play the finished videos, and review the results on one page. |

**Each video can have its own style.** ReachReel watches the whole clip before suggesting a video direction, a wording style, and a reason. A travel clip can sound like sharing a discovery, a street scene can take a documentary tone, and a competition can focus on the moves that matter.

**Keep control where it matters to you.** Supply context, read or revise the script before recording, then choose a voice and delivery. Make videos in Chinese or English, or export an editing package to finish the cut in your editor.

## Make your first video

**1. Install.** You'll need an Apple silicon Mac. Open Terminal and paste this one line — the installer downloads everything else it needs (FFmpeg, Python, Ollama and the local models) and only asks for your password when the Ollama app requires it. Choose your video language during installation. Select the English voice pack for English voiceover.

```bash
curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash
```

**2. Open Studio.** Run this once and leave Terminal open while Studio is working.

```bash
"$HOME/.local/share/reachreel/.venv/bin/reachreel" studio --open
```

**3. Make your video.** Studio opens in **AI Create** by default. Drop one video onto the page or click **Choose video**. If a project is already open, click **Single** first. Choose **Generate video**. Studio keeps a local copy of the source. When the checks finish, play the MP4, choose **Show in folder** or **Save a copy**. [Review narration or resume a project](docs/en/USER_GUIDE.md#open-studio).

Open **Quick start** for guided narration review. Refine a suggestion before saving it. Use **Tasks** to check multiple videos and resume stopped jobs.

Open **Settings** to preview selected files, change local models and defaults, check cache usage or validate command inputs. You can ask AI or use each panel directly.

**Want to make a change?** Describe the tone at import, for example “Tell a short travel story for a friend.” At script review or after production, ask **ReachReel AI** on the right to shorten the first line. Compare the versions and choose **Apply and generate video**.

**Prefer a timeline?** Choose **Pro workspace** at the top. Media and fine-tuning open on the left. Chat, progress and video actions stay on the right. The browser remembers the mode.

**Process a folder.** Choose **Batch** → **Scan folder**. Select videos and produce them directly, or choose **Analyze only**, review scene summaries and click **Produce selected**. Each video gets its own MP4. Reopen imported clips under **Past batches** after a reload.

**Pick and join clips.** Open **Library**, choose a folder and ask AI to pick three distinct landscape clips for one compilation. Confirm the scan, adjust picks and order, then check the output count and confirm production. Scans keep local copies. [Library guide](docs/en/USER_GUIDE.md#select-and-join-footage-in-library)

On the left, **Single** and **Batch** keep separate drafts on this page. Search previous work in **Projects**, choose or create a voice in **Voices**, and check local dependencies in **System**.

Prefer the command line? Replace the example path with your own video.

```bash
"$HOME/.local/share/reachreel/.venv/bin/reachreel" make "$HOME/Movies/Trip.mp4"
```

Terminal prints the full path. For this example, look for `Trip_narrated.mp4` in the job folder under `~/reach-workspace/reachreel/output/`. The same folder has `subtitles.srt` if you want to use the subtitles separately.

## Choose what to try next

| I want to | Go here |
| --- | --- |
| Pick clips and make several videos from a folder | [Make videos from a folder](docs/en/USER_GUIDE.md#automatic-production) |
| Join two or three clips and preview how the cuts feel | [Make one video from related clips](docs/en/USER_GUIDE.md#make-one-video-from-related-clips) |
| Play originals, select clips, and watch the results in my browser | [Review footage](docs/en/USER_GUIDE.md#scan-and-pick) · [Preview a batch](docs/en/USER_GUIDE.md#batch-production) |
| Review or edit the script before recording | [First full run](docs/en/USER_GUIDE.md#first-full-run) · [Edit a job](docs/en/USER_GUIDE.md#edit-job) |
| Hear different voices, clone a reference voice, and choose a pace | [Choose a voice](docs/en/USER_GUIDE.md#choose-voice) · [Voice profiles](docs/en/USER_GUIDE.md#voice-profiles) · [Adjust the voiceover](docs/en/USER_GUIDE.md#adjust-voiceover) |
| Finish in my editor or prepare a cover and caption | [Export to an editor](docs/en/USER_GUIDE.md#editor-export) · [Prepare a post](docs/en/USER_GUIDE.md#prepare-post) |
| Publish one video with subtitles in several languages | [Export translated subtitle files](docs/en/USER_GUIDE.md#export-translated-subtitles) |

[Full user guide](docs/en/USER_GUIDE.md) · [Installation options](docs/en/USER_GUIDE.md#manual-installation) · [Documentation index](docs/README.md) · [Changelog](CHANGELOG.md) · [Development guide](docs/en/DEVELOPMENT.md)

## License

ReachReel is licensed under Apache-2.0. See the [background music guide](docs/en/BGM.md) for music licensing.
