# SubToLearn

Japanese–Spanish dual subtitles with time-based alignment and word-level coloring.

This script:
- Syncs the Japanese SRT to a video with `ffsubsync` (default when a video is provided).
- Aligns Spanish cues to Japanese timing using monotonic time overlap logic.
- Uses SimAlign to word-align JP/ES and color matched words.
- Writes a single ASS file with JP on top and ES on bottom.
- Optionally renders a video with burned-in subtitles.

## Example Output

![Example 1](example_pic_1.png)

![Example 2](example_pic_2.png)

## Files
- `subcreation_v7_time_based.py` — main script
- `Kimi_jp.srt` — example Japanese subtitles (raw)
- `Kimi_es.srt` — example Spanish subtitles (raw)

## Requirements
Python packages:
- `simalign`
- `torch`
- `transformers`
- `fugashi[unidic-lite]`
- `pykakasi` (only if using `--romaji`)

External tools (optional):
- `ffsubsync` (for syncing JP to video)
- `ffmpeg` + `ffprobe` (only if using `--video`)

Install packages (example):
```bash
pip install simalign torch transformers "fugashi[unidic-lite]" pykakasi
```

## Basic Usage
Default behavior: if you pass a video, JP will be synced with ffsubsync. No video is rendered unless you pass `--video`.

```bash
python subcreation_v7_time_based.py Kimi_jp.srt Kimi_es.srt output.ass Kimi.mp4
```

Skip syncing (JP already synced):
```bash
python subcreation_v7_time_based.py Kimi_jp_ffsubsync.srt Kimi_es.srt output.ass --no-sync-jp
```

Render video (opt-in):
```bash
python subcreation_v7_time_based.py Kimi_jp.srt Kimi_es.srt output.ass Kimi.mp4 --video
```

Short test run (first 120s):
```bash
python subcreation_v7_time_based.py Kimi_jp.srt Kimi_es.srt output.ass Kimi.mp4 --duration 120
```

Romaji output:
```bash
python subcreation_v7_time_based.py Kimi_jp.srt Kimi_es.srt output.ass Kimi.mp4 --romaji
```

## Flags
- `--no-sync-jp` : Skip ffsubsync (assume JP is already synced).
- `--video` : Render a video with burned-in ASS subtitles.
- `--ffsubsync-path PATH` : Path to `ffsubsync` executable (default: `ffsubsync`).
- `--ffsubsync-ref STREAM` : Reference stream for ffsubsync (default: `0:1`).
- `--ffsubsync-out PATH` : Where to write the synced JP SRT (default: temporary file).
- `--duration SECONDS` : Limit processing to the first N seconds.
- `--speed FLOAT` : Output playback speed (requires `--video`).
- `--cache PATH` : Alignment cache file (default: `alignment_cache.json`).
- `--fontsize INT` : ASS font size (default: 42).
- `--primary-margin INT` : Bottom margin for JP (top line). Default: 130.
- `--secondary-margin INT` : Bottom margin for ES (bottom line). Default: 30.
- `--font NAME` : Font name for ASS output (default: `Noto Sans`).
- `--romaji` : Romanize Japanese text with `pykakasi`.

## Output
- `output.ass` — ASS subtitle file with JP (top) and ES (bottom)
- If `--video` is used, a `*_FINAL.mkv` file is created.

## Notes
- Time alignment is monotonic and overlap-based, so it works robustly across different subtitle segmentations.
- Word-level coloring is best-effort and depends on tokenization quality.
