"""Render "use AI" post media from a JSON job.

Job JSON (validated below):
  {"id": "2026-11-25_s1", "kind": "album" | "reel",
   "slides": [{"title": "...", "body": "..."}],      # 1-8 for album, 3-8 for reel
   "voice": "ar-SA-HamedNeural",                      # reel only, optional
   "bg_url": "https://github.com/<repo>/releases/download/media/bg_x.jpg"}  # optional AI background

Output: final/<id>_<n>.png (album, 1080x1350) or final/<id>.mp4 (reel, 1080x1920, H.264/AAC 48k, 30fps, 15-90 s).
Needs the Cairo font installed locally (the Actions workflow downloads it); Chromium does Arabic shaping + bidi.
"""
import asyncio, base64, html, json, os, random, re, subprocess, sys, pathlib, urllib.request

OUT = pathlib.Path("out")      # intermediates
FINAL = pathlib.Path("final")  # only finished media; uploaded as-is
ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
MAX_TXT = 400
MIN_REEL_S = 15  # Reels shorter than this underperform; slides are held longer to reach it

POSES = pathlib.Path(__file__).parent / "assets" / "poses"
BG_PREFIX = "https://github.com/"  # bg_url must be a release asset of this repo (checked below)
# pose numbers (assets/poses/pose_NN.webp) by role; YouTube-logo poses are never used on Facebook
HOOK = [1, 21, 5, 18, 36, 37, 10]
EXPLAIN = [3, 15, 16, 28, 34, 4, 24, 39, 35, 2, 23, 40]
PHONE = [6, 30]
LAPTOP = [13, 32]
END = [7, 22, 8, 27, 9, 11, 26, 20, 33]

CSS = """
*{margin:0;box-sizing:border-box}
body{width:%(w)dpx;height:%(h)dpx;direction:rtl;font-family:'Cairo','Noto Sans Arabic',sans-serif;color:#fff;overflow:hidden;position:relative;
 background:%(bg)s}
.glow{position:absolute;left:%(gx)dpx;bottom:%(gb)dpx;width:%(gs)dpx;height:%(gs)dpx;border-radius:50%%;
 background:radial-gradient(circle,rgba(124,242,200,.35) 0,rgba(124,92,255,.25) 40%%,transparent 70%%)}
.pose{position:absolute;left:%(px)dpx;bottom:%(pb)dpx;height:%(ph)dpx;filter:drop-shadow(0 18px 40px rgba(0,0,0,.55))}
.card{position:absolute;top:%(ct)dpx;right:%(cr)dpx;width:%(cw)dpx;max-height:%(ch)dpx;overflow:hidden;padding:44px 48px 44px %(cpl)dpx;
 border-radius:36px;background:rgba(12,9,40,.62);border:2px solid rgba(124,242,200,.35);backdrop-filter:blur(6px);
 box-shadow:0 20px 60px rgba(0,0,0,.45);display:flex;flex-direction:column;gap:26px}
.tag{position:absolute;top:%(tagtop)dpx;left:%(pad)dpx;font:800 40px Cairo,sans-serif;color:#fff;direction:ltr}
.tag b{color:#7cf2c8}
h1{font-weight:800;font-size:%(h1)dpx;line-height:1.35}
h1::after{content:'';display:block;width:110px;height:8px;border-radius:4px;background:linear-gradient(90deg,#7cf2c8,#7c5cff);margin-top:22px}
p{font-weight:600;font-size:%(p)dpx;line-height:1.65;color:#ece9ff}
.n{position:absolute;top:%(tagtop)dpx;right:%(pad)dpx;font:800 34px Cairo,sans-serif;color:#7cf2c8;direction:ltr;
 background:rgba(12,9,40,.6);padding:4px 18px;border-radius:20px}
"""
GRADIENT = "radial-gradient(circle at 20% 10%,#3b2bd9 0,#120d3a 55%,#07051c 100%)"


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
    if job.get("bg_url") is not None and not isinstance(job["bg_url"], str):
        raise ValueError("bg_url must be a string")
    return job


def b64(path, mime):
    return f"data:{mime};base64," + base64.b64encode(pathlib.Path(path).read_bytes()).decode()


def fetch_bg(url):
    """Download the AI background (made by n8n via Cloudflare FLUX); any failure -> None -> brand gradient."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not url or not url.lower().startswith(f"{BG_PREFIX}{repo}/releases/download/".lower()):
        return None
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read(8_000_000)
        p = OUT / "bg.jpg"
        p.write_bytes(data)
        return p
    except Exception as e:
        print(f"background download failed, using gradient: {e}", file=sys.stderr)
        return None


def pick_poses(job):
    """One pose per slide: hook first, celebration last, phone/laptop when the slide talks about them; no repeats."""
    slides = job["slides"]
    rnd = random.Random(job["id"])
    used, out = set(), []
    for i, s in enumerate(slides):
        txt = s["title"] + " " + s.get("body", "")
        prefer = []
        if i == 0:
            pool = HOOK
        elif i == len(slides) - 1:
            pool = END
        else:
            pool = EXPLAIN
            if re.search(r"هاتف|جوال|تطبيق|موبايل", txt):
                prefer = PHONE
            elif re.search(r"حاسوب|كمبيوتر|لابتوب|متصفح|موقع", txt):
                prefer = LAPTOP
        free = [p for p in prefer if p not in used] or [p for p in pool if p not in used] or pool
        k = free[0] if free[0] in prefer else rnd.choice(free)
        used.add(k)
        out.append(POSES / f"pose_{k:02d}.webp")
    return out


def slide_html(s, i, n, w, h, bg, pose):
    big = h > 1500
    hook = i == 1
    back = (f"linear-gradient(180deg,rgba(7,5,28,.35) 0,rgba(18,13,58,.55) 50%,rgba(7,5,28,.85) 100%),url('{bg}') center/cover"
            if bg else GRADIENT)
    if big:  # reel: text stays out of the Reels UI (top bar, caption/buttons at the bottom)
        geo = dict(ct=290, cr=60, cw=960, ch=600, cpl=48, ph=700 if hook else 640, px=20, pb=330, pad=60, tagtop=170,
                   h1=84 if hook else 74, p=50)
    else:
        geo = dict(ct=140, cr=50, cw=660, ch=560 if hook else 620, cpl=56, ph=640 if hook else 580, px=-10, pb=0, pad=60, tagtop=56,
                   h1=72 if hook else 62, p=42)
    geo.update(gx=geo["px"] - 60, gb=geo["pb"] + 40, gs=geo["ph"] + 120)
    css = CSS % dict(geo, w=w, h=h, bg=back)
    num = f'<div class="n">{i}/{n}</div>' if n > 1 else ""
    body = f"<p>{html.escape(s.get('body', ''))}</p>" if s.get("body", "").strip() else ""
    return (f"<html><head><meta charset='utf-8'><style>{css}</style></head><body>"
            f"<div class='glow'></div><img class='pose' src='{pose}'>"
            f"<div class='tag'>Yus <b>Ai</b></div>{num}"
            f"<div class='card'><h1>{html.escape(s['title'])}</h1>{body}</div></body></html>")


async def shoot(job, w, h, prefix):
    slides = job["slides"]
    bgf = fetch_bg(job.get("bg_url"))
    bg = b64(bgf, "image/jpeg") if bgf else None
    poses = [b64(p, "image/webp") for p in pick_poses(job)]
    from playwright.async_api import async_playwright
    paths = []
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pg = await b.new_page(viewport={"width": w, "height": h})
        for i, s in enumerate(slides, 1):
            await pg.set_content(slide_html(s, i, len(slides), w, h, bg, poses[i - 1]), wait_until="networkidle")
            await pg.evaluate("document.fonts.ready")
            # shrink text until it fits (long titles/bodies must never be cut off)
            await pg.evaluate("""() => { const c = document.querySelector('.card'), h = c.querySelector('h1'), p = c.querySelector('p');
              for (let k = 0; k < 30 && c.scrollHeight > c.clientHeight + 1; k++) {
                h.style.fontSize = parseFloat(getComputedStyle(h).fontSize) * 0.95 + 'px';
                if (p) p.style.fontSize = parseFloat(getComputedStyle(p).fontSize) * 0.95 + 'px'; } }""")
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
        for p in await shoot(job, 1080, 1350, jid):
            print(p.replace(FINAL / p.name))
        return
    voice = job.get("voice") or "ar-SA-HamedNeural"
    pngs = await shoot(job, 1080, 1920, jid)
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
