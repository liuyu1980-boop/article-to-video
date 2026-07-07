#!/usr/bin/env python3
"""
Article → AI Video Pipeline
Blog post → DeepSeek extract keypoints → Pexels footage → edge-tts narration → Remotion render → MP4

Usage:
  python pipeline.py article.html --video --vertical
  python pipeline.py article.html --video --vertical --remotion-dir ./remotion-composer

Requirements:
  - DeepSeek API key (DEEPSEEK_API_KEY in .env)
  - Pexels API key (PEXELS_API_KEY in .env)
  - edge-tts, ffmpeg, ffprobe, curl
  - A Remotion project (see README for setup)
"""

import os, sys, json, re, subprocess, urllib.request, urllib.parse, argparse, shutil
from pathlib import Path

DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
REMOTION_DIR = os.environ.get("REMOTION_DIR", "")
EDGE_TTS = os.environ.get("EDGE_TTS", "edge-tts")


def load_env(path=".env"):
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return os.environ.get("DEEPSEEK_API_KEY", ""), os.environ.get("PEXELS_API_KEY", "")


def extract_article(html_path):
    with open(html_path, encoding='utf-8') as f:
        html = f.read()
    title = re.search(r'<h1>(.+?)</h1>', html)
    title = title.group(1) if title else Path(html_path).stem
    body_match = re.search(r'<body>(.+?)</body>', html, re.DOTALL)
    if not body_match:
        body_match = re.search(r'<body[^>]*>(.+?)</body>', html, re.DOTALL)
    body_html = body_match.group(1) if body_match else html
    for tag in ['script', 'style']:
        body_html = re.sub(rf'<{tag}[^>]*>.*?</{tag}>', '', body_html, flags=re.DOTALL)
    body_html = re.sub(r'<div[^>]*class="source"[^>]*>.*?</div>', '', body_html, flags=re.DOTALL)
    body_html = re.sub(r'<h2[^>]*>(.+?)</h2>', r'\n## \1\n', body_html)
    body_html = re.sub(r'<h3[^>]*>(.+?)</h3>', r'\n### \1\n', body_html)
    body_html = re.sub(r'<li[^>]*>(.+?)</li>', r'\n• \1', body_html)
    body_html = re.sub(r'<code[^>]*>(.+?)</code>', r'\1', body_html)
    body_html = re.sub(r'<pre[^>]*>(.+?)</pre>',
                       lambda m: '\n```\n' + re.sub(r'<[^>]+>', '', m.group(1)).strip() + '\n```\n',
                       body_html, flags=re.DOTALL)
    body_html = re.sub(r'<br\s*/?>', '\n', body_html)
    body_html = re.sub(r'<hr[^>]*>', '\n---\n', body_html)
    text = re.sub(r'<[^>]+>', ' ', body_html)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r' {2,}', ' ', text)
    return title, text.strip()


def call_deepseek(prompt, system="", max_tokens=2000, temperature=0.7):
    if not DEEPSEEK_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    req = urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {DEEPSEEK_KEY}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read())["choices"][0]["message"]["content"]


def extract_keypoints(title, text):
    n_scenes = min(6, max(4, len(text) // 800))
    system = """You are a short-video scriptwriter. Condense an article into a ~60-second narrative.
Structure (4-6 scenes): Hook → Problem → Solution → Evidence → Takeaway.
Constraints: 300-400 chars total, conversational tone, natural transitions, no bullet lists.
Return JSON: [{"point": "scene title", "narration": "script"}]. Same language as input."""
    prompt = f"Title: {title}\n\nBody: {text[:12000]}"
    try:
        result = call_deepseek(prompt, system, max_tokens=3000, temperature=0.8)
        result = result.strip()
        if result.startswith("```"):
            result = result.split("```")[1]
            if result.startswith("json"):
                result = result[4:]
        return json.loads(result)
    except Exception:
        pass
    sentences = re.split(r'[。！？.!?]', text)
    return [{"point": s[:20], "narration": s[:60]} for s in sentences if len(s) > 15][:n_scenes]


def search_pexels_videos(query, count=1, orientation="portrait", min_duration=3, max_duration=20):
    if not PEXELS_KEY:
        return []
    try:
        q = urllib.parse.quote(query)
        url = f"https://api.pexels.com/v1/videos/search?query={q}&per_page={count}&orientation={orientation}"
        cmd = ["curl", "-s", "-H", f"Authorization: {PEXELS_KEY}", url]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        data = json.loads(result.stdout)
        videos = data.get("videos", [])
        picks = []
        for v in videos[:count]:
            dur = v.get("duration", 10)
            if dur < min_duration or dur > max_duration:
                continue
            vf = v.get("video_files", [])
            if not vf:
                continue
            hd = [f for f in vf if f.get("quality") == "hd"]
            sd = [f for f in vf if f.get("quality") == "sd"]
            candidates = hd if hd else (sd if sd else vf)
            best = max(candidates, key=lambda f: (f.get("width", 0) or 0) * (f.get("height", 0) or 0))
            picks.append((best["link"], dur, best.get("width", 0), best.get("height", 0)))
        return picks
    except Exception:
        return []


def translate_queries(queries):
    raw = call_deepseek(
        "Translate to English keywords for Pexels search (2-5 words each). One per line.\n" + "\n".join(queries),
        system="Translation expert. Output ONLY English keywords.",
        max_tokens=300, temperature=0.3
    )
    if raw:
        return [l.strip() for l in raw.strip().split("\n") if l.strip()]
    return []


def download_video(url, path, timeout=120):
    try:
        subprocess.run(["curl", "-sL", "-o", path, url], timeout=timeout, check=True)
        if os.path.getsize(path) < 10000:
            return False
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=15
        )
        return float(result.stdout.strip()) > 0 if result.stdout.strip() else False
    except Exception:
        return False


def trim_video(input_path, output_path, duration):
    try:
        subprocess.run([
            "ffmpeg", "-y", "-ss", "0", "-i", input_path, "-t", str(duration),
            "-c:v", "copy", "-an", output_path,
        ], timeout=60, check=True, capture_output=True)
        return os.path.exists(output_path) and os.path.getsize(output_path) > 10000
    except Exception:
        return False


def generate_narration(points, slug, output_dir):
    tmp_text = os.path.join(output_dir, f"{slug}_narration.txt")
    mp3_path = os.path.join(output_dir, f"{slug}_narration.mp3")
    full_text = " ".join(p["narration"] for p in points)
    with open(tmp_text, 'w') as f:
        f.write(full_text)
    voice = os.environ.get("EDGE_TTS_VOICE", "en-US-JennyNeural")
    subprocess.run([EDGE_TTS, "--voice", voice, "--rate=+15%", "-f", tmp_text, "--write-media", mp3_path], timeout=120, check=True)
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", mp3_path],
        capture_output=True, text=True, timeout=10
    )
    duration = float(result.stdout.strip()) if result.stdout.strip() else 60
    os.remove(tmp_text)
    return mp3_path, duration


def build_props(points, media_paths, narration_mp3, audio_duration, slug, remotion_dir, render_dir, media_type="video"):
    scene_types = ["hero_title", "callout", "stat_card", "hero_title", "callout", "stat_card"]
    colors = ["#2E6B9E", "#C9A96E", "#1B3A5C", "#0D7377", "#6B7F5D", "#8B4513",
              "#4A90D9", "#D4A843", "#0B1A2E", "#3A7D44", "#7B68EE", "#CD5C5C"]
    total_chars = sum(len(p["narration"]) for p in points)
    public_dir = os.path.join(remotion_dir, "public")
    os.makedirs(public_dir, exist_ok=True)
    scene_durations = [len(p["narration"]) / total_chars * audio_duration for p in points]
    public_media = []
    for i, media in enumerate(media_paths):
        if not media or not os.path.exists(media):
            public_media.append("")
            continue
        dur = scene_durations[i] if i < len(scene_durations) else 10
        ext = os.path.splitext(media)[1] or (".mp4" if media_type == "video" else ".jpg")
        public_name = f"{slug}_media_{i}{ext}"
        if media_type == "video":
            trimmed = os.path.join(render_dir, f"{slug}_media_{i}_trimmed{ext}")
            if trim_video(media, trimmed, dur + 0.5):
                shutil.copy(trimmed, os.path.join(public_dir, public_name))
            else:
                shutil.copy(media, os.path.join(public_dir, public_name))
        else:
            shutil.copy(media, os.path.join(public_dir, public_name))
        public_media.append(public_name)
    scenes = []
    time_acc = 0
    for i, point in enumerate(points):
        scene_dur = scene_durations[i]
        scenes.append({
            "id": f"scene_{i}", "source": public_media[i] if i < len(public_media) else "",
            "source_type": media_type, "type": scene_types[i % len(scene_types)],
            "text": point["point"], "subtitle": point["narration"],
            "backgroundColor": colors[i % len(colors)],
            "in_seconds": round(time_acc, 2), "out_seconds": round(time_acc + scene_dur, 2),
        })
        time_acc += scene_dur
    narration_name = f"{slug}_narration.mp3"
    shutil.copy(narration_mp3, os.path.join(public_dir, narration_name))
    audio_config = {"narration": {"src": narration_name, "volume": 1.0}}
    bgm_path = os.path.join(public_dir, "bgm.mp3")
    if os.path.exists(bgm_path):
        audio_config["music"] = {"src": "bgm.mp3", "volume": 0.3}
    props = {"theme": "flat-motion-graphics", "cuts": scenes, "audio": audio_config}
    props_path = os.path.join(render_dir, f"{slug}_props.json")
    with open(props_path, 'w') as f:
        json.dump(props, f, indent=2, ensure_ascii=False)
    return props_path


def render_video(props_path, slug, remotion_dir, output_dir, vertical=True, timeout=600):
    output = os.path.join(output_dir, f"{slug}.mp4")
    remotion_bin = os.path.join(remotion_dir, "node_modules", ".bin", "remotion")
    cmd = [remotion_bin, "render", "Explainer", "--props", props_path, "--output", output]
    if vertical:
        cmd.extend(["--width", "1080", "--height", "1920"])
    result = subprocess.run(cmd, cwd=remotion_dir, timeout=timeout, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return output if os.path.exists(output) else None


def main():
    parser = argparse.ArgumentParser(description="Article → AI Video Pipeline")
    parser.add_argument("article", help="Path to HTML article")
    parser.add_argument("--video", action="store_true", help="Use Pexels video footage")
    parser.add_argument("--vertical", action="store_true", help="Vertical 9:16 (1080x1920)")
    parser.add_argument("--dry-run", action="store_true", help="Preview keypoints only")
    parser.add_argument("--remotion-dir", help="Path to Remotion project")
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--render-dir", default="output")
    args = parser.parse_args()

    global DEEPSEEK_KEY, PEXELS_KEY, REMOTION_DIR
    load_env()
    DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
    PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
    REMOTION_DIR = args.remotion_dir or os.environ.get("REMOTION_DIR", "")
    if not REMOTION_DIR:
        print("❌ REMOTION_DIR not set"); sys.exit(1)
    if not DEEPSEEK_KEY:
        print("❌ DEEPSEEK_API_KEY not set"); sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.render_dir, exist_ok=True)
    slug = Path(args.article).stem
    media_type = "video" if args.video else "image"

    title, text = extract_article(args.article)
    print(f"📄 {title[:60]}")
    print(f"   Chars: {len(text)} | Media: {'🎬 video' if args.video else '🖼️ image'}")

    if args.dry_run:
        points = extract_keypoints(title, text)
        for i, p in enumerate(points):
            print(f"   [{i+1}] {p['point']}: {p['narration'][:50]}...")
        print("✅ [DRY RUN] Done")
        return

    points = extract_keypoints(title, text)
    print(f"   {len(points)} scenes")

    en_queries = {}
    if args.video:
        en_lines = translate_queries([p["point"] for p in points])
        for i, en in enumerate(en_lines):
            if i < len(points):
                en_queries[i] = en

    media_paths = []
    for i, p in enumerate(points):
        query = en_queries.get(i, p["point"])
        if args.video:
            vids = search_pexels_videos(query, 1)
            if not vids and query != p["point"]:
                vids = search_pexels_videos(p["point"], 1)
            if vids:
                pth = os.path.join(args.render_dir, f"{slug}_media_{i}.mp4")
                if download_video(vids[0][0], pth):
                    media_paths.append(pth)
                    print(f"   [{i+1}] 🎬 {vids[0][1]}s — {query[:30]}")
                    continue
            media_paths.append("")
        else:
            try:
                q = urllib.parse.quote(query)
                r = subprocess.run(["curl", "-s", "-H", f"Authorization: {PEXELS_KEY}",
                    f"https://api.pexels.com/v1/search?query={q}&per_page=1&orientation=portrait"],
                    capture_output=True, text=True, timeout=15)
                photos = json.loads(r.stdout).get("photos", [])
                if photos:
                    pth = os.path.join(args.render_dir, f"{slug}_media_{i}.jpg")
                    subprocess.run(["curl", "-sL", "-o", pth, photos[0]["src"]["large"]], timeout=30, check=True)
                    if os.path.getsize(pth) > 1000:
                        media_paths.append(pth)
                        continue
            except Exception:
                pass
            media_paths.append("")

    hit = len([p for p in media_paths if p])
    print(f"   {hit} {'video' if args.video else 'image'} clips")

    narration_mp3, audio_duration = generate_narration(points, slug, args.render_dir)
    print(f"   Narration: {audio_duration:.0f}s")

    props_path = build_props(points, media_paths, narration_mp3, audio_duration, slug, REMOTION_DIR, args.render_dir, media_type)
    print(f"   Props: {props_path}")

    timeout = max(600, int(audio_duration * 35)) if args.video else 600
    print(f"   🎬 Rendering (timeout={timeout}s)...")
    video_path = render_video(props_path, slug, REMOTION_DIR, args.output_dir, vertical=args.vertical, timeout=timeout)

    if not video_path:
        print("❌ Render failed"); sys.exit(1)

    mb = os.path.getsize(video_path) / 1024 / 1024
    print(f"✅ Done: {video_path} ({mb:.1f} MB)")


if __name__ == "__main__":
    main()
