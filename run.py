"""Daily YouTube Shorts pipeline: topic -> script (Gemini) -> voice -> stock footage -> video -> upload."""
import json, os, re, subprocess, sys, pathlib

NICHE = "surprising science facts"      # <-- change to your niche
VOICE = "en-US-AndrewNeural"            # edge-tts voice
GEMINI_MODEL = os.environ.get("GEMINI_MODEL") or "gemini-flash-latest"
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
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    r = requests.post(
        url,
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=120,
    )
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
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
        "https://api.pexels.com/videos/search",
        headers={"Authorization": os.environ["PEXELS_API_KEY"]},
        params={"query": query, "orientation": "portrait", "per_page": 8},
        timeout=60,
    )
    r.raise_for_status()
    for v in r.json().get("videos", []):
        if v["id"] in used_ids:
            continue
        files = [f for f in v["video_files"] if f.get("file_type") == "video/mp4" and f.get("height")]
        if not files:
            continue
        good = [f for f in files if f["height"] >= 1280]
        f = min(good, key=lambda x: x["height"]) if good else max(files, key=lambda x: x["height"])
        data = requests.get(f["link"], timeout=180)
        data.raise_for_status()
        dest.write_bytes(data.content)
        used_ids.add(v["id"])
        return True
    return False


def build_video(visuals, audio, out):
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
             "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1",
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-pix_fmt", "yuv420p", str(s)], check=True)
        segs.append(s)
    lst = WORK / "list.txt"
    lst.write_text("".join(f"file '{s.resolve()}'\n" for s in segs))
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-i", str(audio), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True)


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
            "description": meta["description"] + "\n\n#Shorts\nFootage: Pexels",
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
    build_video(meta["visuals"], audio, video)
    if DRY_RUN:
        print("Dry run: video saved to", video, "(not uploaded, topic not marked used)")
        return
    upload(video, meta)
    with open(ROOT / "used.txt", "a") as f:
        f.write(topic + "\n")


if __name__ == "__main__":
    main()
