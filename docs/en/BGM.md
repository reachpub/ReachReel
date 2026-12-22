**English** | [简体中文](../zh-CN/BGM.md)

# BGM

`inputs/bgm/` is a **local input directory** for background music. It lives in the visible media folder (`~/reach-workspace/reachreel/inputs/bgm/` by default), outside the code checkout. `reachreel doctor` prints the exact path.

## Inputs layout

```text
inputs/
  bgm/      # background music (used by the pipeline today)
  fonts/    # reserved for custom subtitle fonts
  models/   # reserved for local model files
```

Only `inputs/bgm/` is consumed today. `fonts/` and `models/` are reserved convention slots inside `data_root`; the pipeline does not read them yet.

## What it is for

`reachreel make` picks an audio file from `inputs/bgm/` at random, loops it to fit the video, and lowers its volume while the narration plays.

- If `inputs/bgm/` is missing or empty, the pipeline runs without BGM.
- `--background-music FILE` selects a specific track. `--background-music-dir DIR` selects a folder to choose from.
- `--no-bgm` leaves background music out of the video.
- The directory is created automatically on first run.
- When you continue a job and rebuild its mix, ReachReel reuses the saved track if it is still available. If the file is gone, ReachReel looks in the music folder and continues without music if the folder is empty.

## Supported formats

`.mp3` `.wav` `.m4a` `.aac` `.flac` `.ogg` `.opus`

## Naming and selection

Naming tracks by mood makes manual selection easier:

```text
~/reach-workspace/reachreel/inputs/bgm/
  calm-morning.mp3
  mountain-air.mp3
  river-walk.mp3
```

```bash
reachreel make video.mp4 --background-music ~/Music/calm-morning.mp3
```

## No bundled tracks

No BGM is bundled. Put your own tracks in `inputs/bgm/` under `data_root`; the pipeline reads that folder on every mix, so the tracks stay on your machine and never enter a repository.

## Track catalog

`inputs/bgm/manifest.json` is optional. Beyond license metadata, when a mode provides a mood hint (such as travel or street presets), automatic track selection matches against each entry's `mood` / `tags` fields (or filename stems). Add an entry per track for mood-aware selection and exportable license attribution before publishing:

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

`mix` copies the matching entry into `manifest.json` as `bgm_metadata`, and `reachreel licenses <workdir>` renders it as `licenses.md`.

## Volume and fade-out

To change only the sound of an existing job, use `mix` and then `make` to update the finished video.

```bash
reachreel mix output/my-job --background-music-volume 0.15 --original-audio-volume 0.25
reachreel make output/my-job
```

Both volume options are multipliers. For example, `0.25` uses a quarter of the input level before mixing. The defaults are `0.20` for background music and `0.16` for the original sound.

Use `--background-music-fade-out SECONDS` to set how long the music fades at the end. The default is `2.0` seconds. Use `0` to turn off the fade.

Use `--background-music-reduction` and `--original-audio-reduction` to control how much music and original audio drop while the narrator speaks. Try values from `-48` to `0` dB. For example, `-20` lowers the sound more than `-10`. The music default is `-16.0` and the original audio default is `-10.0`. [How the mixer uses these values](CONFIGURATION.md#audio-mixing)

## Licensing

Use CC0 or clearly commercial-use-licensed music, and verify the license for every track before publishing. Do not redistribute third-party tracks in this repository without your own license review.

## Tracks used during local validation

These tracks were used locally and are **not distributed** with the repository:

| File | Title | Source | Metadata license |
|---|---|---|---|
| `niagara-ambient.mp3` | Endless Ethereal Ambient Texture with Glockenspiel, Floating Pads and Water | https://archive.org/details/soundica-fs-868373-endless-ethereal-ambient-texture-with-glockenspi | CC0 1.0 |
| `ski-ukulele.mp3` | UKULELE BALLAD BUTTERFLY | https://archive.org/details/UkuleleBalladButterfly | CC0 1.0 |

The Internet Archive metadata currently marks both items as CC0 1.0, but that does not prove the uploader had the right to dedicate them. Do not redistribute them without your own license review.
