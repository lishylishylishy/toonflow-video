from io import BytesIO
import gc
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from google.oauth2.service_account import Credentials
import gspread
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
import streamlit as st

st.set_page_config(page_title="全自动视频合成中心", page_icon="🎞️", layout="wide")


# ==============================================================================
# ⚙️ 【全局自定义配置区】
# ==============================================================================
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"
CHARACTER_DIR = os.path.join("assets", "characters")

FONT_FILE_TITLE = "SUPERheavy.ttf"
FONT_FILE_BODY = "heavyPOP.ttf"

COLOR_TITLE_MAIN = (255, 255, 255)
COLOR_TITLE_HIGHLIGHT = (250, 204, 21)
COLOR_SUBTITLE = (220, 230, 245)
COLOR_THEME_PRIMARY = (56, 142, 245)
COLOR_THEME_ACCENT = (245, 166, 35)

TITLE_FONT_RATIO = 0.068
SUBTITLE_FONT_RATIO = 0.035
BUBBLE_FONT_RATIO = 0.040
CARD_FONT_RATIO = 0.040
TIMELINE_DESC_RATIO = 0.035

CAPTION_RATIO_LANDSCAPE = 0.024
CAPTION_RATIO_PORTRAIT = 0.015
CAPTION_MARGIN_V_RATIO = 0.015

CARD_ANIM_SPEED = 0.55
CARD_BOUNCE_AMP = 0.32
CARD_BREATH_PX = 0.0
CARD_TIMELINE_SPAN = 0.55

CHAR_ANIM_SPEED = 0.75
CHAR_BOUNCE_AMP = 0.35
CHAR_HEIGHT_RATIO = 0.88
CHAR_MARGIN_X_RATIO = 0.04
CHAR_OFFSET_Y_RATIO = 0.15
CHAR_SAFE_AREA_RATIO = 0.0

DEFAULT_VOICE_GAIN = 1.35
DEFAULT_SFX_VOLUME = 0.40
DEFAULT_BGM_VOLUME = 0.12
DEFAULT_KEN_BURNS = False


# ==============================================================================
# 💾 【跨页面持久化缓存与严格指纹同步】
# ==============================================================================
@st.cache_resource
def get_global_store() -> dict:
    return {
        "script_data": [],
        "bg_raw_cache": {},
        "px_video_cache": {},
        "px_offset_map": {},
        "visual_cache": {},
        "voice_cache": {},
        "sfx_cache": {},
        "sfx_final_cache": {},
        "final_rendered_mp4": None,
    }


_store = get_global_store()
_CACHE_DICT_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "voice_cache", "sfx_cache", "sfx_final_cache",
)

for _k in _CACHE_DICT_KEYS:
    _ss_val = st.session_state.get(_k)
    _st_val = _store.get(_k)
    if isinstance(_ss_val, dict) and _ss_val:
        if isinstance(_st_val, dict) and _st_val is not _ss_val:
            _st_val.clear()
            _st_val.update(_ss_val)
        else:
            _store[_k] = _ss_val
        st.session_state[_k] = _store[_k]
    elif isinstance(_st_val, dict):
        st.session_state[_k] = _st_val

if st.session_state.get("script_data"):
    _store["script_data"] = st.session_state["script_data"]
elif _store.get("script_data"):
    st.session_state["script_data"] = _store["script_data"]


def get_config(keys, default=""):
    for k in keys:
        if st.session_state.get(k):
            return st.session_state[k]
        try:
            if k in st.secrets and st.secrets[k]:
                return st.secrets[k]
        except Exception:
            pass
        if os.getenv(k):
            return os.getenv(k)
    return default


def fetch_motion_records() -> list[dict]:
    sheet_url = get_config(["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL)
    gcp_key = get_config(["GCP_SA_KEY", "gcp_sa_key"])
    creds_info = json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    ws = gspread.authorize(creds).open_by_url(sheet_url).worksheet(TAB_NAME_MOTION)
    all_values = ws.get_all_values()
    if not all_values or len(all_values) < 2:
        return []
    headers = [h.strip() for h in all_values[0]]
    return [
        {h: (row[idx] if idx < len(row) else "") for idx, h in enumerate(headers) if h}
        for row in all_values[1:]
        if any(cell.strip() for cell in row)
    ]


def sync_sheet_and_retag_caches() -> list[dict]:
    """严格按内容指纹（背景提示词/配音文字/背景音）重新映射缓存，修改过的行绝不沿用旧素材"""
    old_records = st.session_state.get("script_data") or _store.get("script_data") or []
    new_records = fetch_motion_records()

    vis_keys = ["bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache"]
    voice_keys = ["voice_cache"]
    sfx_keys = ["sfx_cache", "sfx_final_cache"]
    all_keys = vis_keys + voice_keys + sfx_keys

    if old_records:
        by_vis_text, by_voice_text, by_sfx_text = {}, {}, {}

        for old_idx, old_row in enumerate(old_records):
            bg_txt = str(old_row.get("背景提示词", "")).strip()
            voi_txt = str(old_row.get("配音文字", "")).strip()
            sfx_txt = str(old_row.get("背景音", "")).strip()

            bucket = {}
            for cname in all_keys:
                cdict = _store.get(cname) or st.session_state.get(cname) or {}
                if old_idx in cdict:
                    if cname == "voice_cache" and float(cdict[old_idx].get("duration", 0)) <= 0:
                        continue
                    bucket[cname] = cdict[old_idx]

            if bucket:
                if bg_txt and bg_txt.lower() != "dark_grid":
                    by_vis_text[bg_txt] = {k: v for k, v in bucket.items() if k in vis_keys}
                if voi_txt:
                    by_voice_text[voi_txt] = {k: v for k, v in bucket.items() if k in voice_keys}
                if sfx_txt and sfx_txt.lower() != "none":
                    by_sfx_text[sfx_txt] = {k: v for k, v in bucket.items() if k in sfx_keys}

        for cname in all_keys:
            old_dict = _store.get(cname) or st.session_state.get(cname) or {}
            rebuilt = {k: v for k, v in old_dict.items() if not isinstance(k, int)}

            for new_idx, new_row in enumerate(new_records):
                bg_txt = str(new_row.get("背景提示词", "")).strip()
                voi_txt = str(new_row.get("配音文字", "")).strip()
                sfx_txt = str(new_row.get("背景音", "")).strip()

                matched_val = None
                if cname in vis_keys and bg_txt in by_vis_text:
                    matched_val = by_vis_text[bg_txt].get(cname)
                elif cname in voice_keys and voi_txt in by_voice_text:
                    matched_val = by_voice_text[voi_txt].get(cname)
                elif cname in sfx_keys and sfx_txt in by_sfx_text:
                    matched_val = by_sfx_text[sfx_txt].get(cname)

                if matched_val is not None:
                    rebuilt[new_idx] = matched_val

            if cname not in _store or not isinstance(_store[cname], dict):
                _store[cname] = {}
            _store[cname].clear()
            _store[cname].update(rebuilt)
            st.session_state[cname] = _store[cname]

    _store["script_data"] = new_records
    st.session_state["script_data"] = new_records
    return new_records


# ==============================================================================
# 🎨 【字体与透明前景层绘制（低内存直出模式）】
# ==============================================================================
def find_chinese_font_path(target_name: str = "") -> str | None:
    all_fonts = []
    for root_dir in ["assets", "."]:
        if not os.path.exists(root_dir):
            continue
        for dirpath, _, filenames in os.walk(root_dir):
            for fname in sorted(filenames):
                if fname.lower().endswith((".ttf", ".otf", ".ttc")):
                    all_fonts.append(os.path.join(dirpath, fname))
    if not all_fonts:
        return None
    if target_name:
        for p in all_fonts:
            if target_name.lower() in os.path.basename(p).lower():
                return p
    return all_fonts[0]


def get_chinese_font(size: int, is_title: bool = False):
    target = FONT_FILE_TITLE if is_title else FONT_FILE_BODY
    font_path = find_chinese_font_path(target)
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default(size=size)


def make_ui_cue_wav(kind: str = "whoosh") -> bytes:
    sr = 44100
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        if kind == "pop":
            dur = 0.14
            for i in range(int(sr * dur)):
                t = i / sr
                env = math.exp(-t * 30.0) * min(1.0, t / 0.004)
                freq = 360.0 + 820.0 * (t / dur)
                val = int(24000 * env * math.sin(2 * math.pi * freq * t))
                frames.extend(struct.pack("<h", max(-32767, min(32767, val))))
        else:
            dur = 0.24
            rng = random.Random(42)
            prev = 0.0
            for i in range(int(sr * dur)):
                t = i / sr
                env = math.sin(math.pi * (t / dur)) ** 1.5
                alpha = 0.06 + 0.18 * math.sin(math.pi * (t / dur))
                white = rng.uniform(-1.0, 1.0)
                prev = prev + alpha * (white - prev)
                val = int(26000 * env * prev)
                frames.extend(struct.pack("<h", max(-32767, min(32767, val))))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def resolve_bar_color(label: str, raw_v: str, is_last: bool) -> tuple[int, int, int, int]:
    combined = f"{label} {raw_v}"
    hex_m = re.search(r"#([0-9a-fA-F]{6})", combined)
    if hex_m:
        hx = hex_m.group(1)
        return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 245)

    color_keywords = [
        (("紫",), (142, 92, 186, 245)),
        (("朱", "赤", "绯", "红"), (196, 76, 72, 245)),
        (("绿", "翠", "碧"), (62, 148, 102, 245)),
        (("青",), (58, 138, 142, 245)),
        (("蓝", "靛"), (72, 118, 188, 245)),
        (("黄", "金"), (212, 168, 68, 245)),
        (("橙", "橘"), (214, 126, 62, 245)),
        (("黑", "玄", "墨"), (64, 74, 90, 245)),
        (("白", "素", "银"), (214, 220, 228, 245)),
    ]
    for keys, rgba in color_keywords:
        if any(k in combined for k in keys):
            return rgba
    base = COLOR_THEME_ACCENT if is_last else COLOR_THEME_PRIMARY
    return (*base, 245)


def draw_metal_box(canvas: Image.Image, box: tuple, radius: int, rgb: tuple, a_top: int = 180, a_bot: int = 60, border_w: int = 2, round_bottom: bool = True):
    x1, y1, x2, y2 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
    bw, bh = max(4, x2 - x1), max(4, y2 - y1)
    rad = min(max(0, int(radius)), bw // 2, bh // 2)
    r, g, b = rgb[:3]

    grad = Image.new("RGBA", (1, bh))
    grad.putdata([
        (
            min(255, int(r * (0.72 + 0.28 * (1 - y / max(1, bh - 1))) + (255 - r) * 0.25 * ((1 - y / max(1, bh - 1)) ** 1.4))),
            min(255, int(g * (0.72 + 0.28 * (1 - y / max(1, bh - 1))) + (255 - g) * 0.25 * ((1 - y / max(1, bh - 1)) ** 1.4))),
            min(255, int(b * (0.72 + 0.28 * (1 - y / max(1, bh - 1))) + (255 - b) * 0.25 * ((1 - y / max(1, bh - 1)) ** 1.4))),
            int(a_bot + (a_top - a_bot) * ((1 - y / max(1, bh - 1)) ** 1.15)),
        )
        for y in range(bh)
    ])
    mask_bottom = (bh - 1) if round_bottom else (bh - 1 + rad)
    mask = Image.new("L", (bw, bh), 0)
    Image
