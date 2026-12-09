**English** | [简体中文](README.zh-CN.md)

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-wordmark-dark.svg">
    <img alt="ReachReel" src="docs/assets/logo-wordmark.svg" width="320">
  </picture>
</h1>

Turn a raw clip into a finished video with voiceover and subtitles. ReachReel analyzes the footage, writes and records the narration, and mixes the sound on your Mac.

## 1. Install

You need a Mac with Apple silicon. The first installation downloads the tools and models over the internet. Open Terminal and run these three lines.

```bash
git clone https://github.com/reachpub/ReachReel.git
cd ReachReel
./install.sh
```

Choose the video language and data directory during installation. Press Enter to use `~/reach-workspace/reachreel`. The installer saves settings to `~/Library/Application Support/reachreel/config.toml`. Put background music in `inputs/bgm/` under the data directory.

Use `./install.sh --data-dir DIR` to set the data directory during installation. Use `make --workspace DIR` to choose the output directory for one new job. See the [manual installation guide](docs/en/USER_GUIDE.md#manual-installation) or the [early source installation upgrade guide](docs/en/USER_GUIDE.md#upgrade-legacy-installation).

## 2. Make your first video

Run these commands from the `ReachReel` folder where you installed it. They save the absolute command path, switch to your home folder, and then check the setup and make the video. Replace the example video path with yours and keep the quotes.

```bash
REACHREEL_BIN="$PWD/.venv/bin/reachreel"
cd "$HOME"
"$REACHREEL_BIN" doctor
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4"
```

This command writes the narration, generates voiceover and subtitles, and combines them with the original footage. If asked to confirm the paths, check the input and output locations and enter `y`.

## 3. Find the finished video

The command prints the path to the finished video. For a video named `Trip.mp4`, the default path looks like this.

```text
$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890/Trip_narrated.mp4
```

Use the exact job directory printed in Terminal. That directory holds `subtitles.srt` for the separate subtitles and `script.json` for the narration. Run the following check to save the results in `qa.json` and get a nonzero exit code for any warning.

```bash
"$REACHREEL_BIN" check-video "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890" --fail-on-warning --json
```

## Common next steps

### Choose the video language

Use `--language en` for English or `--language zh` for Chinese. This sets the interface, narration, subtitles, and voiceover together. To make an English video, select the English voiceover pack during installation.

```bash
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4" --language en
```

For a Chinese interface with an English video, add `--ui-language zh`. The [language guide](docs/en/USER_GUIDE.md#choose-languages) shows how to check your English voiceover setup and choose an accent.

### Read the narration before making the video

```bash
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4" --review-script
```

Open `script.md` in the job directory to read the narration. To change a line, edit its `text` in `script.json`. Then replace the path below with the new job directory to generate the voiceover and finish the video.

```bash
"$REACHREEL_BIN" make "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890"
```

### Let viewers turn subtitles on or off

Render the existing job again. Replace the example directory with your job directory.

```bash
"$REACHREEL_BIN" render "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890" --subtitle-mode selectable
```

## Find a guide

| I want to | Guide |
|---|---|
| Add context, change how the narration sounds, or adjust subtitles | [User guide](docs/en/USER_GUIDE.md#first-full-run) |
| Listen to voices and pick one | [Choose a voice](docs/en/USER_GUIDE.md#choose-voice) |
| Change the speaking speed or delivery | [Adjust the voiceover](docs/en/USER_GUIDE.md#adjust-voiceover) |
| Find clips to keep from a folder of footage | [Scan and pick clips](docs/en/USER_GUIDE.md#scan-and-pick) |
| Pick footage, review it, and make narrated videos | [Review and produce a batch](docs/en/USER_GUIDE.md#batch-production) |
| Automatically scan, pick, and produce videos | [Run a folder in one step](docs/en/USER_GUIDE.md#automatic-production) |
| Edit in Premiere Pro, DaVinci Resolve, Final Cut Pro, Jianying, or CapCut | [Export to an editor](docs/en/USER_GUIDE.md#editor-export) |
| Change narration, trim footage, or bring edits back from an editor | [Edit a job](docs/en/USER_GUIDE.md#edit-job) · [Import edits](docs/en/USER_GUIDE.md#import-edits) |
| Review or edit a job in the browser | [Open the editing panel](docs/en/USER_GUIDE.md#open-studio) |
| Check the finished video or get it ready to publish | [Check the video](docs/en/USER_GUIDE.md#check-video) · [Prepare a cover and text](docs/en/USER_GUIDE.md#prepare-post) |
| Change voice languages, add music, or save defaults | [Languages and voices](docs/en/LANGUAGES.md) · [Background music](docs/en/BGM.md) · [Configuration](docs/en/CONFIGURATION.md) |
| Run jobs from a script or an AI agent | [Automation and agents](docs/en/USER_GUIDE.md#agent-workflow) |
| Explore the architecture, run tests, or contribute | [Development guide](docs/en/DEVELOPMENT.md) · [Documentation index](docs/README.md) |

Browse the [English documentation](https://reachpub.github.io/ReachReel/) or the [Simplified Chinese documentation](https://reachpub.github.io/ReachReel/zh-CN/).

## License

ReachReel is licensed under Apache-2.0. See the [background music guide](docs/en/BGM.md) for music licensing.
