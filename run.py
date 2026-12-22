"""Daily YouTube Shorts pipeline: topic -> script (Groq) -> voice -> animated video -> upload."""
import argparse, array, hashlib, json, logging, math, os, pathlib, random, re, subprocess, sys, time
from collections import Counter

NICHE = "viral funny TikTok-style storybook twists"
STYLE = os.environ.get("STYLE") or "story"     # "story" | "cartoon" | "footage"
GENRE = "viral funny TikTok storybook, fast hook, relatable chaos, wholesome punchline"
MADE_FOR_KIDS = (os.environ.get("MADE_FOR_KIDS") or "false").lower() == "true"
VOICE = os.environ.get("VOICE") or "en-US-AndrewNeural"
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b"
GROQ_FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL") or "llama-3.3-70b-versatile"
PRIVACY = os.environ.get("PRIVACY") or "private"   # private / unlisted / public
AI_DISCLOSURE = (os.environ.get("AI_DISCLOSURE") or "false").lower() == "true"
DRY_RUN = (os.environ.get("DRY_RUN") or "").lower() == "true"
YT_REGION = os.environ.get("YT_REGION") or "US"
YT_CATEGORY_ID = os.environ.get("YT_CATEGORY_ID") or "23"  # 23 = Comedy, 24 = Entertainment, 27 = Education
TRENDING_HASHTAG_COUNT = int(os.environ.get("TRENDING_HASHTAG_COUNT") or "4")
BG_MUSIC = os.environ.get("BG_MUSIC") or ""
FORCED_TOPIC = os.environ.get("TOPIC") or ""
RENDER_ENGINE = (os.environ.get("RENDER_ENGINE") or "ass").lower()  # "ass" | "blender"
BLENDER_BIN = os.environ.get("BLENDER_BIN") or "blender"
BLENDER_SCRIPT = os.environ.get("BLENDER_SCRIPT") or ""
CINEMA_LETTERBOX = (os.environ.get("CINEMA_LETTERBOX") or "true").lower() == "true"

ROOT = pathlib.Path(__file__).parent
WORK = ROOT / "work"
GENERATED_PREMISES_FILE = ROOT / "generated_premises.txt"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("shorts-pipeline")


BLENDER_INLINE_SCRIPT = r'''
import json, math, os, random, subprocess, sys, tempfile
from pathlib import Path
import bpy
from mathutils import Vector

argv = sys.argv
args = argv[argv.index("--") + 1:] if "--" in argv else []
if len(args) < 2:
    raise RuntimeError("Usage: blender --background --python script.py -- <spec.json> <out.mp4>")
spec_path, out_mp4 = Path(args[0]), Path(args[1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

fps = int(spec.get("fps") or 30)
duration = float(spec.get("duration") or 10.0)
total_frames = max(1, int(round(duration * fps)))
width = int(spec.get("width") or 1080)
height = int(spec.get("height") or 1920)
chars = spec.get("characters") or []
scenes = spec.get("scenes") or []

def hex_to_rgba(hex_str, alpha=1.0):
    h = (hex_str or "#1A2234").lstrip("#")
    if len(h) != 6:
        h = "1A2234"
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    lin = lambda c: ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    return (lin(r), lin(g), lin(b), alpha)

def make_mat(name, color_hex, roughness=0.75, emission_strength=0.0):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    rgba = hex_to_rgba(color_hex, 1.0)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = rgba
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat

def set_mat_color(mat, color_hex, emission_strength=None):
    if not mat or not mat.use_nodes:
        return
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    rgba = hex_to_rgba(color_hex, 1.0)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = rgba
        if emission_strength is not None and "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = int(os.environ.get("BLENDER_SAMPLES") or "20")
scene.cycles.use_denoising = True
scene.render.image_settings.file_format = "PNG"
scene.render.resolution_x = width
scene.render.resolution_y = height
scene.render.resolution_percentage = 100
scene.frame_start = 1
scene.frame_end = total_frames

world = bpy.data.worlds.new("NightDioramaWorld")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs["Color"].default_value = (0.015, 0.022, 0.045, 1.0)
    bg.inputs["Strength"].default_value = 0.35

cam_data = bpy.data.cameras.new("MainCamera")
cam_data.lens = 38.0
cam_obj = bpy.data.objects.new("MainCamera", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
cam_obj.location = (0.0, -7.8, 2.2)
cam_obj.rotation_euler = (Vector((0.0, 0.0, 1.15)) - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
cam_obj.keyframe_insert(data_path="location", frame=1)
cam_obj.location = (0.0, -7.1, 2.25)
cam_obj.keyframe_insert(data_path="location", frame=total_frames)

key_data = bpy.data.lights.new("WarmKey", type="AREA")
key_data.energy = 260.0
key_data.color = (1.0, 0.84, 0.58)
key_data.size = 3.5
key_obj = bpy.data.objects.new("WarmKey", key_data)
scene.collection.objects.link(key_obj)
key_obj.location = (2.6, -3.5, 4.2)
key_obj.rotation_euler = (Vector((0.0, 0.0, 1.0)) - key_obj.location).to_track_quat("-Z", "Y").to_euler()

rim_data = bpy.data.lights.new("CoolRim", type="SPOT")
rim_data.energy = 220.0
rim_data.color = (0.52, 0.72, 1.0)
rim_data.spot_size = math.radians(65)
rim_obj = bpy.data.objects.new("CoolRim", rim_data)
scene.collection.objects.link(rim_obj)
rim_obj.location = (-3.2, -2.0, 3.6)
rim_obj.rotation_euler = (Vector((0.0, 0.0, 1.0)) - rim_obj.location).to_track_quat("-Z", "Y").to_euler()

palettes = {
    "park": ("#13261D", "#0B1524", "#FFE39E"),
    "forest": ("#0F2119", "#08141C", "#C8F0B8"),
    "street": ("#1A1D26", "#141824", "#FFD088"),
    "room": ("#261B14", "#181E2E", "#FFE2A0"),
    "space": ("#1C2030", "#060818", "#9CC8FF"),
    "beach": ("#2D281B", "#0D1B2E", "#FFE59E"),
    "school": ("#1D2430", "#141C2B", "#D8E6FF"),
    "night": ("#101B28", "#090F22", "#FFF0BE"),
}

floor_mat = make_mat("FloorMat", "#101B28", roughness=0.85)
back_mat = make_mat("BackMat", "#090F22", roughness=0.9)
glow_mat = make_mat("GlowMat", "#FFF0BE", roughness=0.2, emission_strength=4.5)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, -0.15))
floor = bpy.context.active_object
floor.scale = (9.0, 5.5, 0.3)
floor.data.materials.append(floor_mat)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 2.5, 1.8))
back = bpy.context.active_object
back.scale = (9.0, 0.3, 4.2)
back.data.materials.append(back_mat)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.3, 1.8, 2.2))
glow = bpy.context.active_object
glow.scale = (0.55, 0.25, 0.85)
glow.data.materials.append(glow_mat)

props = []
for idx in range(3):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 1.2, 0.25))
    p = bpy.context.active_object
    p.scale = (0.5, 0.4, 0.5)
    p.data.materials.append(make_mat(f"PropMat_{idx}", "#2A3244", roughness=0.7))
    props.append(p)

seed = abs(hash(spec.get("title") or "diorama")) % (2**31)
rnd = random.Random(seed)
for sc in scenes or [{"setting": "night", "start": 0.0}]:
    f_sc = max(1, min(total_frames, int(round(float(sc.get("start", 0.0)) * fps)) + 1))
    g_hex, w_hex, l_hex = palettes.get(sc.get("setting", "night"), palettes["night"])
    set_mat_color(floor_mat, g_hex)
    floor_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].keyframe_insert("default_value", frame=f_sc)
    set_mat_color(back_mat, w_hex)
    back_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].keyframe_insert("default_value", frame=f_sc)
    set_mat_color(glow_mat, l_hex, emission_strength=4.5)
    glow_mat.node_tree.nodes.get("Principled BSDF").inputs["Emission Color"].keyframe_insert("default_value", frame=f_sc)
    for p in props:
        p.location = (rnd.uniform(-2.6, 2.6), rnd.uniform(0.6, 1.8), 0.25)
        p.scale = (rnd.uniform(0.35, 0.8), rnd.uniform(0.35, 0.6), rnd.uniform(0.35, 0.9))
        p.rotation_euler = (0.0, 0.0, rnd.uniform(-0.3, 0.3))
        p.keyframe_insert(data_path="location", frame=f_sc)
        p.keyframe_insert(data_path="scale", frame=f_sc)
        p.keyframe_insert(data_path="rotation_euler", frame=f_sc)

slots = {2: [-1.25, 1.25], 3: [-2.0, 0.0, 2.0]}.get(len(chars), [-1.25, 1.25])
char_objs = []
for idx, ch in enumerate(chars[:3]):
    x_pos = slots[idx % len(slots)]
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, 0.0, 1.05))
    torso = bpy.context.active_object
    torso.scale = (0.52, 0.32, 0.68)
    torso.data.materials.append(make_mat(f"Shirt_{idx}", ch.get("shirt", "#243B55"), roughness=0.7))

    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.28, location=(x_pos, 0.0, 1.72))
    head = bpy.context.active_object
    head.data.materials.append(make_mat(f"Skin_{idx}", ch.get("skin", "#171A24"), roughness=0.6))

    hair_mat = make_mat(f"Hair_{idx}", ch.get("hair", "#0B0D14"), roughness=0.65)
    hstyle = ch.get("hair_style", "short")
    if hstyle == "cap":
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, -0.02, 1.98))
        hat = bpy.context.active_object
        hat.scale = (0.58, 0.64, 0.14)
        hat.data.materials.append(hair_mat)
    else:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, 0.02, 1.96))
        hair = bpy.context.active_object
        hair.scale = (0.54, 0.52, 0.16 if hstyle == "short" else 0.42)
        hair.data.materials.append(hair_mat)

    arms = {}
    for side, sx in (("L", -0.34), ("R", 0.34)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + sx, 0.0, 1.05))
        arm = bpy.context.active_object
        arm.scale = (0.14, 0.14, 0.52)
        arm.data.materials.append(make_mat(f"Arm_{idx}_{side}", ch.get("shirt", "#243B55"), roughness=0.7))
        arms[side] = arm

    eye_mat = make_mat(f"Eye_{idx}", "#F5F7FA", roughness=0.2, emission_strength=1.2)
    for ox in (-0.09, 0.09):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=10, ring_count=8, radius=0.045, location=(x_pos + ox, -0.25, 1.75))
        bpy.context.active_object.data.materials.append(eye_mat)

    char_objs.append((torso, head, arms))

for idx, (torso, head, arms) in enumerate(char_objs):
    base_x = slots[idx % len(slots)]
    torso.location.x = base_x
    head.location.x = base_x
    arms["L"].location.x = base_x - 0.34
    arms["R"].location.x = base_x + 0.34
    torso.keyframe_insert(data_path="location", frame=1)
    head.keyframe_insert(data_path="location", frame=1)
    arms["L"].keyframe_insert(data_path="location", frame=1)
    arms["R"].keyframe_insert(data_path="location", frame=1)

for sc in scenes or []:
    for ln in sc.get("lines", []):
        who = int(ln.get("who", 0)) % max(1, len(char_objs))
        torso, head, arms = char_objs[who]
        f0 = max(1, int(round(float(ln.get("start", 0.0)) * fps)))
        f1 = max(f0 + 1, int(round(float(ln.get("end", f0 / fps + 1.0)) * fps)))
        mid = (f0 + f1) // 2
        act = ln.get("action", "idle")
        if act == "wave":
            arms["R"].rotation_euler.y = 0.0
            arms["R"].keyframe_insert(data_path="rotation_euler", frame=f0)
            arms["R"].rotation_euler.y = math.radians(-135)
            arms["R"].keyframe_insert(data_path="rotation_euler", frame=mid)
            arms["R"].rotation_euler.y = 0.0
            arms["R"].keyframe_insert(data_path="rotation_euler", frame=f1)
        elif act == "jump":
            torso.location.z = 1.05
            torso.keyframe_insert(data_path="location", frame=f0)
            torso.location.z = 1.45
            torso.keyframe_insert(data_path="location", frame=mid)
            torso.location.z = 1.05
            torso.keyframe_insert(data_path="location", frame=f1)
        elif act == "shake":
            bx = torso.location.x
            for step_f, dx in ((f0, -0.14), (mid, 0.14), (f1, 0.0)):
                torso.location.x = bx + dx
                head.location.x = bx + dx * 1.15
                torso.keyframe_insert(data_path="location", frame=step_f)
                head.keyframe_insert(data_path="location", frame=step_f)
        elif act == "point":
            arms["R"].rotation_euler.y = math.radians(-85)
            arms["R"].keyframe_insert(data_path="rotation_euler", frame=mid)
            arms["R"].rotation_euler.y = 0.0
            arms["R"].keyframe_insert(data_path="rotation_euler", frame=f1)
        elif act == "walk":
            bx = torso.location.x
            shift = -0.55 if bx > 0 else 0.55
            torso.location.x = bx + shift
            head.location.x = bx + shift
            arms["L"].location.x = bx - 0.34 + shift
            arms["R"].location.x = bx + 0.34 + shift
            torso.keyframe_insert(data_path="location", frame=f1)
            head.keyframe_insert(data_path="location", frame=f1)
            arms["L"].keyframe_insert(data_path="location", frame=f1)
            arms["R"].keyframe_insert(data_path="location", frame=f1)

with tempfile.TemporaryDirectory() as tmpdir:
    tmp_path = Path(tmpdir)
    scene.render.filepath = str(tmp_path / "frame_")
    bpy.ops.render.render(animation=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-framerate", str(fps), "-i", str(tmp_path / "frame_%04d.png"),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", str(out_mp4),
    ], check=True)
'''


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
                    log.warning("Groq HTTP 429 (model=%s, json_mode=%s) - sleeping %.1fs",
                                model_name, use_json_mode, wait_s)
                    last_err = requests.HTTPError(f"Groq HTTP 429: {r.text}", response=r)
                    time.sleep(wait_s)
                    continue
                hit_429 = False
                break

            if r is not None and not r.ok:
                msg = f"Groq HTTP {r.status_code} (model={model_name}, json_mode={use_json_mode}): {r.text}"
                log.warning(msg)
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
                log.warning(str(last_err))
                continue
            return _extract_json_obj(text) if json_mode else text

    raise RuntimeError(f"Groq request failed: {last_err}")


def new_premise(recent):
    """Ask Groq for a fresh movie prompt when topics.txt runs out (story mode)."""
    prompt = ("Invent ONE fresh, viral, funny TikTok-style storybook premise for a short animated story. "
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
            log.warning("premise attempt failed: %s", e)
    raise RuntimeError(f"Could not invent a new premise: {last}")


def pick_topic():
    if FORCED_TOPIC.strip():
        return FORCED_TOPIC.strip()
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
        log.info("topics.txt is used up - inventing a new movie prompt")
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


# ---------------------------------------------------------------- voice & audio mix
def make_voice(text, out):
    try:
        import asyncio, edge_tts
        asyncio.run(edge_tts.Communicate(text, VOICE).save(str(out)))
        if out.stat().st_size == 0:
            raise RuntimeError("empty audio")
    except Exception as e:
        log.warning("edge-tts failed, falling back to gTTS: %s", e)
        from gtts import gTTS
        gTTS(text, lang="en", tld="com").save(str(out))


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)])
    return float(out)


def mix_music_if_configured(voice_path, out_path, music_gain=0.14):
    """Optionally mix a background music track under the voiceover."""
    music_path = pathlib.Path(BG_MUSIC) if BG_MUSIC else None
    if not music_path or not music_path.exists():
        return voice_path
    dur = duration(voice_path)
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(voice_path),
            "-stream_loop", "-1", "-i", str(music_path),
            "-filter_complex",
            f"[1:a]volume={music_gain},afade=t=out:st={max(0.0, dur - 1.2):.2f}:d=1.2[bg];"
            f"[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map", "[aout]", "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out_path),
        ],
        check=True,
    )
    return out_path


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
        f"Style: Pop,{font},88,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,460,1\n"
        f"Style: Badge,{font},52,&H001A1A22,&H000000FF,&H00C8E3F2,&H00000000,-1,0,0,0,100,100,0,-2,3,18,0,7,90,90,470,1\n"
        f"Style: Word,{font},104,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,8,3,2,60,60,440,1\n"
        f"Style: Title,{font},78,&H001A1A22,&H000000FF,&H00C8E3F2,&H00000000,-1,0,0,0,100,100,0,-1,3,22,0,5,70,70,0,1\n"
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


def letterbox_events(total_cs):
    """Add cinema letterbox bars to frame the action like a widescreen night story."""
    if not CINEMA_LETTERBOX:
        return []
    return [
        draw_ev(70, 0, total_cs, p_rect(1080, 440), 0, 0, hexcol("#050608")),
        draw_ev(70, 0, total_cs, p_rect(1080, 440), 0, 1480, hexcol("#050608")),
    ]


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
                        r"{\fscx75\fscy75\t(0,140,\fscx100\fscy100)}" + txt))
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
    bgs = ["#101626", "#16192e", "#0e2229", "#241326", "#13241c", "#241910"]
    bodies = [("#141722", "#3A4668"), ("#121824", "#4CC9F0"), ("#12201B", "#80ED99"),
              ("#22121E", "#FF70A6"), ("#1A1326", "#C77DFF")]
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
        events.append(ev(80, c0, c1, "Badge", label))

    for j in range(9):
        x = 60 + (j * 131) % 940
        r = 18 + (j * 17) % 46
        cyc = 600 + (j % 4) * 100
        drift = 40 if j % 2 else -40
        s = j * 90
        while s < total_cs:
            e = min(s + cyc, total_cs)
            events.append(draw_ev(1, s, e, p_ell(r, r), 0, 0, hexcol("#FFE8A3"), alpha=0xD8,
                                  move=f"{x - r},1980,{x - r + drift},{-2 * r - 40},0,{cyc * 10}"))
            s += cyc

    events.append(draw_ev(75, 0, total_cs, p_rect(1080, 12), 0, 1468, hexcol("#000000"), alpha=0x80))
    events.append(draw_ev(76, 0, total_cs, p_rect(1080, 12), 0, 1468, hexcol("#FFE08A"),
                          extra=rf"\fscx0\t(0,{total_cs * 10},\fscx100)"))

    cx, cy, R = 540, 960, 250
    events.append(ell_ev(2, 0, total_cs, cx, cy + R + 45, 220, 30, "#000000", alpha=0x90))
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
        bx, by = cx, cy + 8 * math.sin(sec * 6.9) - 14 * lv
        rx, ry = R * (1 + 0.03 * lv), R * (1 - 0.025 * lv)

        events.append(ell_ev(4, c0, c1, bx, by, rx, ry, body_c, outline=body_dark, bord=8))
        for sg in (-1, 1):
            events.append(ell_ev(5, c0, c1, bx + sg * 150, by + 68, 42, 24, "#FF8FA3", alpha=0x90))

        blink = 0.08 if any(b <= sec < b + 0.18 for b in blinks) else 1.0
        for sg in (-1, 1):
            ex, ey = bx + sg * 92, by - 45
            events.append(ell_ev(6, c0, c1, ex, ey, 58, 72 * blink, "#F8FAFC", outline="#111827", bord=4))
            if blink > 0.5:
                px, py = 12 * math.sin(sec * 0.9), 5 * math.sin(sec * 1.3)
                events.append(ell_ev(7, c0, c1, ex + px, ey + py, 24, 28, "#0F172A"))
                events.append(ell_ev(8, c0, c1, ex + px + 9, ey + py - 10, 8, 8, "#FFFFFF"))

        mrx, mry = 68 + 18 * lv, 8 + 68 * lv
        events.append(ell_ev(6, c0, c1, bx, by + 95, mrx, mry, "#3B0D18", outline="#1F060C", bord=5))
        if lv > 0.4:
            events.append(ell_ev(7, c0, c1, bx, by + 95 + mry * 0.5, mrx * 0.55, mry * 0.38, "#FF6B81"))
    return events + letterbox_events(total_cs)


def build_cartoon(visuals, audio, out, narration, topic):
    WORK.mkdir(exist_ok=True)
    mixed = mix_music_if_configured(audio, WORK / "voice_mixed.wav")
    total = duration(mixed) + 0.5
    total_cs = int(round(total * 100))
    step_cs = 10
    levels = loudness(mixed, step_cs)
    levels += [0.0] * max(0, total_cs // step_cs + 1 - len(levels))
    seed = int(hashlib.md5(topic.encode()).hexdigest()[:8], 16)
    labels = [v.strip() for v in visuals if isinstance(v, str) and v.strip()][:6] or [topic]
    lines = cartoon_events(total_cs, levels, step_cs, labels, seed) + caption_events(narration, total)
    (WORK / "captions.ass").write_text(ass_header() + "\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", f"color=c=black:s=1080x1920:r=30:d={total:.2f}",
         "-i", str(mixed), "-vf", "ass=captions.ass",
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
    mixed = mix_music_if_configured(audio, WORK / "voice_mixed.wav")
    total = duration(mixed) + 0.5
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
         "-i", str(mixed), "-vf", "ass=captions.ass",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
        check=True, cwd=str(WORK))


def build_video(visuals, audio, out, narration="", topic=""):
    if STYLE == "cartoon":
        build_cartoon(visuals, audio, out, narration, topic)
    else:
        build_footage(visuals, audio, out, narration)


# ---------------------------------------------------------------- story mode: moody diorama + people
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
SKINS = ["#171A24", "#1E2230", "#13161F", "#252938", "#191D29"]
SHIRTS = ["#7A1C24", "#243B55", "#1E4D40", "#5C3A21", "#3B284C", "#5E4B18"]
PANTS = ["#12151E", "#191D2A", "#1E1815", "#101726", "#181A20"]
HAIRS = ["#0B0D14", "#12100E", "#1A1710", "#090A0F", "#19110E", "#1C1E26"]
WORD_COLORS = ["#FFFFFF", "#FFE885", "#9BE7FF"]
GROUND = 1320
LINE = "#07080C"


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
            log.warning("story attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"Could not get a valid story: {last}")


def tts_line(text, voice_key, out_mp3):
    try:
        import asyncio, edge_tts
        asyncio.run(edge_tts.Communicate(text, VOICE_MAP[voice_key]).save(str(out_mp3)))
        if out_mp3.stat().st_size == 0:
            raise RuntimeError("empty audio")
    except Exception as e:
        log.warning("edge-tts failed, falling back to gTTS: %s", e)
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
        last_idx = len(sc["lines"]) - 1
        for li, ln in enumerate(sc["lines"]):
            if li == last_idx and li > 0:
                parts.append(sil_file(0.35))
                t += 0.35
            mp3, wav = WORK / f"l{si}_{li}.mp3", WORK / f"l{si}_{li}.wav"
            tts_line(ln["text"], chars[ln["who"]]["voice"], mp3)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", "24000", "-ac", "1",
                            "-c:a", "pcm_s16le", str(wav)], check=True)
            d = duration(wav)
            ln["start"], ln["end"] = t, t + d
            parts.append(wav)
            t += d
            pause = 0.45 if li == last_idx else 0.25
            parts.append(sil_file(pause))
            t += pause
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
    """Render moody low-light diorama backdrops with glowing practical light sources."""
    E, G, dur = [], GROUND, c1 - c0

    def R(l, x0, y0, x1, y1, col, a=0):
        E.append(draw_ev(l, c0, c1, p_rect(x1 - x0, y1 - y0), x0, y0, hexcol(col), alpha=a))

    def O(l, cx, cy, rx, ry, col, a=0):
        E.append(ell_ev(l, c0, c1, cx, cy, rx, ry, col, alpha=a))

    def glow(cx, cy, r, col="#FFE29A"):
        O(1, cx, cy, r * 1.45, r * 1.15, col, a=0xC8)
        O(2, cx, cy, r * 0.75, r * 0.65, col, a=0x75)
        O(2, cx, cy, r * 0.30, r * 0.30, "#FFFDF5", a=0x18)

    def stars(n, ymax):
        for _ in range(n):
            O(1, rnd.randint(20, 1060), rnd.randint(440, ymax), rnd.choice((2, 3)), rnd.choice((2, 3)), "#D8E4FF",
              a=rnd.choice((0x40, 0x80)))

    R(0, 0, 440, 1080, 1480, "#090C14")
    if setting in ("park", "forest"):
        forest = setting == "forest"
        R(0, 0, 440, 1080, 920, "#101B2D" if not forest else "#0C1A24")
        R(0, 0, 920, 1080, G, "#18283E" if not forest else "#12242E")
        glow(830, 600, 130, "#FFE9A8")
        O(1, 240, G + 30, 560, 220, "#14291E")
        O(1, 880, G + 45, 520, 200, "#0F2118")
        xs = (90, 220, 860, 990, 560) if forest else (100, 970)
        for x in xs:
            R(2, x - 18, G - 230, x + 18, G - 20, "#2A1B12")
            O(2, x, G - 285, 110, 115, "#112B1E")
        if not forest:
            R(4, 435, G - 62, 645, G - 44, "#4A3222")
            R(4, 450, G - 44, 468, G, "#2A1E17")
            R(4, 612, G - 44, 630, G, "#2A1E17")
        R(3, 0, G, 1080, 1480, "#13291E")
    elif setting == "street":
        R(0, 0, 440, 1080, 960, "#1A1625")
        R(0, 0, 960, 1080, G, "#271E2C")
        glow(240, 740, 140, "#FFD28E")
        x = -20
        while x < 1080:
            w, h = rnd.randint(150, 240), rnd.randint(360, 620)
            R(1, x, G - h, x + w, G, "#141824")
            for wy in range(G - h + 35, G - 60, 75):
                for wx in range(x + 24, x + w - 40, 56):
                    lit = rnd.random() < 0.35
                    if lit:
                        glow(wx + 15, wy + 20, 42, "#FFD28E")
                    R(2, wx, wy, wx + 30, wy + 42, "#FFE3A3" if lit else "#1D2233")
            x += w + rnd.randint(6, 16)
        R(3, 0, G, 1080, G + 45, "#2C303A")
        R(3, 0, G + 45, 1080, 1480, "#161920")
        for x in range(0, 1080, 220):
            R(4, x, 1410, x + 110, 1422, "#B89B4B", a=0x40)
    elif setting == "room":
        R(0, 0, 440, 1080, G, "#181E2E")
        R(1, 0, G - 32, 1080, G, "#2D1E14")
        R(3, 0, G, 1080, 1480, "#241912")
        glow(790, 690, 155, "#FFE5A3")
        R(1, 690, 560, 920, 840, "#253852")
        R(2, 800, 560, 810, 840, "#6E85A3")
        R(2, 690, 695, 920, 705, "#6E85A3")
        R(2, 740, 960, 980, G, "#3B281B")
        R(3, 835, 880, 885, 960, "#99D6FF", a=0x40)
    elif setting == "space":
        R(0, 0, 440, 1080, 1480, "#060818")
        stars(45, 1180)
        glow(790, 620, 150, "#F2CC8F")
        O(1, 790, 620, 130, 130, "#6E3B2E")
        R(3, 0, G, 1080, 1480, "#1E2233")
    elif setting == "beach":
        R(0, 0, 440, 1080, 880, "#0D1B2E")
        glow(240, 610, 135, "#FFE8A3")
        R(1, 0, 880, 1080, G - 30, "#11364A")
        R(3, 0, G - 30, 1080, 1480, "#3A3322")
    elif setting == "school":
        R(0, 0, 440, 1080, G, "#151D2B")
        R(3, 0, G, 1080, 1480, "#1F2633")
        R(1, 210, 540, 870, 820, "#232B38")
        R(2, 230, 560, 850, 800, "#323D4D")
        glow(540, 500, 95, "#DCE8FF")
    else:  # night
        R(0, 0, 440, 1080, 920, "#090F22")
        R(0, 0, 920, 1080, G, "#121C36")
        stars(45, 860)
        glow(820, 580, 135, "#FFF3C4")
        x = -10
        while x < 1080:
            w, h = rnd.randint(170, 260), rnd.randint(240, 420)
            R(1, x, G - h, x + w, G, "#0C1224")
            for wy in range(G - h + 30, G - 50, 75):
                for wx in range(x + 28, x + w - 40, 64):
                    if rnd.random() < 0.35:
                        glow(wx + 16, wy + 18, 36, "#FFD166")
                    R(2, wx, wy, wx + 32, wy + 38, "#FFD166" if rnd.random() < 0.4 else "#121A30")
            x += w + rnd.randint(6, 28)
        R(3, 0, G, 1080, 1480, "#101F1A")
    return E


def make_pose(t, tt, ln, k, speaking, walking, lv, partner_dir):
    """t: seconds in scene, tt: seconds into the current line."""
    p = {"dy": 2.5 * math.sin(t * 2.4 + k), "dx": 0.0, "al": -12 + 3 * math.sin(t * 1.7 + k),
         "ar": 12 - 3 * math.sin(t * 1.9 + k), "ll": 0.0, "lr": 0.0, "wide": False, "surprised": False}
    if walking:
        ph = t * 2 * math.pi * 1.9 + k
        p["ll"], p["lr"] = 22 * math.sin(ph), -22 * math.sin(ph)
        p["al"], p["ar"] = -12 - 14 * math.sin(ph), 12 - 14 * math.sin(ph)
        p["dy"] += -9 * abs(math.sin(ph))
    if speaking:
        act = ln["action"]
        p["ar"] = 12 + 34 * lv
        if act == "wave":
            p["ar"] = 148 + 22 * math.sin(tt * 2 * math.pi * 3.2)
        elif act == "jump":
            p["dy"] += -95 * abs(math.sin(math.pi * tt * 1.5))
            p["al"], p["ar"] = -(135 + 14 * math.sin(tt * 9)), 135 + 14 * math.sin(tt * 9 + 1)
            p["surprised"] = True
        elif act == "shake":
            p["dx"] = 8 * math.sin(tt * 2 * math.pi * 7)
            p["al"], p["ar"] = -58, 58
            p["wide"] = True
            p["surprised"] = True
        elif act == "point":
            if partner_dir > 0:
                p["ar"] = 92 + 4 * math.sin(tt * 5)
            else:
                p["al"] = -(92 + 4 * math.sin(tt * 5))
    return p


def char_events(c0, c1, k, ch, x, s, pose, lv, gaze, blink):
    """Minimalist dark-silhouette character with expressive eyes inspired by night dioramas."""
    L, E = 10 + 10 * k, []
    leg_len, leg_w = 155 * s, 52 * s
    tw, th, head = 144 * s, 175 * s, 134 * s
    arm_len, arm_w, hand = 136 * s, 42 * s, 28 * s
    x += pose["dx"]
    dy = pose["dy"]
    gy = GROUND + dy
    hip_y = gy - leg_len
    top = hip_y - th
    air = max(0.0, -dy)
    E.append(ell_ev(6, c0, c1, x, GROUND + 6, max(20.0, (86 - air * 0.25) * s), 12 * s, "#000000", alpha=0x90))
    for sg, ang in ((-1, pose["ll"]), (1, pose["lr"])):
        pts, _ = limb_pts(x + sg * 36 * s, hip_y - 6 * s, ang, leg_len + 6 * s, leg_w)
        E.append(poly_ev(L, c0, c1, pts, ch["pants"], LINE, 3))
    E.append(rrect_ev(L + 1, c0, c1, x - tw / 2, top, tw, th, 24 * s, ch["shirt"], LINE, 3))
    for sg, ang in ((-1, pose["al"]), (1, pose["ar"])):
        pts, end = limb_pts(x + sg * (tw / 2 - 8 * s), top + 24 * s, ang, arm_len, arm_w)
        E.append(poly_ev(L + 2, c0, c1, pts, ch["shirt"], LINE, 3))
        E.append(ell_ev(L + 3, c0, c1, end[0], end[1], hand * 0.55, hand * 0.55, ch["skin"], outline=LINE, bord=2))
    head_top = top - 6 * s - head
    E.append(ell_ev(L + 4, c0, c1, x, head_top + head / 2, head / 2, head / 2, ch["skin"], outline=LINE, bord=3))
    hs = ch["hair_style"]
    if hs == "cap":
        E.append(rrect_ev(L + 5, c0, c1, x - head * 0.48, head_top - 4 * s, head * 0.96, head * 0.30, 16 * s, ch["hair"], LINE, 2))
    elif hs == "long":
        for sg in (-1, 1):
            E.append(rrect_ev(L + 3, c0, c1, x + sg * (head * 0.42) - 14 * s, head_top + head * 0.35, 28 * s, 105 * s,
                              12 * s, ch["hair"], LINE, 2))
    ey = head_top + head * 0.48
    eye_scale = 1.25 if pose.get("surprised") else 1.0
    for sg in (-1, 1):
        ex = x + sg * 28 * s + gaze * 5 * s
        E.append(ell_ev(L + 6, c0, c1, ex, ey, 14 * s * eye_scale, max(2.0, 19 * s * eye_scale * blink), "#F5F7FA"))
        if blink > 0.5:
            E.append(ell_ev(L + 7, c0, c1, ex + gaze * 3 * s, ey + 2 * s, 7 * s, 9 * s, "#0B0E17"))
    my = head_top + head * 0.78
    if pose["wide"]:
        lv = max(lv, 0.75)
    if lv > 0.12:
        E.append(ell_ev(L + 6, c0, c1, x, my, 14 * s * (1 + 0.15 * lv), (4 + 18 * lv) * s, "#F5F7FA", alpha=0x30))
    return E


def ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def plan_motion(chars, scenes):
    n = len(chars)
    slots = {2: [340, 740], 3: [240, 540, 840]}[n]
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


def resolve_blender_script():
    if BLENDER_SCRIPT:
        return pathlib.Path(BLENDER_SCRIPT)
    script_path = WORK / "diorama_gen.py"
    script_path.write_text(BLENDER_INLINE_SCRIPT.lstrip(), encoding="utf-8")
    return script_path


def build_story(story, out):
    WORK.mkdir(exist_ok=True)
    chars, scenes = story["characters"], story["scenes"]
    raw_voice = WORK / "voice.wav"
    build_story_audio(chars, scenes, raw_voice)
    voice = mix_music_if_configured(raw_voice, WORK / "voice_mixed.wav")
    total = duration(voice)
    total_cs = int(round(total * 100))

    if RENDER_ENGINE == "blender":
        spec_path = WORK / "story_spec.json"
        spec_path.write_text(json.dumps({
            "title": story["title"],
            "duration": total,
            "fps": 30,
            "width": 1080,
            "height": 1920,
            "characters": chars,
            "scenes": scenes,
        }, indent=2), encoding="utf-8")
        raw_3d = WORK / "render_3d.mp4"
        script_path = resolve_blender_script()
        subprocess.run(
            [BLENDER_BIN, "--background", "--python", str(script_path), "--", str(spec_path), str(raw_3d)],
            check=True,
        )
        lines_3d = []
        for sc in scenes:
            for ln in sc["lines"]:
                lines_3d.extend(caption_events(ln["text"], total))
        (WORK / "captions.ass").write_text(
            ass_header() + "\n".join(caption_events(" ".join(ln["text"] for sc in scenes for ln in sc["lines"]), total)) + "\n",
            encoding="utf-8",
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_3d), "-i", str(voice),
             "-vf", "ass=captions.ass", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)],
            check=True, cwd=str(WORK),
        )
        return

    step = 10
    levels = loudness(voice, step)
    levels += [0.0] * max(0, total_cs // step + 2 - len(levels))
    seed = int(hashlib.md5(story["title"].encode()).hexdigest()[:8], 16)
    n = len(chars)
    s = 1.15 if n <= 2 else 0.95
    plans = plan_motion(chars, scenes)
    events = []
    for si, sc in enumerate(scenes):
        c_a = int(round(sc["start"] * 100))
        c_b = total_cs if si == len(scenes) - 1 else int(round(scenes[si + 1]["start"] * 100))
        events += bg_events(sc["setting"], c_a, c_b, random.Random(seed + si))
        badge_txt = f"SCENE {si + 1}  {sc['setting'].upper()}".replace("{", "(").replace("}", ")")
        events.append(ev(80, c_a, c_b, "Badge", badge_txt))
        if si > 0:
            events.append(draw_ev(60, c_a, c_a + 45, p_rect(1080, 1920), 0, 0, hexcol("#050608"), extra=r"\fad(0,400)"))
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
                                 rf"{{\1c{col}\fscx75\fscy75\t(0,120,\fscx100\fscy100)}}{txt}"))
                t += d
    title = story["title"].upper().replace("{", "(").replace("}", ")")
    events.append(ev(82, 0, 240, "Title", r"{\fscx75\fscy75\t(0,180,\fscx100\fscy100)\fad(0,300)}" + title))
    events.append(draw_ev(75, 0, total_cs, p_rect(1080, 12), 0, 1468, hexcol("#000000"), alpha=0x80))
    events.append(draw_ev(76, 0, total_cs, p_rect(1080, 12), 0, 1468, hexcol("#FFE08A"),
                          extra=rf"\fscx0\t(0,{total_cs * 10},\fscx100)"))
    events += letterbox_events(total_cs)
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
        log.warning("Trending hashtag lookup failed, using fallback: %s", e)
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
        log.info("Uploaded video id: %s | privacy: %s | tags: %s", resp["id"], PRIVACY, hashtag_line)
    except HttpError as e:
        details = getattr(e, "error_details", None) or e.content
        log.error("YouTube upload HttpError (%s): %s", e.resp.status, details)
        raise


def parse_args():
    global STYLE, DRY_RUN, PRIVACY, BG_MUSIC, FORCED_TOPIC, RENDER_ENGINE
    p = argparse.ArgumentParser(description="Daily YouTube Shorts generator & uploader")
    p.add_argument("--style", choices=["story", "cartoon", "footage"], default=STYLE)
    p.add_argument("--dry-run", action="store_true", default=DRY_RUN)
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], default=PRIVACY)
    p.add_argument("--music", default=BG_MUSIC, help="Optional background music audio file")
    p.add_argument("--topic", default=FORCED_TOPIC, help="Override topic selection for a single run")
    p.add_argument("--engine", choices=["ass", "blender"], default=RENDER_ENGINE)
    args = p.parse_args()
    STYLE = args.style
    DRY_RUN = args.dry_run
    PRIVACY = args.privacy
    BG_MUSIC = args.music
    FORCED_TOPIC = args.topic
    RENDER_ENGINE = args.engine


def main():
    parse_args()
    topic = pick_topic()
    log.info("Topic: %s", topic)
    WORK.mkdir(exist_ok=True)
    video = WORK / "final.mp4"
    if STYLE == "story":
        meta = generate_story(topic)
        log.info("Title: %s", meta["title"])
        build_story(meta, video)
    else:
        meta = generate(topic)
        log.info("Title: %s", meta["title"])
        audio = WORK / "voice.mp3"
        make_voice(meta["narration"], audio)
        build_video(meta["visuals"], audio, video, meta["narration"], topic)
    if DRY_RUN:
        log.info("Dry run: video saved to %s (not uploaded, topic not marked used)", video)
        return
    upload(video, meta)
    with open(ROOT / "used.txt", "a", encoding="utf-8") as f:
        f.write(topic + "\n")


if __name__ == "__main__":
    main()
