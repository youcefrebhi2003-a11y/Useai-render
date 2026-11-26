"""Render "use AI" post media from a JSON job.

Job JSON (validated below):
  {"id": "2026-11-25_s1", "kind": "album" | "reel",
   "slides": [{"title": "...", "body": "..."}],      # 1-8 for album, 3-8 for reel
   "voice": "ar-SA-HamedNeural"}                      # reel only, optional

Output: final/<id>_<n>.png (album, 1080x1350) or final/<id>.mp4 (reel, 1080x1920, H.264/AAC 48k, 30fps, 15-90 s).
Needs the Cairo font installed locally (the Actions workflow downloads it); Chromium does Arabic shaping + bidi.
"""
import asyncio, html, json, re, subprocess, sys, pathlib

OUT = pathlib.Path("out")      # intermediates
FINAL = pathlib.Path("final")  # only finished media; uploaded as-is
ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
MAX_TXT = 400
MIN_REEL_S = 15  # Reels shorter than this underperform; slides are held longer to reach it

CSS = """
*{margin:0;box-sizing:border-box}
body{width:%(w)dpx;height:%(h)dpx;direction:rtl;font-family:'Cairo','Noto Sans Arabic',sans-serif;
 background:radial-gradient(circle at 20%% 10%%,#3b2bd9 0,#120d3a 55%%,#07051c 100%%);color:#fff;
 display:flex;flex-direction:column;justify-content:center;padding:%(top)dpx %(pad)dpx %(bot)dpx;gap:40px;overflow:hidden}
.tag{position:absolute;top:%(tagtop)dpx;right:%(pad)dpx;font:800 44px Cairo,sans-serif;color:#fff;direction:ltr}
.tag b{color:#7cf2c8}
h1{font-weight:800;font-size:%(h1)dpx;line-height:1.4}
h1::after{content:'';display:block;width:120px;height:8px;border-radius:4px;background:#7cf2c8;margin-top:28px}
p{font-weight:600;font-size:%(p)dpx;line-height:1.7;color:#e6e3ff}
.n{position:absolute;bottom:%(pad)dpx;left:%(pad)dpx;font:800 36px Cairo,sans-serif;color:#7cf2c8;direction:ltr}
"""


def validate(job):
    if not isinstance(job, dict):
        raise ValueError("job must be an object")
    if not ID_RE.match(str(job.get("id", ""))):
        raise ValueError("bad id")
    if job.get("kind") not in ("album", "reel"):
        raise ValueError("kind must be album|reel")
    slides = job.get("slides")
    lo, hi = (1, 8) if job["kind"] == "album" else (3, 8)
    if not isinstance(slides, list) or not lo <= len(slides) <= hi:
        raise ValueError(f"slides must have {lo}-{hi} items")
    for s in slides:
        for k in ("title", "body"):
            v = s.get(k, "")
            if not isinstance(v, str) or len(v) > MAX_TXT:
                raise ValueError(f"slide.{k} must be a string <= {MAX_TXT} chars")
        if not s.get("title", "").strip():
            raise ValueError("slide.title required")
    return job


def slide_html(s, i, n, w, h):
    big = h > 1500
    # reel: keep text out of the Reels UI (top bar, caption/buttons at the bottom)
    css = CSS % {"w": w, "h": h, "pad": 90 if big else 80, "top": 300 if big else 170, "bot": 520 if big else 150,
                 "tagtop": 200 if big else 70, "h1": 88 if big else 76, "p": 54 if big else 46}
    num = f'<div class="n">{i}/{n}</div>' if n > 1 else ""
    return (f"<html><head><meta charset='utf-8'><style>{css}</style></head><body>"
            f"<div class='tag'>Yus <b>Ai</b></div><h1>{html.escape(s['title'])}</h1>"
            f"<p>{html.escape(s.get('body', ''))}</p>{num}</body></html>")


async def shoot(slides, w, h, prefix):
    from playwright.async_api import async_playwright
    paths = []
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pg = await b.new_page(viewport={"width": w, "height": h})
        for i, s in enumerate(slides, 1):
            await pg.set_content(slide_html(s, i, len(slides), w, h), wait_until="networkidle")
            await pg.evaluate("document.fonts.ready")
            # shrink text until it fits (long titles/bodies must never be cut off)
            await pg.evaluate("""() => { const b = document.body, h = document.querySelector('h1'), p = document.querySelector('p');
              for (let k = 0; k < 30 && b.scrollHeight > b.clientHeight; k++) {
                h.style.fontSize = parseFloat(getComputedStyle(h).fontSize) * 0.95 + 'px';
                p.style.fontSize = parseFloat(getComputedStyle(p).fontSize) * 0.95 + 'px'; } }""")
            p = OUT / f"{prefix}_{i}.png"
            await pg.screenshot(path=str(p))
            paths.append(p)
        await b.close()
    return paths


async def tts(text, voice, path, tries=3):
    import edge_tts  # unofficial MS voice; fallback plan: Piper TTS (see workflow/README.md)
    for n in range(tries):
        try:
            await edge_tts.Communicate(text, voice).save(str(path))
            return
        except Exception:
            if n == tries - 1:
                raise
            await asyncio.sleep(5 * (n + 1))


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       check=True, capture_output=True, text=True)
    return float(r.stdout.strip())


async def main(job_path):
    job = validate(json.loads(pathlib.Path(job_path).read_text(encoding="utf-8")))
    OUT.mkdir(exist_ok=True)
    FINAL.mkdir(exist_ok=True)
    jid = job["id"]
    if job["kind"] == "album":
        for p in await shoot(job["slides"], 1080, 1350, jid):
            print(p.replace(FINAL / p.name))
        return
    voice = job.get("voice") or "ar-SA-HamedNeural"
    pngs = await shoot(job["slides"], 1080, 1920, jid)
    parts = []
    for i, (s, png) in enumerate(zip(job["slides"], pngs), 1):
        mp3 = OUT / f"{jid}_{i}.mp3"
        try:
            await tts(f"{s['title']}. {s.get('body', '')}", voice, mp3)
            d = duration(mp3) + 0.4
        except Exception as e:  # TTS outage must not kill the post: publish silent (AAC track still present)
            print(f"TTS failed, slide {i} silent: {e}", file=sys.stderr)
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1", str(mp3)])
            d = 3 + len(f"{s['title']} {s.get('body', '')}".split()) / 2.5  # ~reading time
        d = max(d, MIN_REEL_S / len(pngs) + 0.1)
        seg = OUT / f"{jid}_{i}.mp4"
        # slow zoom-in keeps the slide alive; audio padded to slide length
        run(["ffmpeg", "-y", "-loop", "1", "-i", str(png), "-i", str(mp3),
             "-filter_complex", f"[0:v]scale=1188:2112,zoompan=z='min(zoom+0.0004,1.05)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={int(d*30)+1}:s=1080x1920:fps=30,format=yuv420p[v];[1:a]apad,aresample=48000[a]",
             "-map", "[v]", "-map", "[a]", "-t", f"{d:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "60", "-r", "30",
             "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "128k", str(seg)])
        parts.append(seg)
    lst = OUT / f"{jid}_list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    final = FINAL / f"{jid}.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(final)])
    total = duration(final)
    if not MIN_REEL_S - 1 <= total <= 90:
        raise ValueError(f"reel length {total:.1f}s outside {MIN_REEL_S}-90s (Meta limit)")
    print(final)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
