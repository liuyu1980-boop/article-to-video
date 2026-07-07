# Article → AI Video Pipeline

A single-command pipeline that turns a blog post into a short video with AI narration and stock footage.

## What it does

HTML article → DeepSeek keypoint extraction → Pexels stock footage → edge-tts voiceover → Remotion render → MP4

## Quick Start

```bash
pip install edge-tts
export DEEPSEEK_API_KEY="sk-..."
export PEXELS_API_KEY="..."
export REMOTION_DIR="./remotion-composer"
python pipeline.py article.html --video --vertical
```

## How It Works

1. **Extract** — Parses HTML, preserves structure (h2/h3/li/code/pre)
2. **Script** — DeepSeek distills article into 4-6 scene narrative (Hook→Problem→Solution→Evidence→Takeaway)
3. **Footage** — Pexels video search with auto Chinese→English keyword translation
4. **Narration** — edge-tts voiceover (configurable voice per language)
5. **Render** — Remotion composes scenes + subtitles + BGM into MP4

## Environment Variables

| Variable | Required | Default |
|----------|----------|---------|
| `DEEPSEEK_API_KEY` | Yes | — |
| `PEXELS_API_KEY` | For footage | Colored backgrounds |
| `REMOTION_DIR` | Yes | — |
| `EDGE_TTS_VOICE` | No | en-US-JennyNeural |
| `DEEPSEEK_MODEL` | No | deepseek-chat |

## Options

| Flag | Description |
|------|-------------|
| `--video` | Pexels video footage (default: static images) |
| `--vertical` | 9:16 format (1080×1920) |
| `--dry-run` | Preview keypoints only |
| `--remotion-dir` | Path to Remotion project |
| `--output-dir` | Output dir (default: ./output) |

## Tips

- Chinese keywords auto-translated to English for Pexels (higher hit rate), falls back to Chinese
- Render timeout = `narration_duration × 35` seconds (600s minimum)
- Stock footage pre-trimmed per scene for faster render
- Best for articles producing 300-400 chars narration (~60-75s video)

## License

MIT
