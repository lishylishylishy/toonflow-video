from io import BytesIO
from functools import lru_cache
import gc
import json
import math
import os
import random
import re
import struct
import subprocess
import tempfile
import time
import wave
from google.oauth2.service_account import Credentials
import gspread
from PIL import Image, ImageDraw, ImageFont, ImageOps
import streamlit as st

st.set_page_config(page_title="全自动视频合成中心", page_icon="🎞️", layout="wide")


# ==============================================================================
# ⚙️ 【全局自定义配置区】（所有可调参数集中在此，按需修改即可）
# ==============================================================================

# 1. Google 表格数据源配置
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"
CHARACTER_DIR = os.path.join("assets", "characters")

# 2. 双字体配置
FONT_FILE_TITLE = "SUPERheavy.ttf"              # 【粗体】用于顶部主标题、大数字强调
FONT_FILE_BODY = "heavyPOP.ttf"                 # 【正文字体】用于副标题、卡片内容、时间轴及底部字幕

# 3. 画面配色自定义区（RGB 颜色值，按需直接修改数字即可）
COLOR_TITLE_MAIN = (255, 255, 255)              # 主标题普通文字颜色（默认纯白）
COLOR_TITLE_HIGHLIGHT = (250, 204, 21)          # 主标题 [方括号] 强调词颜色（默认金黄）
COLOR_SUBTITLE = (220, 230, 245)                # 顶部副标题颜色（默认浅银蓝）
COLOR_THEME_PRIMARY = (56, 142, 245)            # 图表/卡片默认主色调（默认科技蓝）
COLOR_THEME_ACCENT = (245, 166, 35)             # 图表/卡片默认强调色（默认琥珀橙）

# 4. 画面前景字号比例设置（按视频画面高度 h 的百分比计算，自动适配 1080p 与 720p）
TITLE_FONT_RATIO = 0.068                        # 顶部主标题字号比例
SUBTITLE_FONT_RATIO = 0.035                     # 顶部副标题字号比例
BUBBLE_FONT_RATIO = 0.040                       # 气泡提示文字字号比例
CARD_FONT_RATIO = 0.040                         # 卡片正文、柱状图/折线图标签字号比例
TIMELINE_DESC_RATIO = 0.035                     # 时间轴节点下方说明小字比例

# 5. 底部硬字幕字号与位置配置
CAPTION_RATIO_LANDSCAPE = 0.024                 # 16:9 横屏字幕字号比例（1080p 约 26px）
CAPTION_RATIO_PORTRAIT = 0.015                  # 9:16 竖屏字幕字号比例
CAPTION_MARGIN_V_RATIO = 0.015                  # 字幕距离画面最底部的距离比例（越小越靠下，推荐 0.012~0.018）

# 6. 卡片动效速度与出场节奏（Q弹放大 + 微晃）
CARD_ANIM_SPEED = 0.55                          # 单张卡片弹性弹出+晃动定格的总耗时（秒，推荐 0.45~0.65）
CARD_BOUNCE_AMP = 0.32                          # 弹性放大与晃动幅度（0.0=无弹跳，0.32=调皮Q弹，0.45=夸张卡通弹跳）
CARD_BREATH_PX = 0.0                            # 卡片定住后的上下微幅呼吸浮动像素（0=完全静止，3.5=柔和呼吸感）
CARD_TIMELINE_SPAN = 0.55                       # 多张卡片在当前镜头前多少比例时间内依次弹出（0.65 = 前65%时间平均分配）
# 6. 顶层人物立绘独立控制参数（动效、尺寸、位置与避让区）
CHAR_ANIM_SPEED = 0.75                          # 人物出场弹性变形的总耗时（秒）
CHAR_BOUNCE_AMP = 0.35                          # 人物拉伸与晃悠幅度（0.0=完全静止，0.25=柔和Q弹，0.40=夸张卡通）
CHAR_HEIGHT_RATIO = 0.88                        # 人物高度占画面高度比例（调小可避免遮挡顶部标题或卡片）
CHAR_MARGIN_X_RATIO = 0.04                      # 人物距离左右屏幕边缘的水平边距比例（越大越靠画面内侧）
CHAR_OFFSET_Y_RATIO = 0.15                      # 人物垂直微调偏移比例（0=紧贴底边，正数向下沉底裁切，负数向上抬高）
CHAR_SAFE_AREA_RATIO = 0.0                     # 人物在场时，标题与图表自动避让的水平边界的百分比（防遮挡核心参数）

# 7. 默认混音与运镜参数
DEFAULT_VOICE_GAIN = 1.35                       # 人声配音音量增益倍数
DEFAULT_SFX_VOLUME = 0.40                       # 环境音/动效默认音量（0.0 ~ 1.0）
DEFAULT_BGM_VOLUME = 0.12                       # 全局背景音乐默认音量（0.0 ~ 0.5）
DEFAULT_KEN_BURNS = False                       # 是否默认开启背景图微幅推进

# ==============================================================================
# 💾 【跨页面持久化缓存初始化】
# ==============================================================================
@st.cache_resource
def get_global_store() -> dict:
    return {
        "script_data": [],
        "bg_raw_cache": {},
        "px_video_cache": {},
        "px_offset_map": {},
        "visual_cache": {},
        "audio_cache": {},
        "voice_cache": {},
        "sfx_cache": {},
        "sfx_final_cache": {},
        "final_rendered_mp4": None,
    }


def _norm_seq_id(row: dict, fallback_idx: int) -> str:
    """标准化分镜序号（如 '1'、'1.0'、' 8 ' 统一转为 '1'、'8'）"""
    raw = str(row.get("序号", "")).strip()
    if not raw:
        return str(fallback_idx + 1)
    try:
        if float(raw).is_integer():
            return str(int(float(raw)))
    except ValueError:
        pass
    return raw


def sync_sheet_and_retag_caches() -> list[dict]:
    """
    重新从 Google 表格抓取最新分镜，优先按内容指纹（背景提示词/配音文字/背景音）匹配旧素材，
    再按【序号】兜底重排标签，确保在表格中间插入新行并重排序号时，后续素材不丢失、不错位。
    """
    old_records = st.session_state.get("script_data") or _store.get("script_data") or []
    new_records = fetch_motion_records()

    vis_keys = ["bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache"]
    voice_keys = ["voice_cache"]
    sfx_keys = ["sfx_cache", "sfx_final_cache"]
    all_keys = vis_keys + voice_keys + sfx_keys

    if old_records:
        by_vis_text = {}
        by_voice_text = {}
        by_sfx_text = {}
        by_seq = {}

        for old_idx, old_row in enumerate(old_records):
            seq_key = _norm_seq_id(old_row, old_idx)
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
                by_seq[seq_key] = bucket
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
                new_seq = _norm_seq_id(new_row, new_idx)
                bg_txt = str(new_row.get("背景提示词", "")).strip()
                voi_txt = str(new_row.get("配音文字", "")).strip()
                sfx_txt = str(new_row.get("背景音", "")).strip()

                matched_val = None
                if cname in vis_keys:
                    if bg_txt and bg_txt in by_vis_text and cname in by_vis_text[bg_txt]:
                        matched_val = by_vis_text[bg_txt][cname]
                    elif bg_txt and bg_txt.lower() != "dark_grid" and new_seq in by_seq and cname in by_seq[new_seq]:
                        matched_val = by_seq[new_seq][cname]
                elif cname in voice_keys:
                    if voi_txt and voi_txt in by_voice_text and cname in by_voice_text[voi_txt]:
                        matched_val = by_voice_text[voi_txt][cname]
                    elif voi_txt != "" and new_seq in by_seq and cname in by_seq[new_seq]:
                        matched_val = by_seq[new_seq][cname]
                elif cname in sfx_keys:
                    if sfx_txt and sfx_txt in by_sfx_text and cname in by_sfx_text[sfx_txt]:
                        matched_val = by_sfx_text[sfx_txt][cname]
                    elif sfx_txt != "" and new_seq in by_seq and cname in by_seq[new_seq]:
                        matched_val = by_seq[new_seq][cname]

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

_store = get_global_store()
_CACHE_DICT_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)

for _k in _CACHE_DICT_KEYS:
    _ss_val = st.session_state.get(_k)
    _st_val = _store.get(_k)
    if isinstance(_ss_val, dict) and _ss_val:
        # 只要当前会话有最新素材，直接清空并替换旧缓存，绝不混入历史残留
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


@lru_cache(maxsize=8)
def find_chinese_font_path(target_name: str = "") -> str | None:
    """递归扫描 assets/ 及根目录下的字体文件，优先匹配指定的粗体/正文字体文件名"""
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


@lru_cache(maxsize=64)
def get_chinese_font(size: int, is_title: bool = False):
    """根据角色加载标题字体（SUPERheavy）或正文字体（heavyPOP）"""
    target = FONT_FILE_TITLE if is_title else FONT_FILE_BODY
    font_path = find_chinese_font_path(target)
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default(size=size)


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
    records = []
    for row in all_values[1:]:
        if not any(cell.strip() for cell in row):
            continue
        records.append({h: (row[idx] if idx < len(row) else "") for idx, h in enumerate(headers) if h})
    return records


# ==============================================================================
# 🎨 【透明前景层绘制 & 商务果决动效拆分（含 2 倍超采样抗锯齿）】
# ==============================================================================
def make_ui_cue_wav(kind: str = "whoosh") -> bytes:
    """生成商务卡点音效（whoosh / pop）"""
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
    """根据柱状图标签或数值中的颜色词（如紫色、朱色、绿色）自动匹配真实颜色"""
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
    """金属半透明渐变色块（支持四边圆角或仅顶部圆角）"""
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
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, mask_bottom], radius=rad, fill=255)
    patch = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    patch.paste(grad.resize((bw, bh), Image.Resampling.BILINEAR), (0, 0), mask)

    pd = ImageDraw.Draw(patch)
    rim = (min(255, int(r * 0.72 + 90)), min(255, int(g * 0.72 + 90)), min(255, int(b * 0.72 + 90)), 225)
    pd.rounded_rectangle([0, 0, bw - 1, mask_bottom], radius=rad, outline=rim, width=border_w)
    if not round_bottom:
        pd.line([(0, bh - 1), (bw - 1, bh - 1)], fill=rim, width=border_w)
    spec = (min(255, r + 115), min(255, g + 115), min(255, b + 115), 220)
    pad_x = max(2, rad // 2)
    if bw > pad_x * 2 + 4:
        pd.line([(pad_x, border_w), (bw - 1 - pad_x, border_w)], fill=spec, width=max(1, border_w))
    canvas.alpha_composite(patch, dest=(x1, y1))


def draw_metal_line(d: ImageDraw.ImageDraw, pts: list, rgb: tuple, width: int = 4):
    """金属光泽线条（外层金属柔光 + 阳极氧化主体 + 中心高光反光丝）"""
    r, g, b = rgb[:3]
    hi = (min(255, r + 110), min(255, g + 110), min(255, b + 110), 245)
    d.line(pts, fill=(r, g, b, 85), width=width + 2)
    d.line(pts, fill=(r, g, b, 220), width=width)
    d.line(pts, fill=hi, width=max(2, width // 3))

def build_animated_fg_layers(row: dict, size=(1920, 1080), duration: float = 6.0) -> list[dict]:
    """
    将标题、人物、图表/卡片拆分为独立透明图层，使用 2 倍超采样抗锯齿渲染清晰边缘。
    """
    w, h = size
    layers = []

    char_pos_raw = str(row.get("人物位置", "none")).strip().lower()
    char_parts = [p.strip() for p in char_pos_raw.split(":")]
    char_pos = char_parts[0] if char_parts else "none"
    try:
        char_h_ratio = float(char_parts[1]) if len(char_parts) >= 2 and char_parts[1] else CHAR_HEIGHT_RATIO
    except ValueError:
        char_h_ratio = CHAR_HEIGHT_RATIO
    try:
        char_x_ratio = float(char_parts[2]) if len(char_parts) >= 3 and char_parts[2] else CHAR_MARGIN_X_RATIO
    except ValueError:
        char_x_ratio = CHAR_MARGIN_X_RATIO

    chart_type = str(row.get("图表类型", "none")).strip().lower()
    chart_data = str(row.get("图表数据", "")).strip()

    font_md = get_chinese_font(int(h * BUBBLE_FONT_RATIO), is_title=False)
    font_sm = get_chinese_font(int(h * CARD_FONT_RATIO), is_title=False)

    area_left = int(w * CHAR_SAFE_AREA_RATIO) if char_pos == "left" else int(w * 0.08)
    area_right = int(w * (1.0 - CHAR_SAFE_AREA_RATIO)) if char_pos == "right" else int(w * 0.92)
    area_w = area_right - area_left

# 1A. 独立图层：顶层人物立绘（支持静态 PNG/WebP 与动态 GIF）
    char_spec = str(row.get("出场人物", "")).strip()
    if char_spec and "-" in char_spec and char_pos in ("left", "right"):
        c_name, c_expr = char_spec.split("-", 1)
        for ext in (".gif", ".png", ".webp"):
            c_file = os.path.join(CHARACTER_DIR, c_name.strip(), f"{c_expr.strip()}{ext}")
            if os.path.exists(c_file):
                if ext == ".gif":
                    with Image.open(c_file) as _gim:
                        orig_w, orig_h = _gim.size
                    target_h = max(32, int(h * char_h_ratio))
                    target_w = max(32, int(orig_w * (target_h / orig_h)))
                    # 偶数尺寸对齐，防止 FFmpeg 缩放报错
                    target_w = (target_w // 2) * 2
                    target_h = (target_h // 2) * 2
                    cx = int(w * char_x_ratio) if char_pos == "left" else (w - target_w - int(w * char_x_ratio))
                    cy_pos = h - target_h + int(h * CHAR_OFFSET_Y_RATIO)
                    layers.append({
                        "gif_path": c_file,
                        "gif_box": (cx, cy_pos, target_w, target_h),
                        "start": 0.05,
                        "dir": "up",
                        "cue": None,
                        "role": "character",
                    })
                else:
                    char_canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    char_img = Image.open(c_file).convert("RGBA")
                    target_h = max(32, int(h * char_h_ratio))
                    target_w = max(32, int(char_img.width * (target_h / char_img.height)))
                    char_img = char_img.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)
                    cx = int(w * char_x_ratio) if char_pos == "left" else (w - target_w - int(w * char_x_ratio))
                    cy_pos = h - target_h + int(h * CHAR_OFFSET_Y_RATIO)
                    char_canvas.paste(char_img, (cx, cy_pos), char_img)
                    cbuf = BytesIO()
                    char_canvas.save(cbuf, format="PNG")
                    layers.append({"png": cbuf.getvalue(), "start": 0.05, "dir": "up", "cue": None, "role": "character"})
                break

    # 1B. 独立图层：主标题 + 副标题（位置固定，不受出场人物影响）
    base_canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(base_canvas)

    title_raw = str(row.get("标题文字", "")).strip()
    if title_raw:
        font_lg = get_chinese_font(int(h * TITLE_FONT_RATIO), is_title=True)
        font_sub = get_chinese_font(int(h * SUBTITLE_FONT_RATIO), is_title=False)
        parts = title_raw.split("|")

        tokens = []
        total_title_w = 0
        for token in re.split(r"(\[.*?\])", parts[0]):
            if not token:
                continue
            if token.startswith("[") and token.endswith("]"):
                clean_t, col = token[1:-1], COLOR_TITLE_HIGHLIGHT
            else:
                clean_t, col = token, COLOR_TITLE_MAIN
            tb = b_draw.textbbox((0, 0), clean_t, font=font_lg)
            tw = tb[2] - tb[0]
            tokens.append((clean_t, col, tw))
            total_title_w += tw + 4
        if tokens:
            total_title_w -= 4

        if chart_type == "bubble":
            center_x = (area_left + area_right) // 2
            tx = center_x - total_title_w // 2
            ty = int(h * 0.32)
        else:
            tx = int(w * 0.08)
            ty = int(h * 0.08)

        cur_x = tx
        for clean_t, col, tw in tokens:
            b_draw.text((cur_x, ty), clean_t, fill=col, font=font_lg)
            cur_x += tw + 4

        if len(parts) > 1 and parts[1].strip():
            sub_str = parts[1].strip()
            if chart_type == "bubble":
                sb = b_draw.textbbox((0, 0), sub_str, font=font_sub)
                sub_x = ((area_left + area_right) // 2) - (sb[2] - sb[0]) // 2
                b_draw.text((sub_x, ty + int(h * 0.095)), sub_str, fill=COLOR_SUBTITLE, font=font_sub)
            else:
                b_draw.text((tx, ty + int(h * 0.088)), sub_str, fill=COLOR_SUBTITLE, font=font_sub)

        if title_raw:
            buf = BytesIO()
            base_canvas.save(buf, format="PNG")
            layers.append({"png": buf.getvalue(), "start": 0.05, "dir": "up", "cue": "pop", "role": "title"})

    # 2. 图表/卡片依次果决弹出（按顶部配置的 CARD_TIMELINE_SPAN 均匀分配出场时间）
    usable_span = max(1.0, duration * CARD_TIMELINE_SPAN)

    if chart_type == "bubble" and chart_data:
        c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        b_tb = d.textbbox((0, 0), chart_data, font=font_md)
        text_w = b_tb[2] - b_tb[0]
        text_h = b_tb[3] - b_tb[1]

        bw = max(int(w * 0.16), text_w + int(w * 0.06))
        bh = int(h * 0.088)
        bx = ((area_left + area_right) // 2) - bw // 2
        by = int(h * 0.54)

        draw_metal_box(c, (bx, by, bx + bw, by + bh), bh // 2, COLOR_THEME_PRIMARY, a_top=185, a_bot=85)
        text_x = bx + (bw - text_w) // 2
        text_y = by + (bh - text_h) // 2 - b_tb[1]
        d.text((text_x, text_y), chart_data, fill=COLOR_TITLE_MAIN, font=font_md)

        buf = BytesIO()
        c.save(buf, format="PNG")
        layers.append({"png": buf.getvalue(), "start": min(1.2, duration * 0.2), "dir": "up", "cue": "pop"})

    elif chart_type == "timeline" and chart_data:
        items = []
        for seg in re.split(r"[|｜]", chart_data):
            parts = re.split(r"[:：]", seg, maxsplit=1)
            if len(parts) == 2 and parts[0].strip():
                items.append(parts)
        if items:
            cy = int(h * 0.52)
            count = len(items)
            gap_px = int(w * 0.02)
            card_w = min(int(w * 0.20), max(int(w * 0.13), (area_w - gap_px * (count - 1)) // count))
            first_x = area_left + card_w // 2
            last_x = area_right - card_w // 2
            step = (last_x - first_x) // max(1, count - 1) if count > 1 else 0

            line_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw_metal_line(ImageDraw.Draw(line_c), [(first_x, cy), (last_x, cy)], COLOR_THEME_PRIMARY, width=max(3, int(h * 0.004)))
            lbuf = BytesIO()
            line_c.save(lbuf, format="PNG")
            layers.append({"png": lbuf.getvalue(), "start": 0.35, "dir": "right", "cue": None})

            dot_r = max(10, int(h * 0.012))
            box_top_offset = int(h * 0.036)
            box_bottom_offset = int(h * 0.205)

            for i, (t_node, desc) in enumerate(items):
                ss = 2
                c = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
                d = ImageDraw.Draw(c)
                px = (first_x + (i * step if count > 1 else area_w // 2)) * ss
                cy_ss = cy * ss
                cw_ss = card_w * ss
                r_ss = dot_r * ss

                d.ellipse(
                    [px - r_ss, cy_ss - r_ss, px + r_ss, cy_ss + r_ss],
                    fill=(*COLOR_TITLE_HIGHLIGHT, 255),
                    outline=(255, 255, 255, 245),
                    width=max(3, int(h * 0.003 * ss)),
                )

                font_sm_2x = get_chinese_font(int(h * CARD_FONT_RATIO * ss), is_title=False)
                font_xs_2x = get_chinese_font(int(h * TIMELINE_DESC_RATIO * ss), is_title=False)

                d.text(
                    (px - cw_ss // 2 + int(w * 0.006 * ss), cy_ss - int(h * 0.082 * ss)),
                    t_node.strip(),
                    fill=COLOR_TITLE_HIGHLIGHT,
                    font=font_sm_2x,
                )
                draw_metal_box(
                    c,
                    (px - cw_ss // 2, cy_ss + box_top_offset * ss, px + cw_ss // 2, cy_ss + box_bottom_offset * ss),
                    int(h * 0.016 * ss),
                    (26, 38, 58),
                    a_top=205,
                    a_bot=130,
                    border_w=max(3, int(h * 0.003 * ss)),
                )
                desc_str = desc.strip()
                chars_per_line = max(5, (card_w - int(w * 0.02)) // int(h * TIMELINE_DESC_RATIO * 1.05))
                lines = [desc_str[j : j + chars_per_line] for j in range(0, len(desc_str), chars_per_line)]
                for li, line_txt in enumerate(lines[:3]):
                    d.text(
                        (px - cw_ss // 2 + int(w * 0.01 * ss), cy_ss + (box_top_offset + int(h * 0.016)) * ss + li * int(h * 0.036 * ss)),
                        line_txt,
                        fill=(241, 245, 249, 255),
                        font=font_xs_2x,
                    )

                c_smooth = c.resize((w, h), resample=Image.Resampling.LANCZOS)
                buf = BytesIO()
                c_smooth.save(buf, format="PNG")
                t_start = 0.6 + (i * (usable_span / count))
                layers.append({"png": buf.getvalue(), "start": t_start, "dir": "up", "cue": "whoosh"})

    elif chart_type == "card" and chart_data:
        cards = []
        for seg in re.split(r"[|｜]", chart_data):
            parts = re.split(r"[:：]", seg, maxsplit=1)
            if len(parts) == 2 and parts[0].strip():
                cards.append(parts)
        if cards:
            count = len(cards)
            gap = int(w * 0.02)
            card_w = (area_w - gap * (count - 1)) // count
            card_top = int(h * 0.32)
            card_bottom = int(h * 0.78)
            header_h = int(h * 0.092)
            for i, (c_title, c_body) in enumerate(cards):
                c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                d = ImageDraw.Draw(c)
                cx1 = area_left + i * (card_w + gap)
                cx2 = cx1 + card_w
                rad_card = int(h * 0.018)
                draw_metal_box(c, (cx1, card_top, cx2, card_bottom), rad_card, (22, 32, 48), a_top=210, a_bot=140, border_w=max(2, int(h * 0.003)), round_bottom=True)
                draw_metal_box(c, (cx1, card_top, cx2, card_top + header_h), rad_card, COLOR_THEME_PRIMARY, a_top=165, a_bot=65, border_w=max(2, int(h * 0.003)), round_bottom=False)
                d.text((cx1 + int(w * 0.014), card_top + int(header_h * 0.24)), c_title.strip(), fill=COLOR_TITLE_MAIN, font=font_sm)
                body_str = c_body.strip()
                line_len = max(5, (card_w - int(w * 0.028)) // int(h * CARD_FONT_RATIO * 1.05))
                wrapped = [body_str[j : j + line_len] for j in range(0, len(body_str), line_len)]
                ty = card_top + header_h + int(h * 0.032)
                for w_line in wrapped[:5]:
                    d.text((cx1 + int(w * 0.014), ty), w_line, fill=(235, 240, 248, 255), font=font_sm)
                    ty += int(h * 0.052)

                buf = BytesIO()
                c.save(buf, format="PNG")
                t_start = 0.6 + (i * (usable_span / count))
                layers.append({"png": buf.getvalue(), "start": t_start, "dir": "up", "cue": "whoosh"})

    elif chart_type in ("bar", "line") and chart_data:
        pairs = []
        for seg in re.split(r"[,，、;；|｜]", chart_data):
            if "=" in seg:
                k, v = seg.split("=", 1)
                clean_v_display = re.sub(r"#[0-9a-fA-F]{6}", "", v).strip()
                num_match = re.search(r"[-+]?\d*\.?\d+", clean_v_display)
                pairs.append((k.strip(), float(num_match.group()) if num_match else None, clean_v_display, v.strip()))
        if pairs:
            area_top = int(h * 0.32)
            area_bottom = int(h * 0.75)
            area_h = area_bottom - area_top
            has_nums = any(p[1] is not None for p in pairs)
            max_val = max((p[1] for p in pairs if p[1] is not None), default=1.0) or 1.0

            axis_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw_metal_line(ImageDraw.Draw(axis_c), [(area_left, area_bottom), (area_right, area_bottom)], (150, 170, 200), width=max(2, int(h * 0.0025)))
            abuf = BytesIO()
            axis_c.save(abuf, format="PNG")
            layers.append({"png": abuf.getvalue(), "start": 0.35, "dir": "right", "cue": None})

            count = len(pairs)
            if chart_type == "line" and count >= 2:
                step_x = (area_w - int(w * 0.12)) // max(1, count - 1)
                start_x = area_left + int(w * 0.06)
                pts = []
                for i, (label, val, disp_v, raw_v) in enumerate(pairs):
                    px = start_x + i * step_x
                    ratio_h = (val / max_val) * 0.78 if (has_nums and val is not None) else (0.35 + 0.45 * (i / max(1, count - 1)))
                    py = area_bottom - max(int(h * 0.05), int(ratio_h * area_h))
                    pts.append((px, py, label, disp_v, raw_v))

                line_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                draw_metal_line(ImageDraw.Draw(line_c), [(p[0], p[1]) for p in pts], COLOR_THEME_PRIMARY, width=max(3, int(h * 0.004)))
                lbuf = BytesIO()
                line_c.save(lbuf, format="PNG")
                layers.append({"png": lbuf.getvalue(), "start": 0.65 + usable_span, "dir": "right", "cue": None})

                for i, (px, py, label, disp_v, raw_v) in enumerate(pts):
                    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    d = ImageDraw.Draw(c)
                    r_dot = max(10, int(h * 0.013))
                    d.ellipse([px - r_dot, py - r_dot, px + r_dot, py + r_dot], fill=(*COLOR_TITLE_HIGHLIGHT, 255), outline=(255, 255, 255, 245), width=3)
                    d.text((px - int(w * 0.025), py - int(h * 0.055)), disp_v, fill=COLOR_TITLE_MAIN, font=font_sm)
                    d.text((px - int(w * 0.028), area_bottom + int(h * 0.018)), label, fill=(235, 240, 248, 250), font=font_sm)
                    buf = BytesIO()
                    c.save(buf, format="PNG")
                    layers.append({"png": buf.getvalue(), "start": 0.65 + (i * (usable_span / count)), "dir": "up", "cue": "pop"})
            else:
                bar_w = min(int(w * 0.09), int(area_w / (count * 1.8)))
                gap = (area_w - bar_w * count) // (count + 1)
                for i, (label, val, disp_v, raw_v) in enumerate(pairs):
                    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    d = ImageDraw.Draw(c)
                    bx = area_left + gap + i * (bar_w + gap)
                    ratio_h = (val / max_val) * 0.82 if (has_nums and val is not None) else 0.68
                    bh = max(int(h * 0.03), int(ratio_h * area_h))
                    by = area_bottom - bh
                    color = resolve_bar_color(label, raw_v, is_last=(i == count - 1))
                    draw_metal_box(c, (bx, by, bx + bar_w, area_bottom), int(h * 0.010), color[:3], a_top=185, a_bot=60, border_w=max(2, int(h * 0.003)))
                    d.text((bx, by - int(h * 0.052)), disp_v, fill=COLOR_TITLE_MAIN, font=font_sm)
                    d.text((bx, area_bottom + int(h * 0.018)), label, fill=(235, 240, 248, 255), font=font_sm)

                    buf = BytesIO()
                    c.save(buf, format="PNG")
                    t_start = 0.6 + (i * (usable_span / count))
                    layers.append({"png": buf.getvalue(), "start": t_start, "role": "bar", "anchor_y": area_bottom, "cue": "pop"})

    return layers

# ==============================================================================
# 📝 【智能 SRT 字幕时间轴生成】
# ==============================================================================
def format_srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    hrs, rem = divmod(ms, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def build_srt_content(scenes: list[dict]) -> str:
    """根据每镜的真实音频时长，按标点符号与字数比例自动切分生成 SRT 字幕"""
    srt_blocks = []
    sub_idx = 1
    cursor_t = 0.0

    for sc in scenes:
        dur = sc["duration"]
        text = sc["voice_text"].strip()
        if not text:
            cursor_t += dur
            continue

        raw_chunks = [c.strip() for c in re.split(r"[，。！？；：、,\.!\?;]+", text) if c.strip()]
        if not raw_chunks:
            raw_chunks = [text]

        chunks = []
        for ch in raw_chunks:
            if len(ch) <= 18:
                chunks.append(ch)
            else:
                mid = len(ch) // 2
                chunks.append(ch[:mid])
                chunks.append(ch[mid:])

        total_chars = sum(len(c) for c in chunks) or 1
        local_t = cursor_t
        for i, ch in enumerate(chunks):
            seg_dur = dur * (len(ch) / total_chars)
            end_t = (cursor_t + dur) if i == len(chunks) - 1 else (local_t + seg_dur)
            srt_blocks.append(
                f"{sub_idx}\n{format_srt_time(local_t)} --> {format_srt_time(end_t)}\n{ch}\n"
            )
            sub_idx += 1
            local_t = end_t

        cursor_t += dur

    return "\n".join(srt_blocks)


# ==============================================================================
# 🎬 【FFmpeg 视频与多轨音频合成引擎（高画质母带级编码）】
# ==============================================================================
def create_silent_wav(duration: float, sr: int = 24000) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * int(sr * duration))
    return buf.getvalue()


def run_ffmpeg(cmd: list[str]):
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 渲染出错：\n{proc.stderr[-1200:]}")


def render_full_video(
    scenes: list[dict],
    size: tuple[int, int],
    enable_ken_burns: bool,
    enable_subtitles: bool,
    sfx_volume: float,
    bgm_bytes: bytes | None,
    bgm_volume: float,
    progress_bar,
    status_box,
) -> str:
    w, h = size
    fps = 30

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []
        whoosh_wav = make_ui_cue_wav("whoosh")
        pop_wav = make_ui_cue_wav("pop")

        for i, sc in enumerate(scenes):
            # 仅替换原来的 dur = sc["duration"]：优先采用表格【片段时长】
            try:
                sheet_dur = float(str(sc.get("row", {}).get("片段时长", "")).strip())
                if sheet_dur > 0:
                    sc["duration"] = sheet_dur
            except ValueError:
                pass
            dur = float(sc["duration"])

            status_box.info(f"🎬 正在高清渲染第 {i + 1}/{len(scenes)} 镜（{w}x{h} · 时长 {dur:.2f}s）...")

            # 1. 生成当前镜头的依次出场前景图层
            fg_layers = build_animated_fg_layers(sc["row"], (w, h), duration=dur)

# 2. 准备本镜音轨（人声 + 表格背景音 + 卡片弹出卡点音效 + 实拍视频原声）
            voice_path = os.path.join(tmpdir, f"voice_{i}.wav")
            with open(voice_path, "wb") as f:
                f.write(sc["voice_bytes"])

            audio_inputs = ["-i", voice_path]
            filter_parts = [f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={DEFAULT_VOICE_GAIN},apad[v]"]
            mix_labels = ["[v]"]
            in_idx = 1

            if sc.get("sfx_bytes") and len(sc["sfx_bytes"]) > 100 and sfx_volume > 0:
                sfx_path = os.path.join(tmpdir, f"sfx_{i}.audio")
                with open(sfx_path, "wb") as f:
                    f.write(sc["sfx_bytes"])
                audio_inputs.extend(["-i", sfx_path])
                filter_parts.append(
                    f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={sfx_volume}[s{in_idx}]"
                )
                mix_labels.append(f"[s{in_idx}]")
                in_idx += 1

            for lyr in fg_layers:
                cue_type = lyr.get("cue")
                if cue_type in ("whoosh", "pop"):
                    cue_path = os.path.join(tmpdir, f"cue_{i}_{in_idx}.wav")
                    with open(cue_path, "wb") as f:
                        f.write(whoosh_wav if cue_type == "whoosh" else pop_wav)
                    delay_ms = int(lyr["start"] * 1000)
                    audio_inputs.extend(["-i", cue_path])
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},volume=0.45[c{in_idx}]"
                    )
                    mix_labels.append(f"[c{in_idx}]")
                    in_idx += 1

            # 👇检测实拍视频是否自带音轨，有则按 bgm_volume（默认 DEFAULT_BGM_VOLUME）混入 ===
            if sc.get("px_video_bytes"):
                raw_vid_path = os.path.join(tmpdir, f"px_{i}.mp4")
                with open(raw_vid_path, "wb") as f:
                    f.write(sc["px_video_bytes"])

                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", raw_vid_path],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                )
                if "audio" in probe.stdout and bgm_volume > 0:
                    # PX 原视频音轨独立循环，并重建连续采样时间戳，避免循环点出现音频断续。
                    audio_inputs.extend(["-stream_loop", "-1", "-fflags", "+genpts", "-i", raw_vid_path])
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                        f"asetpts=N/SR/TB,volume={bgm_volume}[pxa{in_idx}]"
                    )
                    mix_labels.append(f"[pxa{in_idx}]")
                    in_idx += 1
            # 👆 === 实拍视频部分结束 ===

            filter_parts.append(
                f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
            )

            mixed_audio_path = os.path.join(tmpdir, f"mixed_{i}.wav")
            run_ffmpeg([
                "ffmpeg", "-y", *audio_inputs,
                "-filter_complex", ";".join(filter_parts),
                "-map", "[aout]", "-t", f"{float(sc['duration']):.3f}",
                mixed_audio_path,
            ])

# 3. 渲染底层干净背景 + 叠加 0.18s 果决弹出前景图层
            clip_out = os.path.join(tmpdir, f"clip_{i}.mp4")
            vid_inputs = []
            vf_chains = []

            if sc.get("px_video_bytes"):
                raw_vid_path = os.path.join(tmpdir, f"px_{i}.mp4")
                if not os.path.exists(raw_vid_path):
                    with open(raw_vid_path, "wb") as f:
                        f.write(sc["px_video_bytes"])
                # PX 视频作为底层背景：循环到本镜片段结束；统一帧率并重建连续 PTS，
                # 避免部分 MP4/VFR/带编辑列表素材只显示首帧或播放一闪而过。
                vid_inputs.extend(["-stream_loop", "-1", "-fflags", "+genpts", "-i", raw_vid_path])
                vf_chains.append(
                    f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={w}:{h},fps={fps},settb=AVTB,setpts=N/({fps}*TB),"
                    f"setsar=1,format=yuv420p[bg0]"
                )
            else:
                bg_img_path = os.path.join(tmpdir, f"bg_{i}.jpg")
                if sc.get("raw_bg_bytes"):
                    raw_im = Image.open(BytesIO(sc["raw_bg_bytes"])).convert("RGB")
                    im = ImageOps.fit(raw_im, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                    im.save(bg_img_path, format="JPEG", quality=96)
                else:
                    im = Image.new("RGB", (w, h), (15, 20, 28))
                    d_bg = ImageDraw.Draw(im)
                    step_g = max(60, int(w * 0.045))
                    for gx in range(0, w, step_g):
                        d_bg.line([(gx, 0), (gx, h)], fill=(26, 34, 46), width=1)
                    for gy in range(0, h, step_g):
                        d_bg.line([(0, gy), (w, gy)], fill=(26, 34, 46), width=1)
                    im.save(bg_img_path, format="JPEG", quality=96)

                vid_inputs.extend(["-loop", "1", "-i", bg_img_path])
                if enable_ken_burns:
                    total_frames = max(1, int(dur * fps))
                    vf_chains.append(
                        f"[0:v]scale=3840:-1:flags=lanczos,"
                        f"zoompan=z='min(zoom+0.0003,1.06)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s={w}x{h}:fps={fps}[bg0]"
                    )
                else:
                    vf_chains.append(f"[0:v]scale={w}:{h}:flags=lanczos,fps={fps}[bg0]")

            prev_pad = "bg0"
            v_in_idx = 1
            for l_idx, lyr in enumerate(fg_layers):
                t0 = lyr["start"]
                snap = max(0.20, CARD_ANIM_SPEED)
                dt = f"(t-{t0:.2f})"
                p = f"({dt}/{snap:.3f})"

                is_gif = bool(lyr.get("gif_path"))
                if is_gif:
                    vid_inputs.extend(["-ignore_loop", "0", "-i", lyr["gif_path"]])
                    gx, gy, gw, gh = lyr["gif_box"]
                    cx = gx + gw / 2.0
                    cy = gy + gh / 2.0
                    anchor_y = gy + gh
                    breath_px = 0.0
                else:
                    fg_path = os.path.join(tmpdir, f"fg_{i}_{l_idx}.png")
                    with open(fg_path, "wb") as f:
                        f.write(lyr["png"])
                    vid_inputs.extend(["-loop", "1", "-i", fg_path])

                    with Image.open(BytesIO(lyr["png"])) as _lim:
                        bbox = _lim.getbbox()
                    cx = (bbox[0] + bbox[2]) / 2.0 if bbox else (w / 2.0)
                    cy = (bbox[1] + bbox[3]) / 2.0 if bbox else (h / 2.0)
                    touches_bottom = bool(bbox and bbox[3] >= h - 4)
                    anchor_y = bbox[3] if bbox else h
                    breath_px = 0.0 if touches_bottom else CARD_BREATH_PX

                next_pad = f"bg{v_in_idx}"
                if lyr.get("role") == "title":
                    t_snap = 0.22
                    y_expr = f"if(between({dt},0,{t_snap:.2f}),{int(h*0.04)}*pow(1-({dt}/{t_snap:.2f}),3),0)"
                    vf_chains.append(
                        f"[{v_in_idx}:v]format=rgba[fga{v_in_idx}];"
                        f"[{prev_pad}][fga{v_in_idx}]overlay=x='0':y='{y_expr}':enable='gte(t,{t0:.2f})'[{next_pad}]"
                    )
                elif lyr.get("dir") == "right":
                    x_expr = f"if(between({dt},0,{snap:.3f}),-{int(w*0.045)}*pow(1-{p},3),0)"
                    vf_chains.append(
                        f"[{v_in_idx}:v]format=rgba[fga{v_in_idx}];"
                        f"[{prev_pad}][fga{v_in_idx}]overlay=x='{x_expr}':y='0':enable='gte(t,{t0:.2f})'[{next_pad}]"
                    )
                elif lyr.get("role") == "bar":
                    bar_bottom = lyr.get("anchor_y", anchor_y)
                    sy_expr = f"if(between({dt},0,{snap:.3f}),0.05+0.95*(1-pow(1-{p},3)),1)"
                    scaled_pad = f"fgs{v_in_idx}"
                    vf_chains.append(
                        f"[{v_in_idx}:v]format=rgba,scale=w=iw:h='max(16,trunc(ih*({sy_expr})/2)*2)':eval=frame[{scaled_pad}]"
                    )
                    vf_chains.append(
                        f"[{prev_pad}][{scaled_pad}]overlay=x='0':y='{bar_bottom}*(1-({sy_expr}))':enable='gte(t,{t0:.2f})'[{next_pad}]"
                    )
                elif lyr.get("role") == "character":
                    c_snap = max(0.20, float(globals().get("CHAR_ANIM_SPEED", 0.55)))
                    c_dt = f"(t-{t0:.2f})"
                    c_p = f"({c_dt}/{c_snap:.3f})"
                    c_amp = float(globals().get("CHAR_BOUNCE_AMP", 0.25))

                    c_base_s = f"(1-0.45*exp(-6.0*{c_p})*cos(10.0*{c_p}))"
                    c_stretch = f"({c_amp * 0.60:.3f}*exp(-5.5*{c_p})*sin(14.0*{c_p}))"
                    c_sx = f"if(between({c_dt},0,{c_snap:.3f}),{c_base_s}+{c_stretch},1)"
                    c_sy = f"if(between({c_dt},0,{c_snap:.3f}),{c_base_s}-{c_stretch},1)"
                    c_wobble = f"{int(w*0.012*(c_amp/0.25))}*exp(-5.0*{c_p})*sin(13.0*{c_p})"

                    scaled_pad = f"fgs{v_in_idx}"
                    if is_gif:
                        x_expr = f"{gx}+({gw}/2.0)*(1-({c_sx}))+if(between({c_dt},0,{c_snap:.3f}),{c_wobble},0)"
                        y_expr = f"{anchor_y}-{gh}*({c_sy})"
                        vf_chains.append(
                            f"[{v_in_idx}:v]fps={fps},format=rgba,"
                            f"scale=w='max(16,trunc({gw}*({c_sx})/2)*2)':h='max(16,trunc({gh}*({c_sy})/2)*2)':eval=frame[{scaled_pad}]"
                        )
                    else:
                        x_expr = f"{cx:.1f}*(1-({c_sx}))+if(between({c_dt},0,{c_snap:.3f}),{c_wobble},0)"
                        y_expr = f"{anchor_y}*(1-({c_sy}))"
                        vf_chains.append(
                            f"[{v_in_idx}:v]format=rgba,scale=w='max(16,trunc(iw*({c_sx})/2)*2)':h='max(16,trunc(ih*({c_sy})/2)*2)':eval=frame[{scaled_pad}]"
                        )

                    vf_chains.append(
                        f"[{prev_pad}][{scaled_pad}]overlay=x='{x_expr}':y='{y_expr}':enable='gte(t,{t0:.2f})':shortest=1[{next_pad}]"
                    )
                else:
                    amp = CARD_BOUNCE_AMP
                    base_s = f"(1-0.55*exp(-5.8*{p})*cos(10.5*{p}))"
                    stretch = f"({amp * 0.72:.3f}*exp(-5.0*{p})*sin(14.5*{p}))"
                    sx_expr = f"if(between({dt},0,{snap:.3f}),{base_s}+{stretch},1)"
                    sy_expr = f"if(between({dt},0,{snap:.3f}),{base_s}-{stretch},1)"
                    dx_wobble = f"{int(w*0.016*(amp/0.30))}*exp(-4.8*{p})*sin(13.5*{p})"
                    dy_bounce = f"{int(h*0.042)}*exp(-5.5*{p})*cos(10.5*{p})"
                    dy_breath = f"if(gt(t,{t0+snap:.2f}),{breath_px:.1f}*sin((t-{t0+snap:.2f})*2.5),0)" if breath_px > 0 else "0"

                    x_expr = f"{cx:.1f}*(1-({sx_expr}))+if(between({dt},0,{snap:.3f}),{dx_wobble},0)"
                    y_expr = f"{cy:.1f}*(1-({sy_expr}))+if(between({dt},0,{snap:.3f}),{dy_bounce},{dy_breath})"

                    scaled_pad = f"fgs{v_in_idx}"
                    vf_chains.append(
                        f"[{v_in_idx}:v]format=rgba,scale=w='max(16,trunc(iw*({sx_expr})/2)*2)':h='max(16,trunc(ih*({sy_expr})/2)*2)':eval=frame[{scaled_pad}]"
                    )
                    vf_chains.append(
                        f"[{prev_pad}][{scaled_pad}]overlay=x='{x_expr}':y='{y_expr}':enable='gte(t,{t0:.2f})'[{next_pad}]"
                    )
                prev_pad = next_pad
                v_in_idx += 1

            vf_chains.append(f"[{prev_pad}]format=yuv420p[vout]")
            vid_inputs.extend(["-i", mixed_audio_path])
            audio_map_idx = v_in_idx

            # 使用 CRF 17 视觉无损高画质 + 限制 2 线程防爆 1GB 内存
            run_ffmpeg([
                "ffmpeg", "-y", *vid_inputs,
                "-filter_complex", ";".join(vf_chains),
                "-map", "[vout]", "-map", f"{audio_map_idx}:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "2",
                "-c:a", "aac", "-b:a", "192k",
                "-t", f"{dur:.3f}",
                clip_out,
            ])
            del fg_layers
            gc.collect()

            clip_paths.append(clip_out)
            progress_bar.progress((i + 1) / (len(scenes) + 1))

        # 4. 无缝拼接全片分镜
        status_box.info("🔗 正在无缝拼接全片分镜、叠加全局背景音乐与烧录高清字幕...")
        concat_txt = os.path.join(tmpdir, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for cp in clip_paths:
                f.write(f"file '{cp}'\n")

        merged_mp4 = os.path.join(tmpdir, "merged.mp4")
        run_ffmpeg([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-c", "copy", merged_mp4,
        ])

        total_dur = sum(s["duration"] for s in scenes)
        current_mp4 = merged_mp4

        # 5. 可选：混入全局背景音乐 BGM
        if bgm_bytes and bgm_volume > 0:
            bgm_path = os.path.join(tmpdir, "bgm.audio")
            with open(bgm_path, "wb") as f:
                f.write(bgm_bytes)
            bgm_mp4 = os.path.join(tmpdir, "with_bgm.mp4")
            fade_start = max(0.0, total_dur - 2.0)
            run_ffmpeg([
                "ffmpeg", "-y", "-i", current_mp4,
                "-stream_loop", "-1", "-i", bgm_path,
                "-filter_complex",
                f"[1:a]aresample=44100,volume={bgm_volume},afade=t=out:st={fade_start:.2f}:d=2.0[bgm];"
                f"[0:a][bgm]amix=inputs=2:duration=first:normalize=0[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total_dur:.3f}", bgm_mp4,
            ])
            current_mp4 = bgm_mp4

        # 6. 可选：烧录中文字幕（自动适配 1080p/720p 比例，高画质输出）
        final_mp4 = os.path.join(tmpdir, "final_output.mp4")
        if enable_subtitles:
            srt_path = os.path.join(tmpdir, "captions.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(build_srt_content(scenes))

            font_path = find_chinese_font_path(FONT_FILE_BODY)
            fonts_dir = os.path.dirname(font_path) if font_path else "assets"
            font_family = ""
            if font_path:
                try:
                    font_family = ImageFont.truetype(font_path, size=20).getname()[0]
                except Exception:
                    font_family = ""

            esc_srt = srt_path.replace("\\", "/").replace(":", "\\:")
            esc_fdir = fonts_dir.replace("\\", "/").replace(":", "\\:")
            font_size = int(h * CAPTION_RATIO_LANDSCAPE) if w >= h else int(h * CAPTION_RATIO_PORTRAIT)
            margin_v = int(h * CAPTION_MARGIN_V_RATIO)
            font_clause = f"FontName={font_family}," if font_family else ""
            style_str = (
                f"{font_clause}FontSize={font_size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                f"BackColour=&H66000000,BorderStyle=1,Outline=2,Shadow=1,MarginV={margin_v}"
            )
            # 2. 字幕烧录处（CRF 18 视觉无损 + 限制 2 线程）
            run_ffmpeg([
                "ffmpeg", "-y", "-i", current_mp4,
                "-vf", f"subtitles='{esc_srt}':fontsdir='{esc_fdir}':force_style='{style_str}'",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2",
                "-movflags", "+faststart",
                "-c:a", "copy", final_mp4,
            ])
        else:
            final_mp4 = current_mp4

        progress_bar.progress(1.0)
        persist_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
        os.makedirs(persist_dir, exist_ok=True)
        out_disk_path = os.path.join(persist_dir, f"final_video_{time.time_ns()}.mp4")
        import shutil
        shutil.copyfile(final_mp4, out_disk_path)
        return out_disk_path

# 🖥️ 【UI 界面渲染】
# ==============================================================================
col_title, col_refresh, col_sync = st.columns([3.2, 1, 1])
with col_title:
    st.title("🎞️ 全自动视频合成中心（成片渲染）")
    st.caption("自动整合第 1 页视觉画面/实拍视频、第 2 页精确配音、第 3 页环境音效与自动字幕，一键输出 1080p 高清 MP4。")
with col_refresh:
    st.write("")
    if st.button("🔄 刷新最新素材", help="重新抓取 Google 表格最新分镜，并读取第 1~3 页已生成的素材缓存；不会重新生成素材，也不会删除导出视频", use_container_width=True):
        try:
            with st.spinner("正在抓取最新分镜，并按背景提示词/配音文字/环境音重新核对素材缓存..."):
                # 先同步表格，再按内容匹配缓存。函数在成功抓取表格后才更新映射；
                # 不触碰 final_rendered_mp4 和 toonflow_exports 中的任何旧成片。
                sync_sheet_and_retag_caches()
                st.session_state["_p4_sheet_synced"] = True
                st.session_state["_p4_show_refresh_summary"] = True
            gc.collect()
            st.rerun()
        except Exception as e:
            st.error(f"刷新失败：{e}")
with col_sync:
    st.write("")
    if st.button("📥 抓取最新表格", help="从 Google 表格同步最新增删改，并按【序号】自动重排已生成的图文和音频，不丢失任何缓存", use_container_width=True):
        try:
            with st.spinner("正在同步表格并按序号重排素材标签..."):
                sync_sheet_and_retag_caches()
                st.session_state["_p4_sheet_synced"] = True
            st.rerun()
        except Exception as e:
            st.error(f"同步失败：{e}")

# 首次进入第四页时自动同步一次最新表格（按序号重排标签，不会清空已生成的图/视频/音频）
if not st.session_state.get("_p4_sheet_synced"):
    try:
        records = sync_sheet_and_retag_caches()
        st.session_state["_p4_sheet_synced"] = True
    except Exception as e:
        records = st.session_state.get("script_data") or _store.get("script_data") or []
        st.warning(f"自动同步表格失败，暂用本地缓存：{e}")
else:
    records = st.session_state.get("script_data") or _store.get("script_data") or []

if not records:
    st.warning("当前暂无分镜数据，请先完成前面步骤。")
    st.stop()

bg_raw_cache = st.session_state.get("bg_raw_cache") or _store.get("bg_raw_cache") or {}
visual_cache = st.session_state.get("visual_cache") or _store.get("visual_cache") or {}
px_video_cache = st.session_state.get("px_video_cache") or _store.get("px_video_cache") or {}
sfx_final_cache = st.session_state.get("sfx_final_cache") or _store.get("sfx_final_cache") or {}
sfx_cache = st.session_state.get("sfx_cache") or _store.get("sfx_cache") or {}

voice_cache = dict(st.session_state.get("voice_cache", {}))
if not voice_cache and st.session_state.get("audio_cache"):
    merged_item = next(iter(st.session_state["audio_cache"].values()))
    merged_bytes = merged_item["bytes"] if isinstance(merged_item, dict) else merged_item
    weights = [max(1, len(str(r.get("配音文字", "")).strip())) for r in records]
    total_w = sum(weights) or 1
    with tempfile.TemporaryDirectory() as _td:
        full_wav = os.path.join(_td, "full.wav")
        with open(full_wav, "wb") as _f:
            _f.write(merged_bytes)
        with wave.open(full_wav, "rb") as _wf:
            full_dur = _wf.getnframes() / float(_wf.getframerate() or 24000)
        cursor = 0.0
        for _i, _w in enumerate(weights):
            seg_d = full_dur * (_w / total_w)
            seg_wav = os.path.join(_td, f"seg_{_i}.wav")
            run_ffmpeg(["ffmpeg", "-y", "-i", full_wav, "-ss", f"{cursor:.3f}", "-t", f"{seg_d:.3f}", seg_wav])
            with open(seg_wav, "rb") as _sf:
                voice_cache[_i] = {"bytes": _sf.read(), "duration": seg_d}
            cursor += seg_d


# 1. 素材就绪状态总览
st.markdown("### 1. 全流程素材就绪检查")
_default_buf = BytesIO()
Image.new("RGB", (1920, 1080), (15, 20, 28)).save(_default_buf, format="JPEG")
default_dark_vis_bytes = _default_buf.getvalue()

def _extract_audio_bytes(item) -> bytes | None:
    if isinstance(item, (bytes, bytearray)):
        return bytes(item)
    if isinstance(item, dict):
        b = item.get("bytes") or item.get("audio_bytes") or item.get("data")
        if isinstance(b, (bytes, bytearray)):
            return bytes(b)
    return None

def _is_valid_audio_bytes(b) -> bool:
    if not isinstance(b, (bytes, bytearray)) or len(b) <= 256:
        return False
    if b[:4] == b"RIFF":
        try:
            with wave.open(BytesIO(b), "rb") as _wf:
                return (_wf.getnframes() / float(_wf.getframerate() or 24000)) > 0.1
        except Exception:
            return False
    return len(b) > 512

# 仅从第 3 页当前最新内存缓存构建映射（兼容 [本地物理声学合成] 前缀）
sfx_by_prompt = {}
for _src_dict in (sfx_cache, sfx_final_cache):
    if isinstance(_src_dict, dict):
        for _v in _src_dict.values():
            _b = _extract_audio_bytes(_v)
            if _is_valid_audio_bytes(_b) and isinstance(_v, dict):
                _p = str(_v.get("prompt", "")).strip()
                if _p:
                    sfx_by_prompt[_p] = _b
                    _clean_p = re.sub(r"^\[.*?\]\s*", "", _p).strip()
                    if _clean_p:
                        sfx_by_prompt[_clean_p] = _b

ready_scenes = []
missing_visual = []
missing_voice = []
missing_sfx = []

last_raw_bg = None
last_px_video = None
last_vis_preview = None
last_bg_origin_seq = None

for idx, row in enumerate(records):
    seq = str(row.get("序号", idx + 1)).strip()
    bg_prompt = str(row.get("背景提示词", "")).strip()

    own_raw = bg_raw_cache.get(idx)
    own_px = px_video_cache.get(idx)
    own_vis = visual_cache.get(idx)
    has_own_media = bool(own_raw or own_px or own_vis)

    voi_item = voice_cache.get(idx)
    voi_dur = float(voi_item.get("duration", 0)) if isinstance(voi_item, dict) else 0.0
    has_voi = voi_dur > 0

    if bg_prompt.lower() == "dark_grid":
        # 显式 dark_grid：清除上一镜继承状态，当前镜使用暗色网格。
        cur_raw_bg = None
        cur_px_video = None
        cur_vis_preview = None
        last_raw_bg = None
        last_px_video = None
        last_vis_preview = None
        last_bg_origin_seq = None
        bg_source_desc = "显式 dark_grid"
    elif own_raw or own_px:
        # 当前镜存在可直接参与最终渲染的原始图片或 PX 视频，优先使用自己的素材。
        cur_raw_bg = own_raw
        cur_px_video = own_px
        cur_vis_preview = own_vis
        last_raw_bg = cur_raw_bg
        last_px_video = cur_px_video
        last_vis_preview = cur_vis_preview
        last_bg_origin_seq = seq
        bg_source_desc = "当前镜头 PX 视频" if own_px else "当前镜头背景图片"
    elif bg_prompt == "":
        # 只有用户明确留空背景提示词，才沿用上一镜背景（包括 PX 动态视频）。
        cur_raw_bg = last_raw_bg
        cur_px_video = last_px_video
        cur_vis_preview = last_vis_preview
        bg_source_desc = f"沿用镜头 {last_bg_origin_seq}" if last_bg_origin_seq else "无可继承背景，使用暗色网格"
    else:
        # 有明确背景提示词却没有对应素材：不再误用上一镜的图片/视频。
        # 使用暗色网格占位并明确报警，便于发现缓存错位，而不是输出错误背景。
        cur_raw_bg = None
        cur_px_video = None
        cur_vis_preview = own_vis
        missing_visual.append(seq)
        last_raw_bg = None
        last_px_video = None
        last_vis_preview = None
        last_bg_origin_seq = None
        bg_source_desc = "缺少本镜素材，使用暗色网格占位"

    if str(row.get("配音文字", "")).strip() and not has_voi:
        missing_voice.append(seq)

    # 严格按表格【片段时长】定长
    try:
        _sheet_dur = float(str(row.get("片段时长", "")).strip())
    except (ValueError, TypeError):
        _sheet_dur = 0.0

    if _sheet_dur > 0:
        dur = _sheet_dur
    elif has_voi:
        dur = voi_dur
    else:
        dur = 5.0

    v_bytes = voi_item["bytes"] if has_voi else create_silent_wav(dur)

    # 严格只核对第 3 页当前最新环境音（不读任何磁盘旧备份）
    sfx_prompt = str(row.get("背景音", "")).strip()
    valid_sfx_bytes = None
    cand_bytes = None

    idx_item = sfx_final_cache.get(idx) or sfx_cache.get(idx)
    idx_bytes = _extract_audio_bytes(idx_item)
    if _is_valid_audio_bytes(idx_bytes):
        item_prompt = str(idx_item.get("prompt", "")).strip() if isinstance(idx_item, dict) else ""
        clean_item_prompt = re.sub(r"^\[.*?\]\s*", "", item_prompt).strip()
        if not sfx_prompt or not clean_item_prompt or clean_item_prompt == sfx_prompt or sfx_prompt in item_prompt:
            cand_bytes = idx_bytes

    if not _is_valid_audio_bytes(cand_bytes) and sfx_prompt and sfx_prompt.lower() != "none":
        cand_bytes = sfx_by_prompt.get(sfx_prompt)

    if _is_valid_audio_bytes(cand_bytes):
        valid_sfx_bytes = cand_bytes
    elif sfx_prompt and sfx_prompt.lower() != "none":
        missing_sfx.append(seq)

    ready_scenes.append({
        "idx": idx,
        "seq": seq,
        "row": row,
        "duration": dur,
        "raw_bg_bytes": cur_raw_bg,
        "visual_bytes": cur_vis_preview if cur_vis_preview is not None else default_dark_vis_bytes,
        "px_video_bytes": cur_px_video,
        "bg_source_desc": bg_source_desc,
        "voice_bytes": v_bytes,
        "sfx_bytes": valid_sfx_bytes,
        "voice_text": str(row.get("配音文字", "")).strip(),
    })

total_video_sec = sum(s["duration"] for s in ready_scenes)

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("总分镜数", f"{len(ready_scenes)} 镜")
m2.metric("画面", f"{len(ready_scenes) - len(missing_visual)} / {len(ready_scenes)}")
m3.metric("配音", f"{len(ready_scenes) - len(missing_voice)} / {len(ready_scenes)}")
m4.metric("环境音", f"{len(ready_scenes) - len(missing_sfx)} / {len(ready_scenes)}")
m5.metric("成片时长", f"{total_video_sec:.1f} 秒")

if st.session_state.pop("_p4_show_refresh_summary", False):
    _px_scene_count = sum(1 for _sc in ready_scenes if _sc.get("px_video_bytes"))
    _image_scene_count = sum(1 for _sc in ready_scenes if _sc.get("raw_bg_bytes"))
    st.success(
        f"✅ 已重新读取第 1~3 页素材缓存：可用画面 {len(ready_scenes) - len(missing_visual)}/{len(ready_scenes)} 镜，"
        f"其中 PX 动态视频背景 {_px_scene_count} 镜、静态图片背景 {_image_scene_count} 镜；"
        f"配音 {len(ready_scenes) - len(missing_voice)} 镜，环境音 {len(ready_scenes) - len(missing_sfx)} 镜。"
    )

if missing_visual:
    st.warning(f"⚠️ 镜头 {', '.join(missing_visual)} 尚未在第一页生成专属画面（合成时将自动沿用上一镜背景）。")
if missing_voice:
    st.warning(f"⚠️ 镜头 {', '.join(missing_voice)} 尚未在第二页生成配音（合成时将暂用静音填充）。")
if missing_sfx:
    st.warning(f"⚠️ 镜头 {', '.join(missing_sfx)} 尚未在第三页生成环境音（合成时该镜将无环境底噪）。")

# 逐镜诊断：确认最新表格行、图表字段和最终选中的底图来源，避免缓存错位被静默掩盖。
with st.expander("🧰 Render 逐镜诊断（背景来源 / 图表类型 / 图表数据）", expanded=False):
    _diag_rows = []
    for _sc in ready_scenes:
        _row = _sc["row"]
        _diag_rows.append({
            "镜头": _sc["seq"],
            "背景提示词": str(_row.get("背景提示词", "")).strip()[:48],
            "最终底图来源": _sc.get("bg_source_desc", ""),
            "图表类型": str(_row.get("图表类型", "")).strip(),
            "图表数据": str(_row.get("图表数据", "")).strip()[:100],
            "背景图缓存": bool(_sc.get("raw_bg_bytes")),
            "PX 视频缓存": bool(_sc.get("px_video_bytes")),
        })
    st.dataframe(_diag_rows, hide_index=True, use_container_width=True)

# 可折叠框——渲染前画面核对
with st.expander("👀 核对第 4 页实际将要渲染的每镜底层素材（展开检查是否为最新）", expanded=False):
    chk_cols = st.columns(4)
    for _ci, _sc in enumerate(ready_scenes):
        with chk_cols[_ci % 4]:
            _tag = "🎬 动态视频" if _sc.get("px_video_bytes") else ("🖼️ 静态图" if _sc.get("raw_bg_bytes") else "⬛ 暗色网格")
            st.caption(f"镜头 {_sc['seq']} ｜ {_tag}")
            if _sc.get("raw_bg_bytes"):
                st.image(_sc["raw_bg_bytes"], use_container_width=True)
            elif _sc.get("visual_bytes"):
                st.image(_sc["visual_bytes"], use_container_width=True)
# 2. 成片渲染参数配置
st.markdown("---")
st.markdown("### 2. 后期包装与混音参数")

RES_OPTIONS = {
    "16:9 横屏高清 (1920x1080)": (1920, 1080),
    "9:16 竖屏高清 (1080x1920)": (1080, 1920),
    "16:9 横屏快速预览 (1280x720)": (1280, 720),
    "9:16 竖屏快速预览 (720x1280)": (720, 1280),
}

c_set1, c_set2, c_set3 = st.columns(3)
with c_set1:
    res_choice = st.selectbox("输出分辨率比例（推荐 1080p 发布）", list(RES_OPTIONS.keys()))
    out_size = RES_OPTIONS[res_choice]
    enable_kb = st.checkbox("启用背景图微幅景深推进（前景文字卡片始终保持静止）", value=DEFAULT_KEN_BURNS)
with c_set2:
    enable_sub = st.checkbox("自动切分并烧录中文字幕", value=True)
    sfx_vol = st.slider("环境音/动效音量", min_value=0.0, max_value=1.0, value=DEFAULT_SFX_VOLUME, step=0.05)
with c_set3:
    bgm_file = st.file_uploader("可选：全局BGM(MP3/WAV)", type=["mp3", "wav", "m4a"])
    bgm_vol = st.slider("视频/BGM音量", min_value=0.0, max_value=0.5, value=DEFAULT_BGM_VOLUME, step=0.02)

# 3. 一键合成成片
st.markdown("---")
if st.button("🚀 一键合成最终高清 MP4 视频成片", type="primary", use_container_width=True):
    prog = st.progress(0)
    stat = st.empty()
    try:
        gc.collect()
        bgm_data = bgm_file.read() if bgm_file else None
        mp4_path = render_full_video(
            scenes=ready_scenes,
            size=out_size,
            enable_ken_burns=enable_kb,
            enable_subtitles=enable_sub,
            sfx_volume=sfx_vol,
            bgm_bytes=bgm_data,
            bgm_volume=bgm_vol,
            progress_bar=prog,
            status_box=stat,
        )
        # 新视频渲染成功后再删掉所有旧成片，确保磁盘只留最新 1 份且失败不丢旧版
        export_dir = os.path.dirname(mp4_path)
        for fname in os.listdir(export_dir):
            fpath = os.path.join(export_dir, fname)
            if fname.startswith("final_video_") and fname.endswith(".mp4") and os.path.abspath(fpath) != os.path.abspath(mp4_path):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
        _store["final_rendered_mp4"] = mp4_path
        stat.success("🎉 1080p 高清视频成片渲染成功！已自动替换旧成片。")
    except Exception as e:
        st.error(f"合成失败：{e}")

# 4. 成片预览与下载（刷新网页自动找回最新成片，不占 1GB 内存）
saved_video = _store.get("final_rendered_mp4")
if not (isinstance(saved_video, str) and os.path.exists(saved_video)):
    export_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
    if os.path.isdir(export_dir):
        mp4_files = [
            os.path.join(export_dir, f)
            for f in os.listdir(export_dir)
            if f.startswith("final_video_") and f.endswith(".mp4")
        ]
        if mp4_files:
            mp4_files.sort(key=os.path.getmtime, reverse=True)
            saved_video = mp4_files[0]
            _store["final_rendered_mp4"] = saved_video

if saved_video and (isinstance(saved_video, bytes) or os.path.exists(saved_video)):
    st.markdown("### 3. 成片预览与导出")
    st.video(saved_video)
    if isinstance(saved_video, str):
        with open(saved_video, "rb") as _vf:
            st.download_button(
                label="⬇️ 下载最终 1080p 高清 MP4 视频成片",
                data=_vf,
                file_name=os.path.basename(saved_video),
                mime="video/mp4",
                type="primary",
                use_container_width=True,
            )