"""Daily YouTube Shorts pipeline: topic -> script (Groq) -> voice -> stock footage -> video -> upload."""
import json, os, re, subprocess, sys, pathlib

NICHE = "surprising science facts"      # <-- change to your niche
VOICE = "en-US-AndrewNeural"            # edge-tts voice
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b"
PRIVACY = os.environ.get("PRIVACY") or "private"   # private / unlisted / public
AI_DISCLOSURE = (os.environ.get("AI_DISCLOSURE") or "false").lower() == "true"
DRY_RUN = (os.environ.get("DRY_RUN") or "").lower() == "true"

ROOT = pathlib.Path(__file__).parent
WORK = ROOT / "work"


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
"visuals": list of 5 short stock-footage search phrases (1-3 words each, concrete things that can be filmed)."""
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


def find_font():
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.exists(path):
            return pathlib.Path(path).stem.replace("-Bold", "").replace("Bold", "").strip() or "DejaVu Sans"
    return "DejaVu Sans"


def ass_time(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    sec = t % 60
    return f"{h}:{m:02d}:{sec:05.2f}"


def make_captions(text, total, out):
    """Pop-in captions, 3 words at a time, timed evenly across the audio."""
    words = re.findall(r"\S+", text)
    chunks = [words[i:i + 3] for i in range(0, len(words), 3)]
    weights = [max(1, sum(len(w) for w in c)) for c in chunks]
    scale = total / sum(weights)
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Pop," + find_font() + ",92,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
        "-1,0,0,0,100,100,0,0,1,6,2,2,80,80,520,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines, t = [], 0.0
    for c, w in zip(chunks, weights):
        dur = w * scale
        txt = " ".join(c).upper().replace("{", "(").replace("}", ")")
        # pop-in: start at 70% size, grow to 100% in 150 ms
        lines.append(
            f"Dialogue: 0,{ass_time(t)},{ass_time(t + dur)},Pop,,0,0,0,,"
            "{\\fscx70\\fscy70\\t(0,150,\\fscx100\\fscy100)}" + txt
        )
        t += dur
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def build_video(visuals, audio, out, narration=""):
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
                     f"zoompan=z='min(1.0+0.0006*on,1.2)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                     f":d=1:s=1080x1920:fps=30"),
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-pix_fmt", "yuv420p", str(s)], check=True)
        segs.append(s)
    lst = WORK / "list.txt"
    lst.write_text("".join(f"file '{s.resolve()}'\n" for s in segs))
    capfile = WORK / "captions.ass"
    make_captions(narration, total, capfile)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-i", str(audio), "-vf", f"ass={capfile}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True, cwd=str(WORK))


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
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"] + "\n\n#Shorts\nFootage: Pixabay",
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
    build_video(meta["visuals"], audio, video, meta["narration"])
    if DRY_RUN:
        print("Dry run: video saved to", video, "(not uploaded, topic not marked used)")
        return
    upload(video, meta)
    with open(ROOT / "used.txt", "a") as f:
        f.write(topic + "\n")


if __name__ == "__main__":
    main()
