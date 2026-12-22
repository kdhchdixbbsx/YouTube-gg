"""Daily YouTube Shorts pipeline: topic -> script (Groq) -> voice -> animated video -> upload."""
import array, hashlib, json, math, os, pathlib, random, re, subprocess, sys, time
from collections import Counter

NICHE = "viral funny TikTok-style storybook twists"
STYLE = "story"                         # "story" = cartoon people acting out a movie prompt, "cartoon" = talking mascot, "footage" = stock footage
GENRE = "viral funny TikTok storybook, fast hook, relatable chaos, wholesome punchline"
MADE_FOR_KIDS = False                   # set True if your audience is mainly children (YouTube rule)
VOICE = "en-US-AndrewNeural"            # edge-tts voice
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b"
GROQ_FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL") or "llama-3.3-70b-versatile"
PRIVACY = os.environ.get("PRIVACY") or "private"   # private / unlisted / public
AI_DISCLOSURE = (os.environ.get("AI_DISCLOSURE") or "false").lower() == "true"
DRY_RUN = (os.environ.get("DRY_RUN") or "").lower() == "true"
YT_REGION = os.environ.get("YT_REGION") or "US"
YT_CATEGORY_ID = os.environ.get("YT_CATEGORY_ID") or "23"  # 23 = Comedy, 24 = Entertainment, 27 = Education
TRENDING_HASHTAG_COUNT = int(os.environ.get("TRENDING_HASHTAG_COUNT") or "4")

ROOT = pathlib.Path(__file__).parent
WORK = ROOT / "work"
GENERATED_PREMISES_FILE = ROOT / "generated_premises.txt"


# ---------------------------------------------------------------- topic + script
def _extract_json_obj(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty response content from Groq")
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            parsed = json.loads(cleaned[start:end + 1])
        else:
            raise
    if not isinstance(parsed, dict):
        raise ValueError("Groq JSON response was not a JSON object")
    return parsed


def _retry_after_seconds(resp, default=12.0):
    ra = resp.headers.get("Retry-After")
    if ra:
        try:
            return max(1.0, min(60.0, float(ra)))
        except ValueError:
            pass
    m = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)s", resp.text, re.I)
    if m:
        return max(1.0, min(60.0, float(m.group(1)) + 1.0))
    return default


def groq_chat(prompt, json_mode=True, max_tokens=2000, system_prompt=None):
    """Send a chat completion request to Groq, handle 429 rate limits, and retry cleanly."""
    import requests
    models = [GROQ_MODEL]
    if GROQ_FALLBACK_MODEL and GROQ_FALLBACK_MODEL != GROQ_MODEL:
        models.append(GROQ_FALLBACK_MODEL)

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    last_err = None
    for model_name in models:
        modes = [True, False] if json_mode else [False]
        for use_json_mode in modes:
            payload = {
                "model": model_name,
                "messages": messages,
                "max_tokens": max_tokens,
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}

            r = None
            hit_429 = False
            for rate_try in range(3):
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
                    json=payload,
                    timeout=120,
                )
                if r.status_code == 429:
                    hit_429 = True
                    wait_s = _retry_after_seconds(r, default=12.0 * (rate_try + 1))
                    print(f"Groq HTTP 429 (model={model_name}, json_mode={use_json_mode}) - sleeping {wait_s:.1f}s")
                    last_err = requests.HTTPError(f"Groq HTTP 429: {r.text}", response=r)
                    time.sleep(wait_s)
                    continue
                hit_429 = False
                break

            if r is not None and not r.ok:
                msg = f"Groq HTTP {r.status_code} (model={model_name}, json_mode={use_json_mode}): {r.text}"
                print(msg)
                last_err = requests.HTTPError(msg, response=r)
                if hit_429 and model_name != models[-1]:
                    break
                if r.status_code == 400 and "json_validate_failed" in r.text and use_json_mode:
                    continue
                if r.status_code == 400 and model_name != models[-1]:
                    break
                raise last_err

            data = r.json()
            msg_obj = (data.get("choices") or [{}])[0].get("message") or {}
            text = msg_obj.get("content")
            if not isinstance(text, str) or not text.strip():
                last_err = ValueError(f"Empty content from Groq (model={model_name}, json_mode={use_json_mode})")
                print(last_err)
                continue
            return _extract_json_obj(text) if json_mode else text

    raise RuntimeError(f"Groq request failed: {last_err}")


def new_premise(recent):
    """Ask Groq for a fresh movie prompt when topics.txt runs out (story mode)."""
    prompt = ("Invent ONE fresh, viral, funny TikTok-style storybook premise for a two-minute animated story. "
              "Start with a scroll-stopping hook and a funny everyday mix-up or dramatic overreaction. "
              "One sentence, max 22 words, no brand names, no celebrities. "
              "It must be different from all of these:\n" + "\n".join(recent[-25:]) +
              "\nReturn ONLY a JSON object: {\"premise\": \"...\"}")
    last = None
    for _ in range(3):
        try:
            parsed = groq_chat(prompt, json_mode=True, max_tokens=600)
            premise = " ".join(str(parsed["premise"]).split())
            if premise and premise not in recent:
                with open(GENERATED_PREMISES_FILE, "a", encoding="utf-8") as f:
                    f.write(premise + "\n")
                return premise
        except Exception as e:
            last = e
            print("premise attempt failed:", e)
    raise RuntimeError(f"Could not invent a new premise: {last}")


def pick_topic():
    topics_file = ROOT / "topics.txt"
    topics = [t.strip() for t in topics_file.read_text(encoding="utf-8").splitlines() if t.strip()] if topics_file.exists() else []
    used_file = ROOT / "used.txt"
    used_list = [t.strip() for t in used_file.read_text(encoding="utf-8").splitlines() if t.strip()] if used_file.exists() else []
    gen_list = [t.strip() for t in GENERATED_PREMISES_FILE.read_text(encoding="utf-8").splitlines() if t.strip()] if GENERATED_PREMISES_FILE.exists() else []
    recent_pool = used_list + gen_list
    used = set(used_list)
    for t in topics:
        if t not in used:
            return t
    if STYLE == "story":
        print("topics.txt is used up - inventing a new movie prompt")
        return new_premise(recent_pool)
    sys.exit("No unused topics left in topics.txt - add more.")


def generate(topic):
    prompt = f"""You write scripts for a channel about {NICHE}.
Topic: {topic}
Return ONLY a JSON object with these keys:
"title": max 90 characters, no hashtags,
"description": 2-3 sentences,
"tags": list of 5-8 strings,
"narration": 110-140 words, spoken style, strong hook in the first sentence, accurate facts only, no emojis,
"visuals": list of 5 short phrases (1-3 words each) naming the key subject of each part of the story."""
    return groq_chat(prompt, json_mode=True, max_tokens=1500)


# ---------------------------------------------------------------- voice
def make_voice(text, out):
    try:
        import asyncio, edge_tts
        asyncio.run(edge_tts.Communicate(text, VOICE).save(str(out)))
        if out.stat().st_size == 0:
            raise RuntimeError("empty audio")
    except Exception as e:
        print("edge-tts failed, falling back to gTTS:", e)
        from gtts import gTTS
        gTTS(text, lang="en", tld="com").save(str(out))


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)])
    return float(out)


# ---------------------------------------------------------------- ASS helpers
def find_font():
    if os.path.exists("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        return "DejaVu Sans"
    if os.path.exists("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        return "Liberation Sans"
    return "DejaVu Sans"


def hexcol(h):
    h = h.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def alpha_tag(a):
    return f"&H{a:02X}&"


def cs_time(cs):
    cs = max(0, int(round(cs)))
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    s, c = divmod(r, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def ass_header():
    font = find_font()
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Pop,{font},92,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,520,1\n"
        f"Style: Badge,{font},76,&H00FFFFFF,&H000000FF,&H40402010,&H00000000,-1,0,0,0,100,100,0,0,3,26,0,8,60,60,170,1\n"
        f"Style: Word,{font},118,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,9,3,2,60,60,250,1\n"
        f"Style: Title,{font},84,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,8,3,8,70,70,150,1\n"
        f"Style: Draw,{font},20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def ev(layer, c0, c1, style, text):
    return f"Dialogue: {layer},{cs_time(c0)},{cs_time(c1)},{style},,0,0,0,,{text}"


def draw_ev(layer, c0, c1, path, x, y, color, outline=None, bord=0, alpha=0, move=None, extra=""):
    pos = rf"\move({move})" if move else rf"\pos({x:.0f},{y:.0f})"
    tags = rf"\an7{pos}\p1\1c{color}\1a{alpha_tag(alpha)}\bord{bord}\shad0" + extra
    if outline:
        tags += rf"\3c{outline}\3a&H00&"
    return ev(layer, c0, c1, "Draw", "{" + tags + "}" + path + r"{\p0}")


def p_ell(rx, ry):
    rx, ry, k = max(rx, 1.0), max(ry, 1.0), 0.5523
    f = lambda v: f"{v:.1f}"
    return (f"m 0 {f(ry)} "
            f"b 0 {f(ry*(1-k))} {f(rx*(1-k))} 0 {f(rx)} 0 "
            f"{f(rx*(1+k))} 0 {f(2*rx)} {f(ry*(1-k))} {f(2*rx)} {f(ry)} "
            f"{f(2*rx)} {f(ry*(1+k))} {f(rx*(1+k))} {f(2*ry)} {f(rx)} {f(2*ry)} "
            f"{f(rx*(1-k))} {f(2*ry)} 0 {f(ry*(1+k))} 0 {f(ry)}")


def p_rect(w, h):
    return f"m 0 0 l {w:.0f} 0 {w:.0f} {h:.0f} 0 {h:.0f}"


def ell_ev(layer, c0, c1, cx, cy, rx, ry, color, **kw):
    rx, ry = max(rx, 1.0), max(ry, 1.0)
    return draw_ev(layer, c0, c1, p_ell(rx, ry), cx - rx, cy - ry, hexcol(color),
                   outline=hexcol(kw["outline"]) if kw.get("outline") else None,
                   bord=kw.get("bord", 0), alpha=kw.get("alpha", 0))


def caption_events(text, total):
    """Pop-in captions, 3 words at a time, timed evenly across the audio."""
    words = re.findall(r"\S+", text)
    chunks = [words[i:i + 3] for i in range(0, len(words), 3)]
    if not chunks:
        return []
    weights = [max(1, sum(len(w) for w in c)) for c in chunks]
    scale = total / max(1, sum(weights))
    lines, t = [], 0.0
    for c, w in zip(chunks, weights):
        dur = w * scale
        txt = " ".join(c).upper().replace("{", "(").replace("}", ")")
        lines.append(ev(20, t * 100, (t + dur) * 100, "Pop",
                        r"{\fscx70\fscy70\t(0,150,\fscx100\fscy100)}" + txt))
        t += dur
    return lines


# ---------------------------------------------------------------- cartoon animator
def loudness(audio, step_cs):
    """Loudness 0..1 for every step_cs/100 seconds of the voice track."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        capture_output=True, check=True).stdout
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    n = max(1, int(16000 * step_cs / 100))
    vals = []
    for i in range(0, len(a), n):
        seg = a[i:i + n]
        vals.append((sum(x * x for x in seg) / len(seg)) ** 0.5)
    if not vals:
        return [0.0]
    ref = sorted(vals)[int(len(vals) * 0.9)] or 1
    out, prev = [], 0.0
    for v in vals:
        x = min(1.0, v / ref)
        if x < 0.12:
            x = 0.0
        prev = 0.5 * prev + 0.5 * x
        out.append(prev)
    return out


def cartoon_events(total_cs, levels, step_cs, labels, seed):
    rnd = random.Random(seed)
    bgs = ["#1b2a49", "#3a1f5c", "#0f4c4a", "#5c1f3a", "#23472a", "#5a3b17"]
    bodies = [("#FFB703", "#B26B00"), ("#4CC9F0", "#1B7A99"), ("#80ED99", "#2F8F4E"),
              ("#FF70A6", "#B03C69"), ("#C77DFF", "#7A3FB0")]
    body_c, body_dark = bodies[seed % len(bodies)]
    k0 = (seed // 7) % len(bgs)
    events = []

    n = max(1, len(labels))
    scene_cs = total_cs / n
    for i in range(n):
        c0 = round(i * scene_cs)
        c1 = total_cs if i == n - 1 else round((i + 1) * scene_cs)
        end = c1 if i == n - 1 else min(total_cs, c1 + 40)
        fade = "" if i == 0 else r"\fad(350,0)"
        events.append(draw_ev(0, c0, end, p_rect(1080, 1920), 0, 0,
                              hexcol(bgs[(k0 + i) % len(bgs)]), extra=fade))
        label = labels[i].upper().replace("{", "(").replace("}", ")")
        events.append(ev(8, c0, c1, "Badge",
                         r"{\an8\pos(540,200)\fscx60\fscy60\t(0,220,\fscx100\fscy100)}" + label))

    for j in range(9):
        x = 60 + (j * 131) % 940
        r = 18 + (j * 17) % 46
        cyc = 600 + (j % 4) * 100
        drift = 40 if j % 2 else -40
        s = j * 90
        while s < total_cs:
            e = min(s + cyc, total_cs)
            events.append(draw_ev(1, s, e, p_ell(r, r), 0, 0, hexcol("#FFFFFF"), alpha=0xC8,
                                  move=f"{x - r},1980,{x - r + drift},{-2 * r - 40},0,{cyc * 10}"))
            s += cyc

    events.append(draw_ev(9, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#000000"), alpha=0x80))
    events.append(draw_ev(10, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#FFFFFF"),
                          extra=rf"\fscx0\t(0,{total_cs * 10},\fscx100)"))

    cx, cy, R = 540, 830, 280
    events.append(ell_ev(2, 0, total_cs, cx, cy + R + 55, 230, 34, "#000000", alpha=0x90))
    blinks, t = [], rnd.uniform(1.0, 2.5)
    while t < total_cs / 100:
        blinks.append(t)
        t += rnd.uniform(2.2, 4.5)

    for i, lv in enumerate(levels):
        c0 = i * step_cs
        if c0 >= total_cs:
            break
        c1 = min(c0 + step_cs, total_cs)
        sec = c0 / 100
        bx, by = cx, cy + 9 * math.sin(sec * 6.9) - 16 * lv
        rx, ry = R * (1 + 0.03 * lv), R * (1 - 0.025 * lv)

        sway = 22 * math.sin(sec * 4.3)
        ax0, ay0 = bx, by - ry + 15
        ax1, ay1 = bx + sway, by - ry - 125
        pts = [(ax0 - 9, ay0), (ax0 + 9, ay0), (ax1 + 6, ay1), (ax1 - 6, ay1)]
        mx, my = min(p[0] for p in pts), min(p[1] for p in pts)
        stem = "m " + " l ".join(f"{p[0] - mx:.1f} {p[1] - my:.1f}" for p in pts)
        events.append(draw_ev(3, c0, c1, stem, mx, my, hexcol(body_dark)))
        events.append(ell_ev(4, c0, c1, ax1, ay1 - 24, 34, 34, "#FF4D6D", outline="#8F1D3A", bord=6))

        events.append(ell_ev(5, c0, c1, bx, by, rx, ry, body_c, outline=body_dark, bord=10))
        for sg in (-1, 1):
            events.append(ell_ev(6, c0, c1, bx + sg * 170, by + 75, 46, 28, "#FF5C7A", alpha=0x60))

        blink = 0.08 if any(b <= sec < b + 0.18 for b in blinks) else 1.0
        for sg in (-1, 1):
            ex, ey = bx + sg * 108, by - 60
            events.append(ell_ev(7, c0, c1, ex, ey, 64, 76 * blink, "#FFFFFF", outline="#222244", bord=5))
            if blink > 0.5:
                px, py = 14 * math.sin(sec * 0.9), 6 * math.sin(sec * 1.3)
                events.append(ell_ev(8, c0, c1, ex + px, ey + py, 30, 34, "#1A1A2E"))
                events.append(ell_ev(9, c0, c1, ex + px + 10, ey + py - 12, 9, 9, "#FFFFFF"))

        mrx, mry = 80 + 22 * lv, 9 + 80 * lv
        events.append(ell_ev(7, c0, c1, bx, by + 105, mrx, mry, "#4A1220", outline="#2B0A12", bord=6))
        if lv > 0.4:
            events.append(ell_ev(8, c0, c1, bx, by + 105 + mry * 0.5, mrx * 0.55, mry * 0.38, "#FF6B81"))
    return events


def build_cartoon(visuals, audio, out, narration, topic):
    WORK.mkdir(exist_ok=True)
    total = duration(audio) + 0.5
    total_cs = int(round(total * 100))
    step_cs = 10
    levels = loudness(audio, step_cs)
    levels += [0.0] * max(0, total_cs // step_cs + 1 - len(levels))
    seed = int(hashlib.md5(topic.encode()).hexdigest()[:8], 16)
    labels = [v.strip() for v in visuals if isinstance(v, str) and v.strip()][:6] or [topic]
    lines = cartoon_events(total_cs, levels, step_cs, labels, seed) + caption_events(narration, total)
    (WORK / "captions.ass").write_text(ass_header() + "\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", f"color=c=black:s=1080x1920:r=30:d={total:.2f}",
         "-i", str(audio), "-vf", "ass=captions.ass",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True, cwd=str(WORK))


# ---------------------------------------------------------------- stock footage mode
def fetch_clip(query, dest, used_ids):
    import requests
    r = requests.get(
        "https://pixabay.com/api/videos/",
        params={"key": os.environ["PIXABAY_API_KEY"], "q": query, "per_page": 20, "safesearch": "true"},
        timeout=60,
    )
    r.raise_for_status()
    for v in r.json().get("hits", []):
        if v["id"] in used_ids:
            continue
        vids = v.get("videos", {})
        pick = None
        for size in ("medium", "large", "small", "tiny"):
            if vids.get(size, {}).get("url"):
                pick = vids[size]["url"]
                break
        if not pick:
            continue
        data = requests.get(pick, timeout=180)
        data.raise_for_status()
        dest.write_bytes(data.content)
        used_ids.add(v["id"])
        return True
    return False


def build_footage(visuals, audio, out, narration):
    WORK.mkdir(exist_ok=True)
    total = duration(audio) + 0.5
    clips, used = [], set()
    for i, q in enumerate(visuals):
        p = WORK / f"raw{i}.mp4"
        if fetch_clip(q, p, used):
            clips.append(p)
    if not clips:
        raise RuntimeError("No stock footage found for any search phrase")
    seg = total / len(clips)
    segs = []
    for i, c in enumerate(clips):
        s = WORK / f"seg{i}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(c),
             "-t", f"{seg:.2f}",
             "-vf", ("scale=1296:2304:force_original_aspect_ratio=increase,crop=1296:2304,fps=30,setsar=1,"
                     "zoompan=z='min(1.0+0.0006*on,1.2)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                     ":d=1:s=1080x1920:fps=30"),
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-pix_fmt", "yuv420p", str(s)], check=True)
        segs.append(s)
    lst = WORK / "list.txt"
    lst.write_text("".join(f"file '{s.resolve()}'\n" for s in segs))
    (WORK / "captions.ass").write_text(
        ass_header() + "\n".join(caption_events(narration, total)) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-i", str(audio), "-vf", "ass=captions.ass",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True, cwd=str(WORK))


def build_video(visuals, audio, out, narration="", topic=""):
    if STYLE == "cartoon":
        build_cartoon(visuals, audio, out, narration, topic)
    else:
        build_footage(visuals, audio, out, narration)


# ---------------------------------------------------------------- story mode: people moving around
VOICE_MAP = {
    "m1": "en-US-GuyNeural",
    "m2": "en-US-ChristopherNeural",
    "f1": "en-US-JennyNeural",
    "f2": "en-US-AriaNeural",
}
GTTS_TLD = {"m1": "com", "m2": "com", "f1": "com", "f2": "com"}
SETTINGS = ["park", "forest", "street", "room", "space", "beach", "school", "night"]
ACTIONS = ("idle", "wave", "jump", "shake", "point", "walk")
HAIR_STYLES = ("short", "long", "cap")
HEXRE = re.compile(r"^#[0-9a-fA-F]{6}$")
SKINS = ["#F5CBA7", "#E0AC69", "#C68642", "#8D5524", "#F8D9C4"]
SHIRTS = ["#E63946", "#457B9D", "#2A9D8F", "#F4A261", "#8E44AD", "#F1C40F"]
PANTS = ["#264653", "#3A3A5C", "#5C4033", "#1D3557", "#444444"]
HAIRS = ["#2B1B12", "#6B3E26", "#E8C547", "#1A1A1A", "#B5532E", "#C7C7D1"]
WORD_COLORS = ["#FFFFFF", "#FFE600", "#66E0FF"]
GROUND = 1400
LINE = "#1B1B2F"


def clean_story(data):
    chars = []
    for i, c in enumerate((data.get("characters") or [])[:3]):
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or f"Pal{i + 1}").strip()[:12] or f"Pal{i + 1}"

        def col(key, pool):
            v = c.get(key)
            return v if isinstance(v, str) and HEXRE.match(v) else pool[(i * 2 + len(name)) % len(pool)]

        voice = c.get("voice") if c.get("voice") in VOICE_MAP else list(VOICE_MAP)[i % 4]
        style = c.get("hair_style") if c.get("hair_style") in HAIR_STYLES else HAIR_STYLES[i % 3]
        chars.append({"name": name, "voice": voice, "skin": col("skin", SKINS), "shirt": col("shirt", SHIRTS),
                      "pants": col("pants", PANTS), "hair": col("hair", HAIRS), "hair_style": style})
    while len(chars) < 2:
        chars.append({"name": f"Pal{len(chars) + 1}", "voice": list(VOICE_MAP)[len(chars) % 4],
                      "skin": SKINS[len(chars)], "shirt": SHIRTS[len(chars)], "pants": PANTS[len(chars)],
                      "hair": HAIRS[len(chars)], "hair_style": HAIR_STYLES[len(chars) % 3]})
    used = set()
    for ch in chars:
        if ch["voice"] in used:
            ch["voice"] = next(v for v in VOICE_MAP if v not in used)
        used.add(ch["voice"])
    by_name = {c["name"].lower(): i for i, c in enumerate(chars)}
    scenes = []
    for si, sc in enumerate((data.get("scenes") or [])[:6]):
        if not isinstance(sc, dict):
            continue
        setting = sc.get("setting") if sc.get("setting") in SETTINGS else SETTINGS[si % len(SETTINGS)]
        lines = []
        for ln in (sc.get("lines") or [])[:8]:
            if not isinstance(ln, dict):
                continue
            text = " ".join(str(ln.get("text") or "").split()[:26])
            if not text:
                continue
            who = by_name.get(str(ln.get("who") or "").strip().lower(), len(lines) % len(chars))
            action = ln.get("action") if ln.get("action") in ACTIONS else "idle"
            lines.append({"who": who, "text": text, "action": action})
        if lines:
            scenes.append({"setting": setting, "lines": lines})
    if not scenes:
        raise ValueError("story has no scenes")
    return chars, scenes


def generate_story(premise):
    system_prompt = "You output valid JSON only. Put your entire JSON response directly in the message content."
    prompt = (
        "You write engaging, viral, funny TikTok-style storybook animated stories (" + GENRE + ").\n"
        "Story prompt: " + premise + "\n"
        "Rules: 2 or 3 original characters, no brand names, no celebrities, no copyrighted characters, "
        "nothing violent, scary or adult. Use punchy, expressive American English storybook dialogue.\n"
        "Return ONLY a JSON object with these keys:\n"
        "\"title\": max 80 characters, no hashtags,\n"
        "\"description\": 2-3 sentences,\n"
        "\"tags\": list of 5-8 strings,\n"
        "\"characters\": list of 2-3 objects with keys name (short first name), voice (one of m1, m2, f1, f2, "
        "different for each character), skin, shirt, pants, hair (all hex colors like #AABBCC), "
        "hair_style (one of short, long, cap),\n"
        "\"scenes\": list of 5 objects with keys setting (one of " + ", ".join(SETTINGS) + ") and lines "
        "(4 objects with keys who (a character name), text (what they say in funny storybook style, 10-15 words), "
        "action (one of idle, wave, jump, shake, point, walk)).\n"
        "Total spoken words across all scenes must be between 210 and 250. "
        "Hook viewers immediately in scene one, escalate a silly mix-up across scenes, and land a funny twist ending."
    )
    last = None
    for attempt in range(3):
        try:
            data = groq_chat(prompt, json_mode=True, max_tokens=4096, system_prompt=system_prompt)
            chars, scenes = clean_story(data)
            tags = [str(t) for t in (data.get("tags") or [])][:8] or ["tiktokstory", "storybook", "funny"]
            return {"title": str(data.get("title") or premise)[:90],
                    "description": str(data.get("description") or premise),
                    "tags": tags, "characters": chars, "scenes": scenes}
        except Exception as e:
            last = e
            print("story attempt", attempt + 1, "failed:", e)
    raise RuntimeError(f"Could not get a valid story: {last}")


def tts_line(text, voice_key, out_mp3):
    try:
        import asyncio, edge_tts
        asyncio.run(edge_tts.Communicate(text, VOICE_MAP[voice_key]).save(str(out_mp3)))
        if out_mp3.stat().st_size == 0:
            raise RuntimeError("empty audio")
    except Exception as e:
        print("edge-tts failed, falling back to gTTS:", e)
        from gtts import gTTS
        gTTS(text, lang="en", tld=GTTS_TLD[voice_key]).save(str(out_mp3))


def build_story_audio(chars, scenes, out_wav):
    WORK.mkdir(exist_ok=True)
    sil = {}

    def sil_file(secs):
        key = f"{secs:.2f}"
        if key not in sil:
            p = WORK / f"sil_{key}.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                            "-t", key, "-c:a", "pcm_s16le", str(p)], check=True)
            sil[key] = p
        return sil[key]

    parts, t = [], 0.0
    for si, sc in enumerate(scenes):
        lead = 0.9 if si == 0 else 0.8
        sc["start"] = t
        parts.append(sil_file(lead))
        t += lead
        for li, ln in enumerate(sc["lines"]):
            mp3, wav = WORK / f"l{si}_{li}.mp3", WORK / f"l{si}_{li}.wav"
            tts_line(ln["text"], chars[ln["who"]]["voice"], mp3)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", "24000", "-ac", "1",
                            "-c:a", "pcm_s16le", str(wav)], check=True)
            d = duration(wav)
            ln["start"], ln["end"] = t, t + d
            parts.append(wav)
            t += d
            parts.append(sil_file(0.25))
            t += 0.25
    parts.append(sil_file(0.6))
    t += 0.6
    lst = WORK / "parts.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(out_wav)], check=True)
    for si, sc in enumerate(scenes):
        sc["end"] = scenes[si + 1]["start"] if si + 1 < len(scenes) else t


def p_rrect(w, h, r):
    r = max(1.0, min(r, w / 2, h / 2))
    k = 0.5523 * r
    f = lambda v: f"{v:.1f}"
    return (f"m {f(r)} 0 l {f(w - r)} 0 b {f(w - r + k)} 0 {f(w)} {f(r - k)} {f(w)} {f(r)} "
            f"l {f(w)} {f(h - r)} b {f(w)} {f(h - r + k)} {f(w - r + k)} {f(h)} {f(w - r)} {f(h)} "
            f"l {f(r)} {f(h)} b {f(r - k)} {f(h)} 0 {f(h - r + k)} 0 {f(h - r)} "
            f"l 0 {f(r)} b 0 {f(r - k)} {f(r - k)} 0 {f(r)} 0")


def rrect_ev(layer, c0, c1, x, y, w, h, r, color, outline=None, bord=0, alpha=0):
    return draw_ev(layer, c0, c1, p_rrect(w, h, r), x, y, hexcol(color),
                   outline=hexcol(outline) if outline else None, bord=bord, alpha=alpha)


def limb_pts(jx, jy, ang, length, width):
    a = math.radians(ang)
    dx, dy = math.sin(a), math.cos(a)
    px, py = dy, -dx
    hw = width / 2
    pts = [(jx + px * hw, jy + py * hw), (jx - px * hw, jy - py * hw),
           (jx - px * hw + dx * length, jy - py * hw + dy * length),
           (jx + px * hw + dx * length, jy + py * hw + dy * length)]
    return pts, (jx + dx * length, jy + dy * length)


def poly_ev(layer, c0, c1, pts, color, outline=None, bord=0, alpha=0):
    mx, my = min(p[0] for p in pts), min(p[1] for p in pts)
    path = "m " + " l ".join(f"{p[0] - mx:.1f} {p[1] - my:.1f}" for p in pts)
    return draw_ev(layer, c0, c1, path, mx, my, hexcol(color),
                   outline=hexcol(outline) if outline else None, bord=bord, alpha=alpha)


def bg_events(setting, c0, c1, rnd):
    E, G, dur = [], GROUND, c1 - c0

    def R(l, x0, y0, x1, y1, col, a=0):
        E.append(draw_ev(l, c0, c1, p_rect(x1 - x0, y1 - y0), x0, y0, hexcol(col), alpha=a))

    def O(l, cx, cy, rx, ry, col, a=0):
        E.append(ell_ev(l, c0, c1, cx, cy, rx, ry, col, alpha=a))

    def cloud(x, y, sc, dx):
        for ox, oy, r in ((-50, 8, 46), (0, -10, 58), (55, 8, 44)):
            rx, ry = r * sc, r * 0.62 * sc
            sx, sy = x + ox * sc - rx, y + oy * sc - ry
            E.append(draw_ev(2, c0, c1, p_ell(rx, ry), 0, 0, hexcol("#FFFFFF"), alpha=0x20,
                             move=f"{sx:.0f},{sy:.0f},{sx + dx:.0f},{sy:.0f},0,{dur * 10}"))

    def stars(n, ymax):
        for _ in range(n):
            O(1, rnd.randint(20, 1060), rnd.randint(20, ymax), rnd.choice((2, 3, 4)), rnd.choice((2, 3, 4)), "#FFFFFF",
              a=rnd.choice((0, 0x40, 0x80)))

    if setting in ("park", "forest"):
        forest = setting == "forest"
        R(0, 0, 0, 1080, 520, "#5DB8E8" if forest else "#6EC6FF")
        R(0, 0, 520, 1080, 960, "#8AD0F0" if forest else "#9AD8FF")
        R(0, 0, 960, 1080, G, "#BFE8F5" if forest else "#C9ECFF")
        O(1, 860, 300, 130, 130, "#FFF3B0", a=0xA0)
        O(1, 860, 300, 90, 90, "#FFE066")
        cloud(220, 260, 1.2, 120)
        cloud(720, 430, 0.9, -90)
        O(1, 240, G + 40, 560, 300, "#4E9F5A" if forest else "#62BB62")
        O(1, 880, G + 60, 520, 260, "#3E8A4A" if forest else "#4FA64F")
        xs = (60, 190, 880, 1010, 560) if forest else (80, 980)
        for x in xs:
            R(2, x - 20, G - 270, x + 20, G - 30, "#7B4B2A")
            O(2, x, G - 330, 120, 135, "#1F6F3A" if forest else "#2F8F43")
            O(2, x - 55, G - 275, 80, 80, "#2A8545" if forest else "#3AA64F")
        R(3, 0, G, 1080, 1920, "#3F9E45" if not forest else "#2F7F3A")
        for _ in range(14):
            O(4, rnd.randint(30, 1050), rnd.randint(G + 30, 1880), 10, 10,
              rnd.choice(("#FFFFFF", "#FFD6E0", "#FFF3B0")))
    elif setting == "street":
        R(0, 0, 0, 1080, 560, "#FF9A76")
        R(0, 0, 560, 1080, 1000, "#FFC09F")
        R(0, 0, 1000, 1080, G, "#FFE0C7")
        O(1, 220, 780, 90, 90, "#FFE9B0")
        x = -20
        while x < 1080:
            w, h = rnd.randint(150, 240), rnd.randint(520, 940)
            col = rnd.choice(("#4A4E69", "#5C5F7A", "#6D597A", "#3D405B", "#7A6C8F"))
            R(1, x, G - h, x + w, G, col)
            for wy in range(G - h + 40, G - 80, 90):
                for wx in range(x + 24, x + w - 40, 56):
                    R(2, wx, wy, wx + 30, wy + 46, rnd.choice(("#FFE08A", "#FFE08A", "#2B2D42")))
            x += w + rnd.randint(4, 14)
        R(3, 0, G, 1080, G + 60, "#9AA0AA")
        R(3, 0, G + 60, 1080, 1920, "#50555F")
        for x in range(0, 1080, 220):
            R(4, x, 1720, x + 120, 1736, "#FFE066")
    elif setting == "room":
        R(0, 0, 0, 1080, G, "#F3D9B1")
        R(1, 0, G - 40, 1080, G, "#7A4E2D")
        R(3, 0, G, 1080, 1920, "#A9744A")
        for x in range(0, 1080, 180):
            R(4, x, G, x + 4, 1920, "#8C5E3A")
        R(1, 700, 420, 980, 800, "#9AD8FF")
        R(2, 835, 420, 845, 800, "#FFFFFF")
        R(2, 700, 605, 980, 615, "#FFFFFF")
        R(2, 690, 410, 990, 424, "#8C6A4F")
        R(1, 110, 400, 330, 640, "#8C6A4F")
        R(2, 126, 416, 314, 624, "#F6E7C1")
        O(3, 220, 545, 50, 50, "#E76F51")
        R(2, 190, 760, 200, G - 60, "#6B4F3A")
        O(2, 195, 740, 70, 50, "#FFE08A")
    elif setting == "space":
        R(0, 0, 0, 1080, 1920, "#090A2A")
        stars(60, 1300)
        O(1, 800, 380, 260, 60, "#F2CC8F", a=0x90)
        O(1, 800, 380, 170, 170, "#E07A5F")
        O(1, 760, 340, 60, 40, "#EE9B83", a=0x60)
        R(3, 0, G, 1080, 1920, "#8E8E9F")
        O(3, 540, G, 900, 70, "#8E8E9F")
        for x in (150, 520, 900):
            O(4, x, G + 90 + rnd.randint(0, 200), 95, 26, "#797989")
    elif setting == "beach":
        R(0, 0, 0, 1080, 700, "#7FD4FF")
        R(0, 0, 700, 1080, 900, "#A9E5FF")
        O(1, 200, 330, 110, 110, "#FFF3B0", a=0xA0)
        O(1, 200, 330, 80, 80, "#FFE066")
        cloud(700, 300, 1.1, -110)
        R(1, 0, 900, 1080, G - 40, "#2AA5D6")
        for _ in range(8):
            O(2, rnd.randint(40, 1040), rnd.randint(930, G - 80), 120, 14, "#FFFFFF", a=0x80)
        R(3, 0, G - 40, 1080, 1920, "#F2D98C")
        R(2, 880, G - 520, 910, G - 30, "#8B5A2B")
        for ox, oy in ((-90, -40), (90, -40), (0, -80), (-50, 10), (60, 10)):
            O(2, 895 + ox, G - 540 + oy, 90, 34, "#2E9E4B")
    elif setting == "school":
        R(0, 0, 0, 1080, G, "#DCEBF7")
        R(3, 0, G, 1080, 1920, "#9AA7B5")
        R(1, 170, 290, 910, 650, "#8C6A4F")
        R(2, 190, 310, 890, 630, "#F9F9F9")
        for i, col in enumerate(("#E63946", "#457B9D", "#2A9D8F", "#F4A261")):
            R(3, 240, 360 + i * 60, 560 + (i % 2) * 220, 372 + i * 60, col)
        O(1, 540, 170, 70, 70, "#FFFFFF")
        R(2, 536, 120, 544, 175, "#222222")
        R(2, 540, 170, 590, 178, "#222222")
        for x in range(0, 1080, 150):
            R(1, x + 6, 720, x + 140, G - 20, "#6C8EAD")
            R(2, x + 20, 760, x + 126, 790, "#4A6C8C")
    else:  # night
        R(0, 0, 0, 1080, 900, "#0D1B3D")
        R(0, 0, 900, 1080, G, "#1C2F5A")
        stars(55, 800)
        O(1, 820, 300, 110, 110, "#FFF6C9", a=0x70)
        O(1, 820, 300, 78, 78, "#FFF6C9")
        x = -10
        while x < 1080:
            w, h = rnd.randint(170, 260), rnd.randint(300, 520)
            R(1, x, G - h, x + w, G, "#101A33")
            for wy in range(G - h + 40, G - 70, 90):
                for wx in range(x + 28, x + w - 40, 64):
                    R(2, wx, wy, wx + 32, wy + 44, rnd.choice(("#FFD166", "#101A33", "#FFD166")))
            x += w + rnd.randint(6, 30)
        R(3, 0, G, 1080, 1920, "#1F3B2D")
    return E


def make_pose(t, tt, ln, k, speaking, walking, lv, partner_dir):
    """t: seconds in scene, tt: seconds into the current line."""
    p = {"dy": 3 * math.sin(t * 2.6 + k), "dx": 0.0, "al": -14 + 3 * math.sin(t * 1.7 + k),
         "ar": 14 - 3 * math.sin(t * 1.9 + k), "ll": 0.0, "lr": 0.0, "wide": False}
    if walking:
        ph = t * 2 * math.pi * 1.9 + k
        p["ll"], p["lr"] = 24 * math.sin(ph), -24 * math.sin(ph)
        p["al"], p["ar"] = -14 - 16 * math.sin(ph), 14 - 16 * math.sin(ph)
        p["dy"] += -10 * abs(math.sin(ph))
    if speaking:
        act = ln["action"]
        p["ar"] = 14 + 38 * lv
        if act == "wave":
            p["ar"] = 150 + 24 * math.sin(tt * 2 * math.pi * 3.2)
        elif act == "jump":
            p["dy"] += -105 * abs(math.sin(math.pi * tt * 1.5))
            p["al"], p["ar"] = -(138 + 14 * math.sin(tt * 9)), 138 + 14 * math.sin(tt * 9 + 1)
        elif act == "shake":
            p["dx"] = 9 * math.sin(tt * 2 * math.pi * 7)
            p["al"], p["ar"] = -62, 62
            p["wide"] = True
        elif act == "point":
            if partner_dir > 0:
                p["ar"] = 92 + 4 * math.sin(tt * 5)
            else:
                p["al"] = -(92 + 4 * math.sin(tt * 5))
    return p


def char_events(c0, c1, k, ch, x, s, pose, lv, gaze, blink):
    L, E = 10 + 10 * k, []
    leg_len, leg_w = 170 * s, 58 * s
    tw, th, head = 156 * s, 190 * s, 140 * s
    arm_len, arm_w, hand = 150 * s, 46 * s, 32 * s
    x += pose["dx"]
    dy = pose["dy"]
    gy = GROUND + dy
    hip_y = gy - leg_len
    top = hip_y - th
    air = max(0.0, -dy)
    E.append(ell_ev(6, c0, c1, x, GROUND + 6, max(20.0, (92 - air * 0.3) * s), 14 * s, "#000000", alpha=0x90))
    for sg, ang in ((-1, pose["ll"]), (1, pose["lr"])):
        pts, _ = limb_pts(x + sg * 40 * s, hip_y - 6 * s, ang, leg_len + 6 * s, leg_w)
        E.append(poly_ev(L, c0, c1, pts, ch["pants"], LINE, 4))
    E.append(rrect_ev(L + 1, c0, c1, x - tw / 2, top, tw, th, 26 * s, ch["shirt"], LINE, 4))
    for sg, ang in ((-1, pose["al"]), (1, pose["ar"])):
        pts, end = limb_pts(x + sg * (tw / 2 - 8 * s), top + 26 * s, ang, arm_len, arm_w)
        E.append(poly_ev(L + 2, c0, c1, pts, ch["shirt"], LINE, 4))
        E.append(rrect_ev(L + 3, c0, c1, end[0] - hand / 2, end[1] - hand / 2, hand, hand, 10 * s, ch["skin"], LINE, 3))
    head_top = top - 6 * s - head
    E.append(rrect_ev(L + 4, c0, c1, x - head / 2, head_top, head, head, 30 * s, ch["skin"], LINE, 4))
    hs = ch["hair_style"]
    hw = head + 12 * s
    if hs == "cap":
        E.append(rrect_ev(L + 5, c0, c1, x - hw / 2, head_top - 12 * s, hw, head * 0.36, 20 * s, ch["hair"], LINE, 4))
        E.append(rrect_ev(L + 5, c0, c1, x - head * 0.2, head_top + head * 0.26, head * 0.8, 14 * s, 6 * s, ch["hair"], LINE, 3))
    else:
        E.append(rrect_ev(L + 5, c0, c1, x - hw / 2, head_top - 12 * s, hw, head * 0.36, 20 * s, ch["hair"], LINE, 4))
        if hs == "long":
            for sg in (-1, 1):
                E.append(rrect_ev(L + 3, c0, c1, x + sg * (head / 2 - 4 * s) - 16 * s, head_top + 6 * s, 32 * s, 125 * s,
                                  14 * s, ch["hair"], LINE, 3))
    ey = head_top + head * 0.47
    for sg in (-1, 1):
        E.append(ell_ev(L + 6, c0, c1, x + sg * 33 * s + gaze * 4 * s, ey, 10 * s, max(1.5, 14 * s * blink), "#1A1A2E"))
    my = head_top + head * 0.79
    if pose["wide"]:
        lv = max(lv, 0.8)
    if lv > 0.08:
        E.append(ell_ev(L + 6, c0, c1, x, my, 20 * s * (1 + 0.2 * lv), (5 + 26 * lv) * s, "#5A1020",
                        outline="#2B0A12", bord=3))
    else:
        E.append(ell_ev(L + 6, c0, c1, x, my, 18 * s, 4 * s, "#5A1020"))
    return E


def ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def plan_motion(chars, scenes):
    n = len(chars)
    slots = {2: [330, 750], 3: [230, 540, 850]}[n]
    plans = []
    for sc in scenes:
        s0 = int(round(sc["start"] * 100))
        segs, last = {}, {}
        for k in range(n):
            segs[k] = [(s0, s0 + 80, -230 if k % 2 == 0 else 1310, slots[k])]
            last[k] = slots[k]
        for ln in sc["lines"]:
            if ln["action"] != "walk":
                continue
            k = ln["who"]
            a = int(round(ln["start"] * 100))
            b = min(int(round(ln["end"] * 100)), a + 100)
            others = [last[j] for j in range(n) if j != k]
            nearest = min(others, key=lambda v: abs(v - last[k]))
            sign = 1 if nearest > last[k] else -1
            tx = last[k]
            for direction in (sign, -sign):
                for dist in (130, 100, 70):
                    cand = max(150, min(930, last[k] + direction * dist))
                    if abs(cand - last[k]) >= 50 and all(abs(cand - o) >= 190 for o in others):
                        tx = cand
                        break
                if tx != last[k]:
                    break
            segs[k].append((a, b, last[k], tx))
            last[k] = tx
        plans.append(segs)
    return plans


def xpos(segs, cs):
    x, walking = segs[0][2], False
    for a, b, x0, x1 in segs:
        if cs >= b:
            x = x1
        elif cs >= a:
            return x0 + (x1 - x0) * ease((cs - a) / max(1, b - a)), True
        else:
            return x0, False
    return x, walking


def active_line(sc, t):
    for ln in sc["lines"]:
        if ln["start"] <= t < ln["end"]:
            return ln
    return None


def build_story(story, out):
    WORK.mkdir(exist_ok=True)
    chars, scenes = story["characters"], story["scenes"]
    voice = WORK / "voice.wav"
    build_story_audio(chars, scenes, voice)
    total = duration(voice)
    total_cs = int(round(total * 100))
    step = 10
    levels = loudness(voice, step)
    levels += [0.0] * max(0, total_cs // step + 2 - len(levels))
    seed = int(hashlib.md5(story["title"].encode()).hexdigest()[:8], 16)
    n = len(chars)
    s = 1.2 if n <= 2 else 1.0
    plans = plan_motion(chars, scenes)
    events = []
    for si, sc in enumerate(scenes):
        c_a = int(round(sc["start"] * 100))
        c_b = total_cs if si == len(scenes) - 1 else int(round(scenes[si + 1]["start"] * 100))
        events += bg_events(sc["setting"], c_a, c_b, random.Random(seed + si))
        if si > 0:
            events.append(draw_ev(60, c_a, c_a + 45, p_rect(1080, 1920), 0, 0, hexcol("#000000"), extra=r"\fad(0,400)"))
        for k, ch in enumerate(chars):
            rnd = random.Random(seed + 100 * si + k)
            blinks, bt = [], rnd.uniform(1.0, 3.0)
            while bt < (c_b - c_a) / 100 + 1:
                blinks.append(bt)
                bt += rnd.uniform(2.0, 4.2)
            i = c_a // step
            while i * step < c_b:
                c0 = i * step
                x, walking = xpos(plans[si][k], c0)
                ln = active_line(sc, c0 / 100)
                speaking = ln is not None and ln["who"] == k
                span = 1
                if not (speaking or walking) and i % 2 == 0 and c0 + 2 * step <= c_b:
                    _, w2 = xpos(plans[si][k], c0 + step)
                    ln2 = active_line(sc, (c0 + step) / 100)
                    if not w2 and not (ln2 is not None and ln2["who"] == k):
                        span = 2
                c1 = min(c0 + span * step, c_b)
                if c1 <= c0:
                    break
                rel = (c0 - c_a) / 100
                partner = ln["who"] if (ln is not None and ln["who"] != k) else (k + 1) % n
                px, _ = xpos(plans[si][partner], c0)
                gaze = 1 if px > x else -1
                tt = (c0 / 100 - ln["start"]) if ln is not None else 0.0
                lv = levels[i] if speaking else 0.0
                pose = make_pose(rel, tt, ln, k, speaking, walking, lv, gaze)
                blink = 0.1 if any(b <= rel < b + 0.16 for b in blinks) else 1.0
                events += char_events(c0, c1, k, ch, x, s, pose, lv, gaze, blink)
                i += span

    for sc in scenes:
        for ln in sc["lines"]:
            groups, cur = [], []
            for w in ln["text"].split():
                cur.append(w)
                if sum(len(x) for x in cur) >= 7 or len(cur) == 2:
                    groups.append(cur)
                    cur = []
            if cur:
                groups.append(cur)
            if not groups:
                continue
            weights = [max(1, sum(len(w) + 1 for w in g)) for g in groups]
            scale = (ln["end"] - ln["start"]) / max(1, sum(weights))
            t = ln["start"]
            col = hexcol(WORD_COLORS[ln["who"] % 3])
            for g, w in zip(groups, weights):
                d = w * scale
                txt = " ".join(g).upper().replace("{", "(").replace("}", ")")
                events.append(ev(50, t * 100, (t + d) * 100, "Word",
                                 rf"{{\1c{col}\fscx70\fscy70\t(0,120,\fscx100\fscy100)}}{txt}"))
                t += d
    title = story["title"].upper().replace("{", "(").replace("}", ")")
    events.append(ev(58, 0, 260, "Title", r"{\fscx70\fscy70\t(0,200,\fscx100\fscy100)\fad(0,300)}" + title))
    events.append(draw_ev(55, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#000000"), alpha=0x80))
    events.append(draw_ev(56, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#FFFFFF"),
                          extra=rf"\fscx0\t(0,{total_cs * 10},\fscx100)"))
    (WORK / "captions.ass").write_text(ass_header() + "\n".join(events) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=black:s=1080x1920:r=30:d={total:.2f}",
         "-i", str(voice), "-vf", "ass=captions.ass", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True, cwd=str(WORK))


# ---------------------------------------------------------------- upload + main
def fetch_trending_hashtags(region_code=YT_REGION, limit=TRENDING_HASHTAG_COUNT):
    """Return top trending #hashtags from YouTube's mostPopular chart, with a fallback."""
    fallback = ["#FunnyStory", "#Storytime", "#PlotTwist", "#Relatable"]
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials(
            None,
            refresh_token=os.environ["YT_REFRESH_TOKEN"],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ["YT_CLIENT_ID"],
            client_secret=os.environ["YT_CLIENT_SECRET"],
            scopes=["https://www.googleapis.com/auth/youtube.upload"],
        )
        yt = build("youtube", "v3", credentials=creds)
        resp = yt.videos().list(
            part="snippet",
            chart="mostPopular",
            regionCode=region_code,
            maxResults=25,
        ).execute()

        counts = Counter()
        for item in resp.get("items", []):
            snip = item.get("snippet") or {}
            blob = f"{snip.get('title', '')}\n{snip.get('description', '')}"
            for raw_tag in re.findall(r"#([A-Za-z0-9_]{2,40})", blob):
                tag_low = raw_tag.lower()
                if tag_low in {"shorts", "short", "fyp", "foryou", "foryoupage", "viral"}:
                    continue
                counts[tag_low] += 1

        trending = [f"#{t}" for t, _ in counts.most_common(limit)]
        return trending or fallback
    except Exception as e:
        print("Trending hashtag lookup failed, using fallback:", e)
        return fallback


def upload(video, meta):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    yt = build("youtube", "v3", credentials=creds)

    trending_tags = fetch_trending_hashtags()
    hashtag_line = " ".join(["#Shorts"] + trending_tags)
    credit = "\nFootage: Pixabay" if STYLE == "footage" else ""

    merged_tags = list(dict.fromkeys(
        [str(t).lstrip("#").strip() for t in (meta.get("tags") or []) if str(t).strip()]
        + [t.lstrip("#") for t in trending_tags]
        + ["Shorts"]
    ))[:15]

    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": f"{meta['description']}\n\n{hashtag_line}{credit}",
            "tags": merged_tags,
            "categoryId": YT_CATEGORY_ID,
        },
        "status": {
            "privacyStatus": PRIVACY,
            "selfDeclaredMadeForKids": MADE_FOR_KIDS,
            "containsSyntheticMedia": AI_DISCLOSURE,
        },
    }
    try:
        req = yt.videos().insert(
            part="snippet,status", body=body,
            media_body=MediaFileUpload(str(video), chunksize=-1, resumable=True))
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        print("Uploaded video id:", resp["id"], "| privacy:", PRIVACY, "| tags:", hashtag_line)
    except HttpError as e:
        details = getattr(e, "error_details", None) or e.content
        print(f"YouTube upload HttpError ({e.resp.status}): {details}")
        raise


def main():
    topic = pick_topic()
    print("Topic:", topic)
    WORK.mkdir(exist_ok=True)
    video = WORK / "final.mp4"
    if STYLE == "story":
        meta = generate_story(topic)
        print("Title:", meta["title"])
        build_story(meta, video)
    else:
        meta = generate(topic)
        print("Title:", meta["title"])
        audio = WORK / "voice.mp3"
        make_voice(meta["narration"], audio)
        build_video(meta["visuals"], audio, video, meta["narration"], topic)
    if DRY_RUN:
        print("Dry run: video saved to", video, "(not uploaded, topic not marked used)")
        return
    upload(video, meta)
    with open(ROOT / "used.txt", "a", encoding="utf-8") as f:
        f.write(topic + "\n")


if __name__ == "__main__":
    main()
