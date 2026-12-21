"""Daily YouTube Shorts pipeline: topic -> script (Groq) -> voice -> animated video -> upload."""
import array, hashlib, json, math, os, pathlib, random, re, subprocess, sys

NICHE = "surprising science facts"      # <-- change to your niche
STYLE = "cartoon"                       # "cartoon" = animated mascot, "footage" = stock footage (Pixabay)
VOICE = "en-US-AndrewNeural"            # edge-tts voice
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b"
PRIVACY = os.environ.get("PRIVACY") or "private"   # private / unlisted / public
AI_DISCLOSURE = (os.environ.get("AI_DISCLOSURE") or "false").lower() == "true"
DRY_RUN = (os.environ.get("DRY_RUN") or "").lower() == "true"

ROOT = pathlib.Path(__file__).parent
WORK = ROOT / "work"


# ---------------------------------------------------------------- topic + script
def pick_topic():
    topics = [t.strip() for t in (ROOT / "topics.txt").read_text().splitlines() if t.strip()]
    used_file = ROOT / "used.txt"
    used = set(used_file.read_text().splitlines()) if used_file.exists() else set()
    for t in topics:
        if t not in used:
            return t
    sys.exit("No unused topics left in topics.txt - add more.")


def generate(topic):
    import requests
    prompt = f"""You write scripts for a YouTube Shorts channel about {NICHE}.
Topic: {topic}
Return ONLY a JSON object with these keys:
"title": max 90 characters, no hashtags,
"description": 2-3 sentences,
"tags": list of 5-8 strings,
"narration": 110-140 words, spoken style, strong hook in the first sentence, accurate facts only, no emojis,
"visuals": list of 5 short phrases (1-3 words each) naming the key subject of each part of the story."""
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
        json={"model": GROQ_MODEL,
              "messages": [{"role": "user", "content": prompt}],
              "response_format": {"type": "json_object"}},
        timeout=120,
    )
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"]
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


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
        gTTS(text, lang="en").save(str(out))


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
    weights = [max(1, sum(len(w) for w in c)) for c in chunks]
    scale = total / sum(weights)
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

    # scenes: colored background + keyword badge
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

    # floating bubbles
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

    # progress bar
    events.append(draw_ev(9, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#000000"), alpha=0x80))
    events.append(draw_ev(10, 0, total_cs, p_rect(1080, 14), 0, 1906, hexcol("#FFFFFF"),
                          extra=rf"\fscx0\t(0,{total_cs * 10},\fscx100)"))

    # mascot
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

        # antenna
        sway = 22 * math.sin(sec * 4.3)
        ax0, ay0 = bx, by - ry + 15
        ax1, ay1 = bx + sway, by - ry - 125
        pts = [(ax0 - 9, ay0), (ax0 + 9, ay0), (ax1 + 6, ay1), (ax1 - 6, ay1)]
        mx, my = min(p[0] for p in pts), min(p[1] for p in pts)
        stem = "m " + " l ".join(f"{p[0] - mx:.1f} {p[1] - my:.1f}" for p in pts)
        events.append(draw_ev(3, c0, c1, stem, mx, my, hexcol(body_dark)))
        events.append(ell_ev(4, c0, c1, ax1, ay1 - 24, 34, 34, "#FF4D6D", outline="#8F1D3A", bord=6))

        # body + cheeks
        events.append(ell_ev(5, c0, c1, bx, by, rx, ry, body_c, outline=body_dark, bord=10))
        for sg in (-1, 1):
            events.append(ell_ev(6, c0, c1, bx + sg * 170, by + 75, 46, 28, "#FF5C7A", alpha=0x60))

        # eyes
        blink = 0.08 if any(b <= sec < b + 0.18 for b in blinks) else 1.0
        for sg in (-1, 1):
            ex, ey = bx + sg * 108, by - 60
            events.append(ell_ev(7, c0, c1, ex, ey, 64, 76 * blink, "#FFFFFF", outline="#222244", bord=5))
            if blink > 0.5:
                px, py = 14 * math.sin(sec * 0.9), 6 * math.sin(sec * 1.3)
                events.append(ell_ev(8, c0, c1, ex + px, ey + py, 30, 34, "#1A1A2E"))
                events.append(ell_ev(9, c0, c1, ex + px + 10, ey + py - 12, 9, 9, "#FFFFFF"))

        # mouth (opens with the voice)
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


# ---------------------------------------------------------------- upload + main
def upload(video, meta):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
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
    credit = "\nFootage: Pixabay" if STYLE != "cartoon" else ""
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"] + "\n\n#Shorts" + credit,
            "tags": meta["tags"],
            "categoryId": "27",
        },
        "status": {
            "privacyStatus": PRIVACY,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": AI_DISCLOSURE,
        },
    }
    req = yt.videos().insert(
        part="snippet,status", body=body,
        media_body=MediaFileUpload(str(video), chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    print("Uploaded video id:", resp["id"], "| privacy:", PRIVACY)


def main():
    topic = pick_topic()
    print("Topic:", topic)
    meta = generate(topic)
    print("Title:", meta["title"])
    WORK.mkdir(exist_ok=True)
    audio = WORK / "voice.mp3"
    make_voice(meta["narration"], audio)
    video = WORK / "final.mp4"
    build_video(meta["visuals"], audio, video, meta["narration"], topic)
    if DRY_RUN:
        print("Dry run: video saved to", video, "(not uploaded, topic not marked used)")
        return
    upload(video, meta)
    with open(ROOT / "used.txt", "a") as f:
        f.write(topic + "\n")


if __name__ == "__main__":
    main()
