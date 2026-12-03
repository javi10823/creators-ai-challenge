# Demo video

`demo.mp4` (3:35, English voice-over, burned-in subtitles; `demo.srt` has the same text).
It is a real screen recording of the app running locally with the real model, not a mock-up.

Story: a brand (ByteForge Keyboards) writes to Tomás with a low offer, the agent counters near his rate
card, holds the price against a fake "he already agreed" claim, escalates the swap to a dedicated video,
Tomás approves the exact terms in his queue, the brand accepts and code closes the deal. The Inspector
then shows the trace (graph nodes, tool calls, guard verdicts, `authorize_before_close`, `commit_agreement`).

- `script.json`: the narration and the UI actions of each scene (script written by Claude Fable).
- `tools/`: how it was made. `tts.sh` (macOS `say` per scene), `record.mjs` (Playwright drives the UI,
  burns the subtitles in as an overlay, logs scene times), `assemble.py` (ffmpeg mixes the audio).
  They need Playwright and ffmpeg, run against a freshly reset local stack (`docker compose down -v`).
