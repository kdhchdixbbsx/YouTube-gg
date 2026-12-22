"""Daily YouTube Shorts 3D pipeline: custom/generated script -> voice -> Blender 3D -> upload."""
import argparse, json, logging, os, pathlib, re, shutil, subprocess, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

NICHE = "viral funny TikTok-style storybook twists"
STYLE = "story"
GENRE = "viral funny TikTok storybook, fast hook, relatable chaos, wholesome punchline"
MADE_FOR_KIDS = (os.environ.get("MADE_FOR_KIDS") or "false").lower() == "true"
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b"
GROQ_FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL") or "qwen/qwen3.8-27b"
PRIVACY = os.environ.get("PRIVACY") or "private"   # private / unlisted / public
AI_DISCLOSURE = (os.environ.get("AI_DISCLOSURE") or "false").lower() == "true"
DRY_RUN = (os.environ.get("DRY_RUN") or "").lower() == "true"
YT_REGION = os.environ.get("YT_REGION") or "US"
YT_CATEGORY_ID = os.environ.get("YT_CATEGORY_ID") or "23"  # 23 = Comedy, 24 = Entertainment, 27 = Education
TRENDING_HASHTAG_COUNT = int(os.environ.get("TRENDING_HASHTAG_COUNT") or "4")
BG_MUSIC = os.environ.get("BG_MUSIC") or ""
FORCED_TOPIC = os.environ.get("TOPIC") or ""
CUSTOM_SCRIPT_TEXT = os.environ.get("SCRIPT") or ""
CUSTOM_SCRIPT_FILE = os.environ.get("SCRIPT_FILE") or ""
BLENDER_BIN = os.environ.get("BLENDER_BIN") or "blender"
BLENDER_SCRIPT = os.environ.get("BLENDER_SCRIPT") or ""
CINEMA_LETTERBOX = (os.environ.get("CINEMA_LETTERBOX") or "false").lower() == "true"

ROOT = pathlib.Path(__file__).parent
WORK = ROOT / "work"
GENERATED_PREMISES_FILE = ROOT / "generated_premises.txt"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("shorts-3d-pipeline")


BLENDER_INLINE_SCRIPT = r'''
import json, math, os, re, subprocess, sys, tempfile, time
from pathlib import Path
import bpy
from mathutils import Vector

argv = sys.argv
args = argv[argv.index("--") + 1:] if "--" in argv else []
if len(args) < 2:
    raise RuntimeError("Usage: blender --background --python script.py -- <spec.json> <out.mp4>")
spec_path, out_mp4 = Path(args[0]), Path(args[1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

fps = int(spec.get("fps") or 18)
duration = max(30.0, min(60.0, float(spec.get("duration") or 40.0)))
total_frames = max(1, int(round(duration * fps)))
width = int(spec.get("width") or 720)
height = int(spec.get("height") or 1280)
chars = spec.get("characters") or []
scenes = spec.get("scenes") or []
target_budget_sec = float(os.environ.get("BLENDER_TARGET_SECONDS") or (42.0 * 60.0))


def hex_to_rgba(hex_str, alpha=1.0):
    h = (hex_str or "#1A2234").lstrip("#")
    if len(h) != 6:
        h = "1A2234"
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    lin = lambda c: ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    return (lin(r), lin(g), lin(b), alpha)


def make_mat(name, color_hex, roughness=0.45, metallic=0.0, emission_strength=0.0, emission_hex=None, bump_strength=0.08):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    rgba = hex_to_rgba(color_hex, 1.0)
    em_rgba = hex_to_rgba(emission_hex or color_hex, 1.0)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = metallic
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = em_rgba
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
        if bump_strength > 0.0 and "Normal" in bsdf.inputs:
            tex_coord = nt.nodes.new("ShaderNodeTexCoord")
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 26.0
            noise.inputs["Detail"].default_value = 4.0
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = bump_strength
            bump.inputs["Distance"].default_value = 0.015
            nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
            nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def set_mat_color(mat, color_hex, emission_strength=None, emission_hex=None):
    if not mat or not mat.use_nodes:
        return
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    rgba = hex_to_rgba(color_hex, 1.0)
    em_rgba = hex_to_rgba(emission_hex or color_hex, 1.0)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = em_rgba
        if emission_strength is not None and "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength


def detect_time_of_day(text, setting):
    t = (text or "").lower()
    if any(k in t for k in ("sunset", "dusk", "sundown", "golden hour", "evening", "orange sky", "gold")):
        return "sunset"
    if any(k in t for k in ("night", "midnight", "moon", "stars", "dark", "reaper", "death")):
        return "night"
    if any(k in t for k in ("sunrise", "morning", "day", "noon", "sunny", "school")):
        return "day"
    return "night" if setting in ("night", "space") else ("sunset" if setting in ("street", "beach") else "day")


def detect_items(text):
    t = (text or "").lower()
    found = set()
    mapping = {
        "wings": ("wing", "wings", "angel", "fly", "flying", "halo", "crown"),
        "cloak": ("cloak", "cape", "hood", "hoodie", "robe", "reaper", "shadow", "death"),
        "jacket": ("jacket", "coat", "sweater", "cardigan", "blazer"),
        "house": ("house", "home", "cabin", "cottage", "mansion", "door", "room", "apartment", "building", "rooftop", "school"),
        "car": ("car", "truck", "van", "drive", "driving", "road", "street", "headlight", "crosswalk"),
        "cake": ("cake", "birthday", "candle", "candles", "party"),
        "coffin": ("coffin", "casket", "golden coffin"),
        "book": ("book", "scroll", "page", "name", "age"),
        "sword": ("sword", "blade", "golden sword"),
        "hourglass": ("hourglass", "sand", "time", "grain", "grains"),
    }
    for key, words in mapping.items():
        if any(re.search(r"\b" + re.escape(w) + r"\b", t) for w in words):
            found.add(key)
    return found


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def configure_color_management(scn):
    try:
        view_prop = scn.view_settings.bl_rna.properties["view_transform"]
        available = [e.identifier for e in view_prop.enum_items]
        for pref in ("AgX", "Filmic", "Standard"):
            if pref in available:
                scn.view_settings.view_transform = pref
                break
        scn.view_settings.exposure = 0.15
    except Exception:
        pass


configure_color_management(scene)


def pick_eevee():
    names = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    for want in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        if want in names:
            return want
    return None


samples_val = int(os.environ.get("BLENDER_SAMPLES") or "12")
_eevee = pick_eevee()
if _eevee:
    scene.render.engine = _eevee
    try:
        scene.eevee.taa_render_samples = samples_val
    except Exception:
        pass
    print("RENDER ENGINE:", _eevee, "| SAMPLES:", samples_val, flush=True)
else:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = max(6, min(samples_val, 24))
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 3
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.transmission_bounces = 1
    scene.cycles.transparent_max_bounces = 3
    print("RENDER ENGINE: CYCLES | SAMPLES:", scene.cycles.samples, flush=True)

scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.compression = 15
scene.render.resolution_x = width
scene.render.resolution_y = height
scene.render.resolution_percentage = 100
scene.frame_start = 1
scene.frame_end = total_frames

world = bpy.data.worlds.new("DynamicStoryWorld3D")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs["Color"].default_value = (0.12, 0.10, 0.18, 1.0)
    bg.inputs["Strength"].default_value = 0.95

cam_data = bpy.data.cameras.new("MainCamera")
cam_data.lens = 38.0
cam_obj = bpy.data.objects.new("MainCamera", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

key_data = bpy.data.lights.new("KeyLight", type="AREA")
key_data.energy = 620.0
key_data.color = (1.0, 0.90, 0.72)
key_data.size = 4.8
key_obj = bpy.data.objects.new("KeyLight", key_data)
scene.collection.objects.link(key_obj)
key_obj.location = (2.6, -3.5, 4.5)
key_obj.rotation_euler = (Vector((0.0, 0.0, 1.2)) - key_obj.location).to_track_quat("-Z", "Y").to_euler()

rim_data = bpy.data.lights.new("RimLight", type="SPOT")
rim_data.energy = 460.0
rim_data.color = (1.0, 0.64, 0.36)
rim_data.spot_size = math.radians(82)
rim_obj = bpy.data.objects.new("RimLight", rim_data)
scene.collection.objects.link(rim_obj)
rim_obj.location = (-3.2, -2.2, 3.9)
rim_obj.rotation_euler = (Vector((0.0, 0.0, 1.2)) - rim_obj.location).to_track_quat("-Z", "Y").to_euler()

tod_palettes = {
    "sunset": {
        "floor": "#4D342C",
        "sky": "#E5733E",
        "sun_color": (1.0, 0.54, 0.24),
        "sun_energy": 660.0,
        "glow": "#FFB74D",
    },
    "night": {
        "floor": "#1A2033",
        "sky": "#0D1326",
        "sun_color": (0.48, 0.68, 1.0),
        "sun_energy": 240.0,
        "glow": "#FFD54F",
    },
    "day": {
        "floor": "#415A43",
        "sky": "#64A8D4",
        "sun_color": (1.0, 0.96, 0.86),
        "sun_energy": 580.0,
        "glow": "#FFF59D",
    },
}

floor_mat = make_mat("FloorMat", "#4D342C", roughness=0.58, bump_strength=0.12)
sky_mat = make_mat("SkyMat", "#E5733E", roughness=0.82, bump_strength=0.0)
glow_mat = make_mat("GlowMat", "#FFB74D", roughness=0.2, emission_strength=4.5, bump_strength=0.0)
gold_mat = make_mat("GoldMat", "#F5B82E", roughness=0.24, metallic=0.90, emission_strength=0.45, bump_strength=0.04)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, -0.15))
floor = bpy.context.active_object
floor.scale = (16.0, 12.0, 0.3)
floor.data.materials.append(floor_mat)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 4.6, 2.6))
sky = bpy.context.active_object
sky.scale = (18.0, 0.3, 8.0)
sky.data.materials.append(sky_mat)

house_parts = []
house_mat = make_mat("HouseWallMat", "#6B4436", roughness=0.62, bump_strength=0.14)
roof_mat = make_mat("HouseRoofMat", "#2C3044", roughness=0.58, bump_strength=0.10)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-2.5, 2.5, 1.25))
h_body = bpy.context.active_object
h_body.scale = (2.4, 1.8, 2.5)
h_body.data.materials.append(house_mat)
house_parts.append(h_body)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-2.5, 2.5, 2.55))
h_ledge = bpy.context.active_object
h_ledge.scale = (2.6, 1.95, 0.14)
h_ledge.data.materials.append(roof_mat)
house_parts.append(h_ledge)

for wx in (-3.1, -2.5, -1.9):
    for wz in (0.9, 1.75):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(wx, 1.58, wz))
        win = bpy.context.active_object
        win.scale = (0.42, 0.08, 0.52)
        win.data.materials.append(glow_mat)
        house_parts.append(win)

car_parts = []
car_mat = make_mat("CarBodyMat", "#2B6CB0", roughness=0.30, metallic=0.35, bump_strength=0.03)
cabin_mat = make_mat("CarCabinMat", "#1A2234", roughness=0.18, bump_strength=0.0)
wheel_mat = make_mat("CarWheelMat", "#0E1015", roughness=0.78, bump_strength=0.12)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.4, 1.6, 0.45))
c_base = bpy.context.active_object
c_base.scale = (2.1, 1.05, 0.45)
c_base.data.materials.append(car_mat)
car_parts.append(c_base)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.35, 1.6, 0.86))
c_cab = bpy.context.active_object
c_cab.scale = (1.2, 0.9, 0.42)
c_cab.data.materials.append(cabin_mat)
car_parts.append(c_cab)

for wx in (1.7, 3.0):
    for wy in (1.05, 2.15):
        bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.23, depth=0.14, location=(wx, wy, 0.23), rotation=(math.radians(90), 0.0, 0.0))
        wh = bpy.context.active_object
        wh.data.materials.append(wheel_mat)
        car_parts.append(wh)

for hy in (1.3, 1.9):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.32, hy, 0.48))
    hl = bpy.context.active_object
    hl.scale = (0.08, 0.2, 0.15)
    hl.data.materials.append(glow_mat)
    car_parts.append(hl)

cake_parts = []
frosting_mat = make_mat("CakeFrostingMat", "#F7FAFC", roughness=0.36, bump_strength=0.06)
candle_mat = make_mat("CandleFlameMat", "#FFD54F", roughness=0.1, emission_strength=6.0, bump_strength=0.0)
bpy.ops.mesh.primitive_cylinder_add(vertices=22, radius=0.55, depth=0.35, location=(0.0, -1.6, 0.85))
c_tier = bpy.context.active_object
c_tier.data.materials.append(frosting_mat)
cake_parts.append(c_tier)
for k in range(6):
    ang = (2.0 * math.pi * k) / 6.0
    cx, cy = 0.32 * math.cos(ang), -1.6 + 0.32 * math.sin(ang)
    bpy.ops.mesh.primitive_cylinder_add(vertices=10, radius=0.03, depth=0.22, location=(cx, cy, 1.12))
    cndl = bpy.context.active_object
    cndl.data.materials.append(make_mat(f"CandleMat_{k}", "#63B3ED", roughness=0.38, bump_strength=0.04))
    cake_parts.append(cndl)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=10, ring_count=8, radius=0.055, location=(cx, cy, 1.26))
    flm = bpy.context.active_object
    flm.data.materials.append(candle_mat)
    cake_parts.append(flm)

coffin_parts = []
coffin_wood_mat = make_mat("CoffinWoodMat", "#D97706", roughness=0.34, metallic=0.25, bump_strength=0.10)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -1.3, 0.45))
cf_box = bpy.context.active_object
cf_box.scale = (0.95, 1.9, 0.65)
cf_box.data.materials.append(coffin_wood_mat)
coffin_parts.append(cf_box)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -1.3, 0.8))
cf_trim = bpy.context.active_object
cf_trim.scale = (1.0, 1.95, 0.08)
cf_trim.data.materials.append(gold_mat)
coffin_parts.append(cf_trim)

book_parts = []
book_cover_mat = make_mat("BookCoverMat", "#B83227", roughness=0.40, bump_strength=0.08)
book_page_mat = make_mat("BookPageMat", "#FFFBEB", roughness=0.52, emission_strength=0.3, bump_strength=0.05)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -1.8, 1.45))
bk_cov = bpy.context.active_object
bk_cov.scale = (0.95, 0.1, 1.2)
bk_cov.data.materials.append(book_cover_mat)
book_parts.append(bk_cov)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -1.84, 1.45))
bk_pg = bpy.context.active_object
bk_pg.scale = (0.85, 0.06, 1.08)
bk_pg.data.materials.append(book_page_mat)
book_parts.append(bk_pg)

sword_parts = []
blade_mat = make_mat("SwordBladeMat", "#FFE066", roughness=0.16, metallic=0.92, emission_strength=2.2, bump_strength=0.02)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.85, -1.5, 1.5))
sw_bl = bpy.context.active_object
sw_bl.scale = (0.12, 0.05, 1.35)
sw_bl.data.materials.append(blade_mat)
sword_parts.append(sw_bl)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.85, -1.5, 0.82))
sw_gd = bpy.context.active_object
sw_gd.scale = (0.42, 0.08, 0.08)
sw_gd.data.materials.append(gold_mat)
sword_parts.append(sw_gd)

hourglass_parts = []
sand_mat = make_mat("SandMat", "#F6AD55", roughness=0.45, emission_strength=0.5, bump_strength=0.06)
bpy.ops.mesh.primitive_cylinder_add(vertices=18, radius=0.48, depth=0.1, location=(0.0, -1.7, 1.0))
hg_b = bpy.context.active_object
hg_b.data.materials.append(gold_mat)
hourglass_parts.append(hg_b)
bpy.ops.mesh.primitive_cylinder_add(vertices=18, radius=0.48, depth=0.1, location=(0.0, -1.7, 2.1))
hg_t = bpy.context.active_object
hg_t.data.materials.append(gold_mat)
hourglass_parts.append(hg_t)
bpy.ops.mesh.primitive_cone_add(vertices=18, radius1=0.36, radius2=0.04, depth=0.45, location=(0.0, -1.7, 1.32))
hg_s = bpy.context.active_object
hg_s.data.materials.append(sand_mat)
hourglass_parts.append(hg_s)

prop_groups = {
    "cake": cake_parts,
    "coffin": coffin_parts,
    "book": book_parts,
    "sword": sword_parts,
    "hourglass": hourglass_parts,
}


def set_hidden(objs, hidden, frame):
    for o in objs:
        o.hide_render = hidden
        o.hide_viewport = hidden
        o.keyframe_insert(data_path="hide_render", frame=frame)
        o.keyframe_insert(data_path="hide_viewport", frame=frame)


slots = {2: [-1.05, 1.05], 3: [-1.65, 0.0, 1.65]}.get(len(chars), [-1.05, 1.05])
char_rigs = []
for idx, ch in enumerate(chars[:3]):
    x_pos = slots[idx % len(slots)]
    ch_items = set(ch.get("items") or []) | detect_items(" ".join(str(v) for v in ch.values() if isinstance(v, str)))
    is_reaper = ("cloak" in ch_items) or any(k in (ch.get("name") or "").lower() for k in ("death", "reaper", "shadow"))
    is_angel = ("wings" in ch_items) or ("angel" in (ch.get("name") or "").lower())

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, 0.0, 1.1))
    torso = bpy.context.active_object
    torso.scale = (0.60, 0.35, 0.72)
    torso.data.materials.append(make_mat(f"TorsoMat_{idx}", "#F8FAFC" if is_angel else ch.get("shirt", "#457B9D"), roughness=0.50, bump_strength=0.08))

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, -0.02, 1.12))
    jacket = bpy.context.active_object
    jacket.scale = (0.68, 0.42, 0.76)
    jacket.data.materials.append(make_mat(f"JacketMat_{idx}", "#2B2D42", roughness=0.44, bump_strength=0.09))

    bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=0.72, radius2=0.36, depth=1.35, location=(x_pos, 0.16, 1.05), rotation=(math.radians(10), 0.0, math.radians(30)))
    cloak = bpy.context.active_object
    cloak.data.materials.append(make_mat(f"CloakMat_{idx}", "#11131A", roughness=0.70, bump_strength=0.12))

    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.42, location=(x_pos, 0.04, 1.82))
    hood = bpy.context.active_object
    hood.scale = (1.05, 1.1, 1.12)
    hood.data.materials.append(make_mat(f"HoodMat_{idx}", "#0D0F15", roughness=0.72, bump_strength=0.12))

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, 0.0, 1.76))
    head = bpy.context.active_object
    head.scale = (0.52, 0.52, 0.52)
    head.data.materials.append(make_mat(f"HeadMat_{idx}", "#090A0E" if is_reaper else ch.get("skin", "#E0AC69"), roughness=0.42, bump_strength=0.05))

    hair_parts = []
    hair_mat = make_mat(f"HairMat_{idx}", "#111217" if is_reaper else ch.get("hair", "#1A1A1A"), roughness=0.55, bump_strength=0.10)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos, 0.03, 2.04))
    hair = bpy.context.active_object
    hair.scale = (0.58, 0.58, 0.24 if ch.get("hair_style") != "long" else 0.48)
    hair.data.materials.append(hair_mat)
    hair_parts.append(hair)

    for bx_off, rot_z in ((-0.18, -0.15), (0.0, 0.0), (0.18, 0.15)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + bx_off, -0.25, 1.90), rotation=(0.0, 0.0, rot_z))
        bang = bpy.context.active_object
        bang.scale = (0.12, 0.06, 0.24 if ch.get("hair_style") != "long" else 0.36)
        bang.data.materials.append(hair_mat)
        hair_parts.append(bang)

    halo = None
    if is_angel:
        bpy.ops.mesh.primitive_torus_add(major_radius=0.34, minor_radius=0.04, location=(x_pos, 0.0, 2.38))
        halo = bpy.context.active_object
        halo.data.materials.append(make_mat(f"HaloMat_{idx}", "#FFD54F", roughness=0.2, emission_strength=4.0, bump_strength=0.02))

    legs = {}
    for side, lx in (("L", -0.15), ("R", 0.15)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + lx, 0.0, 0.38))
        leg = bpy.context.active_object
        leg.scale = (0.24, 0.30, 0.74)
        leg.data.materials.append(make_mat(f"LegMat_{idx}_{side}", ch.get("pants", "#264653"), roughness=0.66, bump_strength=0.08))
        legs[side] = leg

    arms = {}
    for side, ax in (("L", -0.42), ("R", 0.42)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + ax, 0.0, 1.1))
        arm = bpy.context.active_object
        arm.scale = (0.22, 0.26, 0.66)
        arm.data.materials.append(make_mat(f"ArmMat_{idx}_{side}", "#F8FAFC" if is_angel else ch.get("shirt", "#457B9D"), roughness=0.52, bump_strength=0.07))
        arms[side] = arm

    wings = []
    wing_mat = make_mat(f"WingMat_{idx}", "#1A1B22" if is_reaper else "#FFFBEB", roughness=0.36, emission_strength=0.15 if is_reaper else 0.8, bump_strength=0.06)
    for side, wx, rot_y in (("L", -0.75, math.radians(-30)), ("R", 0.75, math.radians(30))):
        for ly, lz, lscale in ((0.24, 1.42, 1.0), (0.28, 1.18, 0.82)):
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + wx, ly, lz), rotation=(0.0, rot_y, 0.0))
            wg = bpy.context.active_object
            wg.scale = (0.95 * lscale, 0.07, 0.32 * lscale)
            wg.data.materials.append(wing_mat)
            wings.append(wg)

    eye_col = "#FF2A2A" if is_reaper else "#FFFFFF"
    eye_em = 4.5 if is_reaper else 0.6
    eye_mat = make_mat(f"EyeMat_{idx}", eye_col, roughness=0.2, emission_strength=eye_em, bump_strength=0.0)
    for ox in (-0.11, 0.11):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x_pos + ox, -0.27, 1.79))
        eye = bpy.context.active_object
        eye.scale = (0.10, 0.04, 0.08)
        eye.data.materials.append(eye_mat)

    char_rigs.append({
        "torso": torso, "jacket": jacket, "cloak": cloak, "hood": hood,
        "head": head, "hair": hair, "hair_parts": hair_parts, "halo": halo,
        "legs": legs, "arms": arms, "wings": wings,
        "base_x": x_pos, "items": ch_items, "is_reaper": is_reaper, "is_angel": is_angel,
    })

scene_list = scenes or [{"setting": "night", "start": 0.0, "end": duration, "lines": []}]
cam_presets = [
    ((0.0, -5.8, 1.95), (0.0, 0.0, 1.45)),
    ((-1.15, -3.7, 1.90), (-0.55, 0.0, 1.65)),
    ((1.15, -3.7, 1.90), (0.55, 0.0, 1.65)),
    ((0.0, -4.3, 1.12), (0.0, 0.0, 1.68)),
]

for si, sc in enumerate(scene_list):
    f_sc = max(1, min(total_frames, int(round(float(sc.get("start", 0.0)) * fps)) + 1))
    f_next = max(f_sc + 1, min(total_frames, int(round(float(sc.get("end", duration)) * fps))))
    sc_text = " ".join(
        [str(sc.get("setting") or ""), str(sc.get("time_of_day") or ""), str(spec.get("title") or "")]
        + [str(ln.get("text") or "") for ln in (sc.get("lines") or [])]
    )
    tod = sc.get("time_of_day") if sc.get("time_of_day") in tod_palettes else detect_time_of_day(sc_text, sc.get("setting", "night"))
    pal = tod_palettes.get(tod, tod_palettes["night"])

    set_mat_color(floor_mat, pal["floor"])
    floor_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].keyframe_insert("default_value", frame=f_sc)
    set_mat_color(sky_mat, pal["sky"])
    sky_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].keyframe_insert("default_value", frame=f_sc)
    set_mat_color(glow_mat, pal["glow"], emission_strength=4.5)
    glow_mat.node_tree.nodes.get("Principled BSDF").inputs["Emission Color"].keyframe_insert("default_value", frame=f_sc)

    key_data.color = pal["sun_color"]
    key_data.energy = pal["sun_energy"]
    key_data.keyframe_insert(data_path="color", frame=f_sc)
    key_data.keyframe_insert(data_path="energy", frame=f_sc)

    sc_items = set(sc.get("items") or []) | detect_items(sc_text)
    set_hidden(house_parts, "house" not in sc_items, f_sc)
    set_hidden(car_parts, "car" not in sc_items, f_sc)
    for p_key, p_objs in prop_groups.items():
        set_hidden(p_objs, p_key not in sc_items, f_sc)

    for rig in char_rigs:
        combined = rig["items"] | sc_items
        set_hidden([rig["jacket"]], "jacket" not in combined, f_sc)
        set_hidden([rig["cloak"], rig["hood"]], not (rig["is_reaper"] or "cloak" in combined), f_sc)
        set_hidden(rig["wings"], not (rig["is_angel"] or "wings" in combined), f_sc)
        if rig["halo"] is not None:
            set_hidden([rig["halo"]], not rig["is_angel"], f_sc)

    c_loc, c_tgt = cam_presets[si % len(cam_presets)]
    cam_obj.location = c_loc
    cam_obj.rotation_euler = (Vector(c_tgt) - Vector(c_loc)).to_track_quat("-Z", "Y").to_euler()
    cam_obj.keyframe_insert(data_path="location", frame=f_sc)
    cam_obj.keyframe_insert(data_path="rotation_euler", frame=f_sc)

    drift_loc = (c_loc[0] * 0.85, c_loc[1] + 0.55, c_loc[2] + 0.08)
    cam_obj.location = drift_loc
    cam_obj.rotation_euler = (Vector(c_tgt) - Vector(drift_loc)).to_track_quat("-Z", "Y").to_euler()
    cam_obj.keyframe_insert(data_path="location", frame=f_next)
    cam_obj.keyframe_insert(data_path="rotation_euler", frame=f_next)

for idx, rig in enumerate(char_rigs):
    bx = rig["base_x"]
    extra_parts = tuple(rig["hair_parts"]) + ((rig["halo"],) if rig["halo"] else ()) + ((rig["hood"],),)
    for part in (rig["torso"], rig["jacket"], rig["cloak"], rig["head"]) + extra_parts + tuple(rig["wings"]):
        part.location.x = bx + (part.location.x - bx)
        part.keyframe_insert(data_path="location", frame=1)
    rig["arms"]["L"].location.x = bx - 0.42
    rig["arms"]["R"].location.x = bx + 0.42
    rig["arms"]["L"].keyframe_insert(data_path="location", frame=1)
    rig["arms"]["R"].keyframe_insert(data_path="location", frame=1)

    phase = idx * 6
    for f in range(1, total_frames + 1, max(1, fps // 2)):
        wave_t = (f + phase) * 0.25
        bob = 0.04 * math.sin(wave_t)
        for p_name, base_z in (("torso", 1.1), ("jacket", 1.12), ("cloak", 1.05), ("head", 1.76), ("hair", 2.04), ("hood", 1.82)):
            rig[p_name].location.z = base_z + bob
            rig[p_name].keyframe_insert(data_path="location", frame=f)

        rig["arms"]["L"].rotation_euler.x = math.radians(10.0 * math.sin(wave_t))
        rig["arms"]["R"].rotation_euler.x = math.radians(-10.0 * math.sin(wave_t))
        rig["arms"]["L"].keyframe_insert(data_path="rotation_euler", frame=f)
        rig["arms"]["R"].keyframe_insert(data_path="rotation_euler", frame=f)

        rig["legs"]["L"].rotation_euler.x = math.radians(-8.0 * math.sin(wave_t))
        rig["legs"]["R"].rotation_euler.x = math.radians(8.0 * math.sin(wave_t))
        rig["legs"]["L"].keyframe_insert(data_path="rotation_euler", frame=f)
        rig["legs"]["R"].keyframe_insert(data_path="rotation_euler", frame=f)

        for wi, wg in enumerate(rig["wings"]):
            flap = math.radians(14.0 * math.sin(wave_t * 1.4 + wi))
            wg.rotation_euler.y = (math.radians(-30) if wi < 2 else math.radians(30)) + (flap if wi < 2 else -flap)
            wg.keyframe_insert(data_path="rotation_euler", frame=f)

for li_global, (sc, ln) in enumerate(
    (sc, ln) for sc in scene_list for ln in sc.get("lines", [])
):
    who = int(ln.get("who", 0)) % max(1, len(char_rigs))
    rig = char_rigs[who]
    f0 = max(1, int(round(float(ln.get("start", 0.0)) * fps)))
    f1 = max(f0 + 1, int(round(float(ln.get("end", f0 / fps + 1.0)) * fps)))
    mid = (f0 + f1) // 2
    act = ln.get("action", "idle")

    sp_x = rig["torso"].location.x
    if li_global % 2 == 0:
        cu_loc = (sp_x * 0.65, -3.1, 1.88)
        cu_tgt = (sp_x, 0.0, 1.74)
    else:
        cu_loc = (sp_x + (0.85 if sp_x <= 0 else -0.85), -3.6, 1.55)
        cu_tgt = (sp_x * 0.5, 0.0, 1.45)
    cam_obj.location = cu_loc
    cam_obj.rotation_euler = (Vector(cu_tgt) - Vector(cu_loc)).to_track_quat("-Z", "Y").to_euler()
    cam_obj.keyframe_insert(data_path="location", frame=f0)
    cam_obj.keyframe_insert(data_path="rotation_euler", frame=f0)

    rig["head"].rotation_euler.x = math.radians(-9)
    rig["head"].rotation_euler.z = math.radians(8 if li_global % 2 == 0 else -8)
    rig["head"].keyframe_insert(data_path="rotation_euler", frame=mid)
    rig["head"].rotation_euler.x = 0.0
    rig["head"].rotation_euler.z = 0.0
    rig["head"].keyframe_insert(data_path="rotation_euler", frame=f1)

    if act == "jump":
        antic = max(1, f0 - 2)
        for p_name, base_z in (("torso", 1.1), ("jacket", 1.12), ("cloak", 1.05), ("head", 1.76), ("hair", 2.04), ("hood", 1.82)):
            obj = rig[p_name]
            obj.location.z = base_z - 0.07
            obj.keyframe_insert(data_path="location", frame=antic)
            obj.location.z = base_z + 0.55
            obj.keyframe_insert(data_path="location", frame=mid)
            obj.location.z = base_z
            obj.keyframe_insert(data_path="location", frame=f1)
        rig["arms"]["L"].rotation_euler.y = math.radians(120)
        rig["arms"]["R"].rotation_euler.y = math.radians(-120)
        rig["arms"]["L"].keyframe_insert(data_path="rotation_euler", frame=mid)
        rig["arms"]["R"].keyframe_insert(data_path="rotation_euler", frame=mid)
        rig["arms"]["L"].rotation_euler.y = 0.0
        rig["arms"]["R"].rotation_euler.y = 0.0
        rig["arms"]["L"].keyframe_insert(data_path="rotation_euler", frame=f1)
        rig["arms"]["R"].keyframe_insert(data_path="rotation_euler", frame=f1)
    elif act == "wave":
        arm = rig["arms"]["R"]
        arm.rotation_euler.y = 0.0
        arm.keyframe_insert(data_path="rotation_euler", frame=f0)
        arm.rotation_euler.y = math.radians(-150)
        arm.keyframe_insert(data_path="rotation_euler", frame=mid)
        arm.rotation_euler.y = 0.0
        arm.keyframe_insert(data_path="rotation_euler", frame=f1)
    elif act == "shake":
        bx = rig["torso"].location.x
        for step_f, dx in ((f0, -0.22), (mid, 0.22), (f1, 0.0)):
            for p_name in ("torso", "jacket", "cloak", "head", "hair", "hood"):
                rig[p_name].location.x = bx + dx
                rig[p_name].keyframe_insert(data_path="location", frame=step_f)
    elif act == "point":
        arm = rig["arms"]["R"]
        arm.rotation_euler.y = math.radians(-90)
        arm.keyframe_insert(data_path="rotation_euler", frame=mid)
        arm.rotation_euler.y = 0.0
        arm.keyframe_insert(data_path="rotation_euler", frame=f1)
    elif act == "walk":
        bx = rig["torso"].location.x
        shift = -0.55 if bx > 0 else 0.55
        for p_name in ("torso", "jacket", "cloak", "head", "hair", "hood"):
            rig[p_name].location.x = bx + shift
            rig[p_name].keyframe_insert(data_path="location", frame=f1)
        rig["arms"]["L"].location.x = bx - 0.42 + shift
        rig["arms"]["R"].location.x = bx + 0.42 + shift
        rig["arms"]["L"].keyframe_insert(data_path="location", frame=f1)
        rig["arms"]["R"].keyframe_insert(data_path="location", frame=f1)
        rig["legs"]["L"].rotation_euler.x = math.radians(28)
        rig["legs"]["R"].rotation_euler.x = math.radians(-28)
        rig["legs"]["L"].keyframe_insert(data_path="rotation_euler", frame=mid)
        rig["legs"]["R"].keyframe_insert(data_path="rotation_euler", frame=mid)
        rig["legs"]["L"].rotation_euler.x = 0.0
        rig["legs"]["R"].rotation_euler.x = 0.0
        rig["legs"]["L"].keyframe_insert(data_path="rotation_euler", frame=f1)
        rig["legs"]["R"].keyframe_insert(data_path="rotation_euler", frame=f1)


def render_within_budget(tmp_path):
    """Render frames while pacing samples/resolution if projected runtime nears 45-min budget."""
    start_t = time.monotonic()
    for f in range(1, total_frames + 1):
        scene.frame_set(f)
        scene.render.filepath = str(tmp_path / f"frame_{f:04d}.png")
        bpy.ops.render.render(write_still=True)

        elapsed = time.monotonic() - start_t
        rem_frames = total_frames - f
        rem_budget = max(1.0, target_budget_sec - elapsed)
        if rem_frames > 0:
            avg_per_frame = elapsed / max(1, f)
            projected_rem = avg_per_frame * rem_frames
            if projected_rem > rem_budget:
                if _eevee:
                    try:
                        cur = int(scene.eevee.taa_render_samples)
                        if cur > 4:
                            scene.eevee.taa_render_samples = max(4, cur - 3)
                    except Exception:
                        pass
                else:
                    try:
                        cur = int(scene.cycles.samples)
                        if cur > 4:
                            scene.cycles.samples = max(4, cur - 3)
                    except Exception:
                        pass
                if projected_rem > rem_budget * 1.35 and scene.render.resolution_percentage > 75:
                    scene.render.resolution_percentage = max(75, scene.render.resolution_percentage - 15)
                print(
                    f"BUDGET PACE @ frame {f}/{total_frames}: elapsed={elapsed:.1f}s "
                    f"proj_rem={projected_rem:.1f}s budget_rem={rem_budget:.1f}s "
                    f"res={scene.render.resolution_percentage}%",
                    flush=True,
                )


with tempfile.TemporaryDirectory() as tmpdir:
    tmp_path = Path(tmpdir)
    render_within_budget(tmp_path)
    rendered_frames = sorted(tmp_path.glob("frame_*.png"))
    print("RENDERED PNG FRAMES:", len(rendered_frames), flush=True)
    if not rendered_frames:
        raise RuntimeError(f"Blender rendered 0 PNG frames into {tmp_path}")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    enc = subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "warning",
            "-framerate", str(fps), "-i", str(tmp_path / "frame_%04d.png"),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(out_mp4),
        ],
        capture_output=True,
        text=True,
    )
    if enc.returncode != 0 or not out_mp4.exists() or out_mp4.stat().st_size == 0:
        raise RuntimeError(
            f"Inner ffmpeg failed (rc={enc.returncode}) or wrote empty {out_mp4}: {(enc.stderr or enc.stdout or '').strip()}"
        )
    print("WROTE 3D MP4:", out_mp4, out_mp4.stat().st_size, "bytes", flush=True)
'''


# ---------------------------------------------------------------- topic + 3D story script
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
    models = list(dict.fromkeys([m for m in [GROQ_MODEL, GROQ_FALLBACK_MODEL] if m]))
    if not models:
        raise RuntimeError("No valid Groq model configured. Set GROQ_MODEL or update GROQ_MODEL in run.py.")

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
                if r.status_code == 404 and "model_not_found" in r.text:
                    break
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
    """Ask Groq for a fresh 3D story prompt when topics.txt runs out."""
    prompt = ("Invent ONE fresh, viral, funny TikTok-style storybook premise for a 35-55 second 3D animated story. "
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
    log.info("topics.txt is used up - inventing a new 3D story prompt")
    return new_premise(recent_pool)


# ---------------------------------------------------------------- 3D story setup & audio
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
SKINS = ["#E0AC69", "#F5CBA7", "#C68642", "#8D5524", "#12141C"]
SHIRTS = ["#6B9AC4", "#D9A7A0", "#12141C", "#E07A5F", "#81B29A", "#F2CC8F"]
PANTS = ["#264653", "#3A3A5C", "#12141C", "#1D3557", "#444444"]
HAIRS = ["#12100E", "#E8C547", "#090A0F", "#6B3E26", "#B5532E"]


def detect_time_of_day(text, setting):
    t = (text or "").lower()
    if any(k in t for k in ("sunset", "dusk", "sundown", "golden hour", "evening", "gold")):
        return "sunset"
    if any(k in t for k in ("night", "midnight", "moon", "stars", "dark")):
        return "night"
    if any(k in t for k in ("sunrise", "morning", "day", "noon", "sunny")):
        return "day"
    return "night" if setting in ("night", "space") else ("sunset" if setting in ("street", "beach") else "day")


def detect_items(text):
    t = (text or "").lower()
    found = set()
    mapping = {
        "wings": ("wing", "wings", "angel", "fly", "flying", "halo", "crown"),
        "cloak": ("cloak", "cape", "hood", "hoodie", "robe", "reaper", "shadow", "death"),
        "jacket": ("jacket", "coat", "sweater", "cardigan", "blazer"),
        "house": ("house", "home", "cabin", "cottage", "mansion", "door", "room", "apartment", "building", "rooftop", "school"),
        "car": ("car", "truck", "van", "drive", "driving", "road", "street", "headlight", "crosswalk"),
        "cake": ("cake", "birthday", "candle", "candles", "party"),
        "coffin": ("coffin", "casket", "golden coffin"),
        "book": ("book", "scroll", "page", "name", "age"),
        "sword": ("sword", "blade", "golden sword"),
        "hourglass": ("hourglass", "sand", "time", "grain", "grains"),
    }
    for key, words in mapping.items():
        if any(re.search(r"\b" + re.escape(w) + r"\b", t) for w in words):
            found.add(key)
    return found


def read_custom_script():
    """Return raw custom script text if provided via SCRIPT or SCRIPT_FILE."""
    if CUSTOM_SCRIPT_TEXT.strip():
        return CUSTOM_SCRIPT_TEXT.strip()
    if CUSTOM_SCRIPT_FILE.strip():
        p = pathlib.Path(CUSTOM_SCRIPT_FILE.strip())
        if not p.is_absolute():
            p = ROOT / p
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
    return ""


def build_story_from_script(script_text):
    """Turn a user-written script into structured characters and 4 scenes."""
    sentences = [
        " ".join(s.split())
        for s in re.split(r"(?<=[.!?])\s+|\n+", script_text.strip())
        if len(s.strip()) > 2
    ]
    if not sentences:
        sentences = [script_text.strip()[:120]]

    # Keep spoken length in a 30-60s sweet spot (~95-120 words)
    selected, word_count = [], 0
    for s in sentences:
        words = s.split()
        if word_count + len(words) > 120 and selected:
            break
        selected.append(" ".join(words[:16]))
        word_count += min(len(words), 16)
    while word_count < 85 and len(selected) < 12:
        base = selected[len(selected) % len(sentences)]
        selected.append(base)
        word_count += len(base.split())

    lower_blob = script_text.lower()
    has_reaper = any(k in lower_blob for k in ("death", "reaper", "cloak", "hood", "hourglass", "coffin"))
    has_angel = any(k in lower_blob for k in ("angel", "wings", "halo", "sword", "book", "sky"))

    chars = [
        {
            "name": "Hero", "voice": "m1", "skin": "#E0AC69", "shirt": "#6B9AC4",
            "pants": "#264653", "hair": "#12100E", "hair_style": "short", "items": [],
        },
        {
            "name": "Shadow" if has_reaper else "Rival",
            "voice": "m2", "skin": "#12141C" if has_reaper else "#F5CBA7",
            "shirt": "#12141C", "pants": "#12141C", "hair": "#090A0F",
            "hair_style": "cap", "items": ["cloak"] if has_reaper else ["jacket"],
        },
    ]
    if has_angel:
        chars.append({
            "name": "Angel", "voice": "f1", "skin": "#F5CBA7", "shirt": "#F2CC8F",
            "pants": "#F2CC8F", "hair": "#E8C547", "hair_style": "long", "items": ["wings"],
        })

    # Partition lines across 4 scenes
    num_scenes = 4
    buckets = [[] for _ in range(num_scenes)]
    for idx, sent in enumerate(selected):
        b = min(num_scenes - 1, (idx * num_scenes) // max(1, len(selected)))
        if len(buckets[b]) >= 3:
            b = min(num_scenes - 1, b + 1)
        act_cycle = ("shake", "jump", "point", "wave", "walk", "idle")
        buckets[b].append({
            "who": idx % len(chars),
            "text": sent,
            "action": act_cycle[idx % len(act_cycle)],
        })

    scenes = []
    for si, lines in enumerate(buckets):
        if not lines:
            continue
        blob = " ".join(x["text"] for x in lines)
        tod = detect_time_of_day(blob + " " + script_text, SETTINGS[si % len(SETTINGS)])
        if si == 2 and has_angel:
            tod = "sunset"
        scenes.append({
            "setting": SETTINGS[si % len(SETTINGS)],
            "time_of_day": tod,
            "items": sorted(detect_items(blob)),
            "lines": lines,
        })

    first_line = selected[0]
    title = first_line[:80].rstrip(".!?") or "Custom 3D Story"
    return {
        "title": title,
        "description": script_text[:260],
        "tags": ["tiktokstory", "storybook", "3dstory", "animatedstory", "plottwist"],
        "characters": chars,
        "scenes": scenes,
    }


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
        props_raw = c.get("props") if isinstance(c.get("props"), list) else []
        extra_txt = " ".join(str(p) for p in props_raw) + " " + str(c.get("outfit") or "") + " " + name
        chars.append({
            "name": name, "voice": voice, "skin": col("skin", SKINS), "shirt": col("shirt", SHIRTS),
            "pants": col("pants", PANTS), "hair": col("hair", HAIRS), "hair_style": style,
            "items": sorted(detect_items(extra_txt)),
        })
    while len(chars) < 2:
        chars.append({
            "name": f"Pal{len(chars) + 1}", "voice": list(VOICE_MAP)[len(chars) % 4],
            "skin": SKINS[len(chars)], "shirt": SHIRTS[len(chars)], "pants": PANTS[len(chars)],
            "hair": HAIRS[len(chars)], "hair_style": HAIR_STYLES[len(chars) % 3], "items": [],
        })
    used = set()
    for ch in chars:
        if ch["voice"] in used:
            ch["voice"] = next(v for v in VOICE_MAP if v not in used)
        used.add(ch["voice"])
    by_name = {c["name"].lower(): i for i, c in enumerate(chars)}
    scenes = []
    for si, sc in enumerate((data.get("scenes") or [])[:4]):
        if not isinstance(sc, dict):
            continue
        setting = sc.get("setting") if sc.get("setting") in SETTINGS else SETTINGS[si % len(SETTINGS)]
        lines = []
        for ln in (sc.get("lines") or [])[:3]:
            if not isinstance(ln, dict):
                continue
            text = " ".join(str(ln.get("text") or "").split()[:16])
            if not text:
                continue
            who = by_name.get(str(ln.get("who") or "").strip().lower(), len(lines) % len(chars))
            action = ln.get("action") if ln.get("action") in ACTIONS else "idle"
            lines.append({"who": who, "text": text, "action": action})
        if lines:
            sc_blob = setting + " " + str(sc.get("time_of_day") or "") + " " + " ".join(
                (sc.get("props") if isinstance(sc.get("props"), list) else []) + [x["text"] for x in lines]
            )
            tod = sc.get("time_of_day") if sc.get("time_of_day") in ("sunset", "night", "day") else detect_time_of_day(sc_blob, setting)
            scenes.append({"setting": setting, "time_of_day": tod, "items": sorted(detect_items(sc_blob)), "lines": lines})
    if not scenes:
        raise ValueError("story has no scenes")
    return chars, scenes


def generate_story(premise):
    system_prompt = "You output valid JSON only. Put your entire JSON response directly in the message content."
    prompt = (
        "You write engaging, viral, funny TikTok-style storybook 3D animated stories (" + GENRE + ").\n"
        "Story prompt: " + premise + "\n"
        "Rules: 2 or 3 original characters, no brand names, no celebrities, no copyrighted characters, "
        "nothing violent, scary or adult. Use punchy, expressive American English storybook dialogue.\n"
        "Return ONLY a JSON object with these keys:\n"
        "\"title\": max 80 characters, no hashtags,\n"
        "\"description\": 2-3 sentences,\n"
        "\"tags\": list of 5-8 strings,\n"
        "\"characters\": list of 2-3 objects with keys name (short first name), voice (one of m1, m2, f1, f2, "
        "different for each character), skin, shirt, pants, hair (all hex colors like #AABBCC), "
        "hair_style (one of short, long, cap), and optional props (list from: wings, cloak, jacket),\n"
        "\"scenes\": list of 4 objects with keys setting (one of " + ", ".join(SETTINGS) + "), "
        "time_of_day (one of sunset, night, day), optional props (list from: house, car, wings, cloak, jacket, cake, coffin, book, sword, hourglass), "
        "and lines (2 or 3 objects with keys who (a character name), text (what they say in funny storybook style, 9-14 words), "
        "action (one of idle, wave, jump, shake, point, walk)).\n"
        "Honor any time of day, weather, clothing, or objects mentioned in the story prompt across the scenes and characters.\n"
        "Total spoken words across all scenes must be between 90 and 125 so the video runs roughly 35 to 55 seconds.\n"
        "Hook viewers immediately in scene one, escalate a silly mix-up quickly, and land a funny twist ending."
    )
    last = None
    for attempt in range(3):
        try:
            data = groq_chat(prompt, json_mode=True, max_tokens=2400, system_prompt=system_prompt)
            chars, scenes = clean_story(data)
            prem_items = detect_items(premise)
            prem_tod = detect_time_of_day(premise, scenes[0]["setting"])
            if prem_items:
                for sc in scenes:
                    sc["items"] = sorted(set(sc.get("items") or []) | prem_items)
                chars[0]["items"] = sorted(set(chars[0].get("items") or []) | (prem_items & {"wings", "cloak", "jacket"}))
            if any(k in premise.lower() for k in ("sunset", "night", "sunrise", "day")):
                for sc in scenes:
                    sc["time_of_day"] = prem_tod
            tags = [str(t) for t in (data.get("tags") or [])][:8] or ["tiktokstory", "storybook", "funny"]
            return {"title": str(data.get("title") or premise)[:90],
                    "description": str(data.get("description") or premise),
                    "tags": tags, "characters": chars, "scenes": scenes}
        except Exception as e:
            last = e
            log.warning("story attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"Could not get a valid story: {last}")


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


def _render_single_line(si, li, text, voice_key):
    mp3 = WORK / f"l{si}_{li}.mp3"
    wav = WORK / f"l{si}_{li}.wav"
    tts_line(text, voice_key, mp3)
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(mp3), "-ar", "24000", "-ac", "1",
            "-c:a", "pcm_s16le", str(wav),
        ],
        check=True,
    )
    return si, li, wav, duration(wav)


def build_story_audio(chars, scenes, out_wav):
    WORK.mkdir(exist_ok=True)
    sil = {}

    def sil_file(secs):
        key = f"{secs:.2f}"
        if key not in sil:
            p = WORK / f"sil_{key}.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-t", key, "-c:a", "pcm_s16le", str(p),
                ],
                check=True,
            )
            sil[key] = p
        return sil[key]

    tasks = []
    for si, sc in enumerate(scenes):
        for li, ln in enumerate(sc["lines"]):
            tasks.append((si, li, ln["text"], chars[ln["who"]]["voice"]))

    durations = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(_render_single_line, si, li, text, voice_key)
            for si, li, text, voice_key in tasks
        ]
        for fut in as_completed(futures):
            si, li, _wav, d = fut.result()
            durations[(si, li)] = d

    parts, t = [], 0.0
    for si, sc in enumerate(scenes):
        lead = 0.6 if si == 0 else 0.5
        sc["start"] = t
        parts.append(sil_file(lead))
        t += lead
        last_idx = len(sc["lines"]) - 1
        for li, ln in enumerate(sc["lines"]):
            if li == last_idx and li > 0:
                parts.append(sil_file(0.25))
                t += 0.25
            wav = WORK / f"l{si}_{li}.wav"
            d = durations[(si, li)]
            ln["start"], ln["end"] = t, t + d
            parts.append(wav)
            t += d
            pause = 0.28 if li == last_idx else 0.16
            parts.append(sil_file(pause))
            t += pause
    parts.append(sil_file(0.35))
    t += 0.35

    while t < 30.0 and scenes:
        pad_sc = scenes[-1]
        pad_wav = WORK / f"l{len(scenes) - 1}_{len(pad_sc['lines']) - 1}.wav"
        if pad_wav.exists():
            d = duration(pad_wav)
            parts.append(sil_file(0.25))
            t += 0.25
            parts.append(pad_wav)
            t += d
        else:
            break

    lst = WORK / "parts.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(lst),
            "-c", "copy", str(out_wav),
        ],
        check=True,
    )
    for si, sc in enumerate(scenes):
        sc["end"] = scenes[si + 1]["start"] if si + 1 < len(scenes) else t


# ---------------------------------------------------------------- ASS captions & Blender 3D render
def find_font():
    if os.path.exists("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        return "DejaVu Sans"
    if os.path.exists("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        return "Liberation Sans"
    return "DejaVu Sans"


def hexcol(h):
    h = h.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def cs_time(cs):
    cs = max(0, int(round(cs)))
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    s, c = divmod(r, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def ass_header():
    font = find_font()
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Pop,{font},68,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,50,50,370,1\n"
        f"Style: Draw,{font},20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def ev(layer, c0, c1, style, text):
    return f"Dialogue: {layer},{cs_time(c0)},{cs_time(c1)},{style},,0,0,0,,{text}"


def p_rect(w, h):
    return f"m 0 0 l {w:.0f} 0 {w:.0f} {h:.0f} 0 {h:.0f}"


def letterbox_events(total_cs):
    if not CINEMA_LETTERBOX:
        return []
    return [
        ev(70, 0, total_cs, "Draw", rf"{{\an7\pos(0,0)\p1\1c{hexcol('#050608')}\bord0\shad0}}" + p_rect(720, 210) + r"{\p0}"),
        ev(70, 0, total_cs, "Draw", rf"{{\an7\pos(0,1070)\p1\1c{hexcol('#050608')}\bord0\shad0}}" + p_rect(720, 210) + r"{\p0}"),
    ]


def caption_events(text, total):
    """Centered pop-in captions timed across the audio."""
    sanitized = re.sub(r"[\r\n\\]+", " ", text or "")
    words = re.findall(r"\S+", sanitized)
    chunks = [words[i:i + 2] for i in range(0, len(words), 2)]
    if not chunks:
        return []
    weights = [max(1, sum(len(w) for w in c)) for c in chunks]
    scale = total / max(1, sum(weights))
    lines, t = [], 0.0
    for c, w in zip(chunks, weights):
        dur = w * scale
        txt = " ".join(c).replace("{", "(").replace("}", ")")
        lines.append(ev(50, t * 100, (t + dur) * 100, "Pop",
                        r"{\fscx80\fscy80\t(0,110,\fscx100\fscy100)}" + txt))
        t += dur
    return lines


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
    total = max(30.0, min(60.0, duration(voice)))
    total_cs = int(round(total * 100))

    blender_exe = shutil.which(BLENDER_BIN) or (BLENDER_BIN if os.path.isfile(BLENDER_BIN) else None)
    if not blender_exe:
        raise RuntimeError(
            f"Blender binary '{BLENDER_BIN}' was not found. Install Blender and set BLENDER_BIN or PATH."
        )

    spec_path = WORK / "story_spec.json"
    spec_path.write_text(json.dumps({
        "title": story["title"],
        "duration": total,
        "fps": 18,
        "width": 720,
        "height": 1280,
        "characters": chars,
        "scenes": scenes,
    }, indent=2), encoding="utf-8")
    raw_3d = WORK / "render_3d.mp4"
    script_path = resolve_blender_script()
    subprocess.run(
        [blender_exe, "--background", "--python", str(script_path), "--", str(spec_path), str(raw_3d)],
        check=True,
    )
    if not raw_3d.exists() or raw_3d.stat().st_size == 0:
        raise RuntimeError(f"Blender output missing or empty: {raw_3d}")
    if not voice.exists() or voice.stat().st_size == 0:
        raise RuntimeError(f"Audio input missing or empty: {voice}")

    all_lines_text = " ".join(ln["text"] for sc in scenes for ln in sc["lines"])
    ass_lines = caption_events(all_lines_text, total) + letterbox_events(total_cs)
    (WORK / "captions.ass").write_text(ass_header() + "\n".join(ass_lines) + "\n", encoding="utf-8")

    mux_cmd = [
        "ffmpeg", "-y", "-loglevel", "warning", "-i", str(raw_3d), "-i", str(voice),
        "-t", f"{total:.2f}",
        "-vf", "ass=captions.ass", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out),
    ]
    try:
        subprocess.run(mux_cmd, check=True, cwd=str(WORK), capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        err_msg = (e.stderr or e.stdout or "").strip()
        log.error("Final ffmpeg muxing failed (exit %s): %s", e.returncode, err_msg)
        raise RuntimeError(f"ffmpeg failed with exit {e.returncode}: {err_msg or 'no stderr'}") from e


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

    merged_tags = list(dict.fromkeys(
        [str(t).lstrip("#").strip() for t in (meta.get("tags") or []) if str(t).strip()]
        + [t.lstrip("#") for t in trending_tags]
        + ["Shorts"]
    ))[:15]

    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": f"{meta['description']}\n\n{hashtag_line}",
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
    global DRY_RUN, PRIVACY, BG_MUSIC, FORCED_TOPIC, CUSTOM_SCRIPT_TEXT, CUSTOM_SCRIPT_FILE
    p = argparse.ArgumentParser(description="Daily YouTube Shorts 3D Blender generator & uploader")
    p.add_argument("--dry-run", action="store_true", default=DRY_RUN)
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], default=PRIVACY)
    p.add_argument("--music", default=BG_MUSIC, help="Optional background music audio file")
    p.add_argument("--topic", default=FORCED_TOPIC, help="Override topic selection for a single run")
    p.add_argument("--script", default=CUSTOM_SCRIPT_TEXT, help="Custom story narration text")
    p.add_argument("--script-file", default=CUSTOM_SCRIPT_FILE, help="Path to a text file containing a custom script")
    p.add_argument("--engine", choices=["blender"], default="blender")
    args = p.parse_args()
    DRY_RUN = args.dry_run
    PRIVACY = args.privacy
    BG_MUSIC = args.music
    FORCED_TOPIC = args.topic
    CUSTOM_SCRIPT_TEXT = args.script
    CUSTOM_SCRIPT_FILE = args.script_file


def main():
    parse_args()
    custom_script = read_custom_script()
    WORK.mkdir(exist_ok=True)
    video = WORK / "final.mp4"
    if custom_script:
        log.info("Using custom script (%d chars)", len(custom_script))
        meta = build_story_from_script(custom_script)
        topic_label = meta["title"]
    else:
        topic_label = pick_topic()
        log.info("Topic: %s", topic_label)
        meta = generate_story(topic_label)
    log.info("Title: %s", meta["title"])
    build_story(meta, video)
    if DRY_RUN:
        log.info("Dry run: video saved to %s (not uploaded, topic not marked used)", video)
        return
    upload(video, meta)
    if not custom_script:
        with open(ROOT / "used.txt", "a", encoding="utf-8") as f:
            f.write(topic_label + "\n")


if __name__ == "__main__":
    main()
