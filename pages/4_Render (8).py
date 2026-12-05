from io import BytesIO
from functools import lru_cache
from pathlib import Path
import gc
import hashlib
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
NO_VOICE_MIN_DURATION_SEC = 3.0                 # 无配音分镜最短时长（秒）
NO_VOICE_SECONDS_PER_CHAR = 0.28                # 无配音分镜：每个有效图表字符折算秒数
PREVIEW_MAX_SIDE = 550                          # 网页预览最长边，降低 Streamlit 内存占用
RENDER_FPS = 30                                   # 全片统一帧率；逐镜先定帧数，再直接拼接

# 8. 标题文字效果配置
TITLE_SHADOW_ENABLE = True               # 总开关：是否开启标题文字阴影
TITLE_SHADOW_OFFSET_X = 2                # 阴影水平偏移量（像素）
TITLE_SHADOW_OFFSET_Y = 3                # 阴影垂直偏移量（像素）
TITLE_SHADOW_COLOR = (0, 0, 0)           # 阴影颜色（RGB）
TITLE_SHADOW_ALPHA = 180                 # 阴影透明度 0-255（越大越不透明）
TITLE_AUTO_WRAP = True                   # 标题超宽是否自动换行
TITLE_MAX_WIDTH_RATIO = 0.75             # 普通模式标题最大宽度占画面比例
BUBBLE_TITLE_MAX_WIDTH_RATIO = 0.7       # Bubble模式大标题最大宽度占画面比例

# 9. 图表人物避让配置
CHART_AVOID_CHAR_ENABLE = True           # 有人物时图表是否自动避让
CHART_AVOID_CHAR_RATIO = 0.28            # 人物侧图表避让的宽度比例（占画面总宽度）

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
        "scene_cache_meta": {},
        "audio_cache": {},
        "voice_cache": {},
        "sfx_cache": {},
        "sfx_final_cache": {},
        "final_rendered_mp4": None,
        "final_rendered_preview": None,
    }


def _normalize_seq_value(value) -> str:
    """统一缓存元数据和表格中的序号格式，如 1、1.0、' 1 ' 均转为 '1'。"""
    raw = str(value if value is not None else "").strip()
    if not raw:
        return ""
    try:
        number = float(raw)
        if number.is_integer():
            return str(int(number))
    except (TypeError, ValueError):
        pass
    return raw


def _norm_seq_id(row: dict, fallback_idx: int) -> str:
    raw = _normalize_seq_value(row.get("序号", ""))
    return raw or str(fallback_idx + 1)


def _index_cache_item(cache: dict, idx: int, seq: str | None = None):
    """原 Render 使用 0-based 分镜索引；禁止把普通数字序号当作另一行的索引兜底。"""
    if not isinstance(cache, dict):
        return None
    for key in (idx, str(idx)):
        if key in cache:
            return cache[key]
    if seq:
        for key in (f"seq:{seq}", f"scene:{seq}"):
            if key in cache:
                return cache[key]
    return None

def sync_sheet_and_retag_caches() -> list[dict]:
    """强制抓取 Google 表格最新值；素材缓存不搬动，始终通过第一页 seq 元数据定位。"""
    # fetch_motion_records 使用了 ttl 缓存；用户点击“抓取并匹配”必须绕过这层短缓存。
    try:
        fetch_motion_records.clear()
    except Exception:
        pass
    new_records = fetch_motion_records()
    if not new_records:
        raise RuntimeError("Google 表格没有返回分镜数据；本次不修改现有缓存和成片。")
    _store["script_data"] = new_records
    st.session_state["script_data"] = new_records
    st.session_state["_p4_sheet_synced"] = True
    return new_records

_store = get_global_store()
_store.setdefault("scene_cache_meta", {})  # 兼容旧版本 cache_resource 对象
_CACHE_DICT_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "scene_cache_meta",
    "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)

# 跨页面共享缓存统一以 session_state 当前会话的字典为准。
# 每个页面各自定义的 cache_resource 可能不是同一个 Python 对象；不要用本页旧 store 覆盖其他页刚生成的素材。
for _key in _CACHE_DICT_KEYS:
    _ss_val = st.session_state.get(_key)
    _st_val = _store.get(_key)
    if isinstance(_ss_val, dict):
        _store[_key] = _ss_val
    elif isinstance(_st_val, dict):
        st.session_state[_key] = _st_val
if isinstance(st.session_state.get("script_data"), list) and st.session_state.get("script_data"):
    _store["script_data"] = st.session_state["script_data"]
elif _store.get("script_data"):
    st.session_state["script_data"] = _store["script_data"]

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


def _get_motion_worksheet():
    sheet_url = get_config(["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL)
    gcp_key = get_config(["GCP_SA_KEY", "gcp_sa_key"])
    if not gcp_key:
        raise RuntimeError("缺少 GCP_SA_KEY / gcp_sa_key，无法读取 Google 表格。")
    creds_info = json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    return gspread.authorize(creds).open_by_url(sheet_url).worksheet(TAB_NAME_MOTION)


def fetch_motion_records() -> list[dict]:
    ws = _get_motion_worksheet()
    all_values = ws.get_all_values()
    if not all_values or len(all_values) < 2:
        return []
    headers = [str(h).strip() for h in all_values[0]]
    records = []
    for sheet_row_no, row in enumerate(all_values[1:], start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        rec = {h: (row[idx] if idx < len(row) else "") for idx, h in enumerate(headers) if h}
        rec["__sheet_row_number"] = sheet_row_no
        records.append(rec)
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
def _wrap_text(text: str, font, max_width: int) -> list[str]:
    """中文标题自动换行：按字符逐个累加，超过最大宽度就折行；保留原有 [高亮] 标记语法"""
    if not text or max_width <= 0:
        return [text]
    lines = []
    current_line = ""
    current_width = 0
    # 先保留高亮标记，逐字符计算宽度
    i = 0
    in_highlight = False
    while i < len(text):
        # 识别 [高亮] 标记，不计入显示宽度
        if text[i] == '[' and not in_highlight:
            end = text.find(']', i)
            if end != -1:
                current_line += text[i:end+1]
                i = end + 1
                continue
        ch = text[i]
        ch_bbox = font.getbbox(ch)
        ch_w = ch_bbox[2] - ch_bbox[0]
        if current_width + ch_w > max_width and current_line:
            lines.append(current_line)
            current_line = ""
            current_width = 0
        current_line += ch
        current_width += ch_w
        i += 1
    if current_line:
        lines.append(current_line)
    return lines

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

        # 图表可用区域：有人物时按配置自动避让对应侧边，所有图表类型统一复用
    if CHART_AVOID_CHAR_ENABLE and char_pos == "left":
        area_left = int(w * CHART_AVOID_CHAR_RATIO)
    else:
        area_left = int(w * 0.08)
    if CHART_AVOID_CHAR_ENABLE and char_pos == "right":
        area_right = int(w * (1.0 - CHART_AVOID_CHAR_RATIO))
    else:
        area_right = int(w * 0.92)
    area_w = area_right - area_left

# 1A. 独立图层：顶层人物立绘（支持静态 PNG/WebP 与动态 GIF）
    char_spec = str(row.get("出场人物", "")).strip()
    if char_spec and "-" in char_spec and char_pos in ("left", "right"):
        c_name, c_expr = char_spec.split("-", 1)
        # Render 匹配阶段已把人物文件路径写入 row；优先使用同一份已核对资源。
        if "__render_character_path" in row:
            selected = row.get("__render_character_path")
            candidate_paths = [selected] if selected and os.path.isfile(selected) else []
        else:
            candidate_paths = [
                os.path.join(CHARACTER_DIR, c_name.strip(), f"{c_expr.strip()}{ext}")
                for ext in (".gif", ".png", ".webp")
            ]
        for c_file in candidate_paths:
            if os.path.exists(c_file):
                if Path(c_file).suffix.lower() == ".gif":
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
            title_ratio = TITLE_FONT_RATIO * 2 if chart_type == "bubble" else TITLE_FONT_RATIO
            font_lg = get_chinese_font(int(h * title_ratio), is_title=True)
            font_sub = get_chinese_font(int(h * SUBTITLE_FONT_RATIO), is_title=False)
            parts = title_raw.split("|")
            main_title = parts[0]
            
            # 计算标题最大宽度
            if chart_type == "bubble":
                max_title_w = int(area_w * BUBBLE_TITLE_MAX_WIDTH_RATIO)
            else:
                max_title_w = int(w * TITLE_MAX_WIDTH_RATIO)
            
            # 主标题换行处理：优先识别表格内的 \n 手动换行，超宽再自动折行
            manual_lines = main_title.split("\n")
            title_lines = []
            for ml in manual_lines:
                if TITLE_AUTO_WRAP:
                    title_lines.extend(_wrap_text(ml, font_lg, max_title_w))
                else:
                    title_lines.append(ml)
            
            # 计算标题整体垂直起始位置
            line_height = int(h * title_ratio * 1.2)
            total_title_h = line_height * len(title_lines)
            
            if chart_type == "bubble":
                center_x = (area_left + area_right) // 2
                ty = int(h * 0.32) - total_title_h // 2 + line_height // 2
            else:
                tx = int(w * 0.08)
                ty = int(h * 0.08)
            
            # 逐行绘制标题（阴影 + 原色），保留 [关键词] 高亮
            for line_idx, line_text in enumerate(title_lines):
                # 解析当前行的高亮分段
                tokens = []
                total_line_w = 0
                for token in re.split(r"(\[.*?\])", line_text):
                    if not token:
                        continue
                    if token.startswith("[") and token.endswith("]"):
                        clean_t, col = token[1:-1], COLOR_TITLE_HIGHLIGHT
                    else:
                        clean_t, col = token, COLOR_TITLE_MAIN
                    tb = b_draw.textbbox((0, 0), clean_t, font=font_lg)
                    tw = tb[2] - tb[0]
                    tokens.append((clean_t, col, tw))
                    total_line_w += tw + 4
                if tokens:
                    total_line_w -= 4
                
                # 计算当前行X坐标
                if chart_type == "bubble":
                    cur_x = center_x - total_line_w // 2
                else:
                    cur_x = tx
                cur_y = ty + line_idx * line_height
                
                # 先画阴影
                if TITLE_SHADOW_ENABLE:
                    shadow_x = cur_x + TITLE_SHADOW_OFFSET_X
                    shadow_y = cur_y + TITLE_SHADOW_OFFSET_Y
                    shadow_cur = shadow_x
                    for clean_t, _, tw in tokens:
                        b_draw.text(
                            (shadow_cur, shadow_y), clean_t,
                            fill=(*TITLE_SHADOW_COLOR, TITLE_SHADOW_ALPHA),
                            font=font_lg
                        )
                        shadow_cur += tw + 4
                
                # 再画原色标题
                for clean_t, col, tw in tokens:
                    b_draw.text((cur_x, cur_y), clean_t, fill=col, font=font_lg)
                    cur_x += tw + 4
            
            # 副标题绘制（加阴影 + 位置适配）
            if len(parts) > 1 and parts[1].strip():
                sub_str = parts[1].strip()
                if chart_type == "bubble":
                    sb = b_draw.textbbox((0, 0), sub_str, font=font_sub)
                    sub_x = ((area_left + area_right) // 2) - (sb[2] - sb[0]) // 2
                    sub_y = ty + total_title_h + int(h * 0.03)
                else:
                    sub_x = tx
                    sub_y = ty + total_title_h + int(h * 0.02)
                
                if TITLE_SHADOW_ENABLE:
                    b_draw.text(
                        (sub_x + TITLE_SHADOW_OFFSET_X, sub_y + TITLE_SHADOW_OFFSET_Y),
                        sub_str,
                        fill=(*TITLE_SHADOW_COLOR, TITLE_SHADOW_ALPHA),
                        font=font_sub
                    )
                b_draw.text((sub_x, sub_y), sub_str, fill=COLOR_SUBTITLE, font=font_sub)
            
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
            draw_metal_line(ImageDraw.Draw(axis_c), [(area_left, area_bottom), (area_right, area_bottom)], (0, 0, 0), width=max(2, int(h * 0.0025)))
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
                layers.append({"png": lbuf.getvalue(), "start": 0.65, "dir": "right", "cue": None})

                for i, (px, py, label, disp_v, raw_v) in enumerate(pts):
                    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    d = ImageDraw.Draw(c)
                    r_dot = max(10, int(h * 0.013))
                    d.ellipse([px - r_dot, py - r_dot, px + r_dot, py + r_dot], fill=(*COLOR_TITLE_HIGHLIGHT, 255), outline=(255, 255, 255, 245), width=3)
                    d.text((px - int(w * 0.025), py - int(h * 0.075)), disp_v, fill=COLOR_TITLE_MAIN, font=font_sm)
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
                    d.text((bx, by - int(h * 0.072)), disp_v, fill=COLOR_TITLE_MAIN, font=font_sm)
                    d.text((bx, area_bottom + int(h * 0.005)), label, fill=(235, 240, 248, 255), font=font_sm)

                    buf = BytesIO()
                    c.save(buf, format="PNG")
                    t_start = 0.6 + (i * (usable_span / count))
                    layers.append({"png": buf.getvalue(), "start": t_start, "role": "bar", "anchor_y": area_bottom, "cue": "pop"})

    # 用户指定的图层顺序：背景底图（FFmpeg base）→ 人物 GIF/立绘 → 图表 → 标题文字。
    # 中文字幕在全片拼接后烧录，因此自然处于所有图层的最上方。
    def _layer_priority(layer):
        role = layer.get("role")
        if role == "character":
            return 10
        if role == "title":
            return 30
        return 20  # timeline / line / bar / card / bubble 等图表图层

    layers.sort(key=_layer_priority)  # Python 稳定排序，保持同类图层原本的出场顺序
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
    """严格按每镜 Google 表格片段时长累计时间轴，按标点与字数比例切分 SRT 字幕"""
    srt_blocks = []
    sub_idx = 1
    cursor_t = 0.0

    for sc in scenes:
        dur = float(sc["duration"])
        scene_start = float(sc.get("timeline_start", cursor_t))
        scene_end = float(sc.get("timeline_end", scene_start + dur))
        subtitle_span = max(0.001, scene_end - scene_start)
        text = sc["voice_text"].strip()
        if not text:
            cursor_t = scene_end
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
        local_t = scene_start
        for i, ch in enumerate(chunks):
            seg_dur = subtitle_span * (len(ch) / total_chars)
            end_t = scene_end if i == len(chunks) - 1 else (local_t + seg_dur)
            srt_blocks.append(
                f"{sub_idx}\n{format_srt_time(local_t)} --> {format_srt_time(end_t)}\n{ch}\n"
            )
            sub_idx += 1
            local_t = end_t

        cursor_t = scene_end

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


@lru_cache(maxsize=256)
def _probe_media_duration(path: str) -> float:
    """读取媒体文件总时长（秒）；读取失败返回 0.0。"""
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        return max(0.0, float((proc.stdout or "0").strip())) if proc.returncode == 0 else 0.0
    except Exception:
        return 0.0


def _safe_video_start(path: str, start: float, fps: int) -> float:
    """起播点不能超过素材时长，否则取不到画面。"""
    start = max(0.0, float(start or 0.0))
    if start <= 0.0:
        return 0.0
    dur = _probe_media_duration(path)
    return min(start, max(0.0, dur - 0.5)) if dur > 0 else start


def _make_bg_exact_video(src_path: str, out_path: str, start: float, dur: float,
                         size: tuple, fps: int) -> bool:
    """
    把背景视频做成“正好够本镜用”的一段：素材播完就定格最后一帧。
    只用 -ss / loop / scale / crop / fps / trim / concat 这些最基础的滤镜，
    不依赖 tpad，避免不同 FFmpeg 版本行为不一致。
    """
    w, h = int(size[0]), int(size[1])
    dur = max(0.1, float(dur))
    pad = dur + 1.0                      # 多补 1 秒，交给主链的 trim=end_frame 精确截断
    start = max(0.0, float(start))
    still_png = out_path + ".last.png"
    scale_chain = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={w}:{h},fps={fps},format=yuv420p"
    )
    try:
        # 1) 抽素材的最后一帧（-update 1 会逐帧覆盖同一张图，留下的就是最后一帧）
        subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-1", "-i", src_path, "-update", "1", "-q:v", "2", still_png],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        if not (os.path.isfile(still_png) and os.path.getsize(still_png) > 0):
            return False

        remain = max(0.0, _probe_media_duration(src_path) - start)
        still_part = f"[1:v]{scale_chain},trim=duration={pad:.3f},setpts=PTS-STARTPTS"
        if remain >= 0.10:
            # 2) 素材尾段 + 静帧，拼成一段够长的视频
            graph = (
                f"[0:v]{scale_chain},trim=duration={dur:.3f},setpts=PTS-STARTPTS[a];"
                f"{still_part}[b];"
                f"[a][b]concat=n=2:v=1:a=0,trim=duration={pad:.3f},"
                f"setpts=PTS-STARTPTS,format=yuv420p[v]"
            )
        else:
            # 起播点已经越过素材末尾：整段直接用定格帧
            graph = f"{still_part},format=yuv420p[v]"

        run_ffmpeg([
            "ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", src_path,
            "-loop", "1", "-i", still_png,
            "-filter_complex", graph, "-map", "[v]", "-t", f"{pad:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "2",
            "-pix_fmt", "yuv420p", "-r", str(fps), "-vsync", "cfr", out_path,
        ])
        return os.path.isfile(out_path) and os.path.getsize(out_path) > 1024
    except Exception:
        return False
    finally:
        try:
            os.remove(still_png)
        except OSError:
            pass


def run_ffmpeg(cmd: list[str]):
    # 默认日志级别改为 error，避免长视频把大量 FFmpeg 日志堆进 1GB 进程内存。
    cmd = list(cmd)
    if cmd and os.path.basename(str(cmd[0])).lower().startswith("ffmpeg"):
        insert_at = 1
        if "-loglevel" not in cmd:
            cmd[insert_at:insert_at] = ["-hide_banner", "-loglevel", "error", "-nostats"]
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 渲染出错：\n{(proc.stderr or '')[-1600:]}")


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
    fps = RENDER_FPS

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []
        whoosh_wav = make_ui_cue_wav("whoosh")
        pop_wav = make_ui_cue_wav("pop")

        # 合并配音按“整组”处理：同一条源 WAV 只从组内第一个镜头开始播放，
        # 连续覆盖组内所有已标记镜头；绝不在第一个镜头结束时截断。
        # 视频镜头仍各自按 Google 表格时长切分，合并人声在最终全片时间轴上单独混入。
        merged_voice_groups = {}
        for scene in scenes:
            source = scene.get("voice_source_bytes")
            if not isinstance(source, (bytes, bytearray)) or not source:
                continue
            # 用配音缓存中的稳定 group_id 分组，不依赖 Python bytes 对象的 id。
            # 即使多个镜头/缓存读取返回了不同 bytes 对象，只要属于同一配音组也会连续播放。
            key = str(scene.get("voice_source_id") or hashlib.sha256(source).hexdigest())
            group = merged_voice_groups.setdefault(key, {
                "bytes": source,
                "start": float(scene.get("timeline_start", 0.0)),
                "end": float(scene.get("timeline_end", 0.0)),
                "source_start": max(0.0, float(scene.get("voice_start", 0.0) or 0.0)),
            })
            group["start"] = min(group["start"], float(scene.get("timeline_start", 0.0)))
            group["end"] = max(group["end"], float(scene.get("timeline_end", 0.0)))
            group["source_start"] = min(
                group["source_start"],
                max(0.0, float(scene.get("voice_start", 0.0) or 0.0)),
            )

        for i, sc in enumerate(scenes):
            # duration 在匹配阶段已按规则确定；渲染阶段不再二次覆盖，避免字幕/画面时间轴分叉。
            dur = float(sc["duration"])
            frame_count = int(sc.get("frame_count") or max(1, round(dur * fps)))

            status_box.info(
                f"🎬 正在高清渲染镜头 {sc.get('seq', i + 1)}（{i + 1}/{len(scenes)} · "
                f"{sc.get('bg_media_kind', 'image')} · {w}x{h} · {dur:.2f}s）..."
            )

            # 1. 生成当前镜头的依次出场前景图层
            fg_layers = build_animated_fg_layers(sc["row"], (w, h), duration=dur)

# 2. 准备本镜音轨（人声 + 表格背景音 + 卡片弹出卡点音效 + 实拍视频原声）
            # 独立配音仍按单镜输出；合并配音不在单镜阶段切片，避免第一个镜头结束时
            # 把后续镜头的连续配音截掉。整组人声会在全片拼接后按组起点统一叠加。
            voice_source = sc.get("voice_source_bytes")
            if isinstance(voice_source, (bytes, bytearray)) and voice_source:
                voice_path = os.path.join(tmpdir, f"voice_silence_{i}.wav")
                with open(voice_path, "wb") as f:
                    f.write(create_silent_wav(float(sc["duration"])))
                audio_inputs = ["-i", voice_path]
            else:
                voice_path = os.path.join(tmpdir, f"voice_{i}.audio")
                with open(voice_path, "wb") as f:
                    f.write(sc.get("voice_bytes") or create_silent_wav(float(sc["duration"])))
                audio_inputs = ["-i", voice_path]
            voice_filter = f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={DEFAULT_VOICE_GAIN},apad[v]"
            filter_parts = [voice_filter]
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
            bg_motion_bytes = sc.get("bg_motion_bytes") or sc.get("px_video_bytes")
            bg_motion_kind = sc.get("bg_media_kind", "video")
            raw_vid_path = None
            if bg_motion_bytes:
                bg_ext = _media_suffix(bg_motion_bytes, bg_motion_kind)
                raw_vid_path = os.path.join(tmpdir, f"bg_motion_{i}{bg_ext}")
                with open(raw_vid_path, "wb") as f:
                    f.write(bg_motion_bytes)

                # 视频背景若有音轨，按“视频/BGM音量”混入；GIF/无音轨素材自然跳过。
                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", raw_vid_path],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                ) if bg_motion_kind == "video" else None
                if probe and probe.returncode == 0 and "audio" in probe.stdout and bgm_volume > 0:
                    audio_inputs.extend(["-fflags", "+genpts", "-i", raw_vid_path])
                    
                    video_audio_start = max(0.0, float(sc.get("bg_video_start", 0.0)))
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                        f"atrim=start={video_audio_start:.6f},"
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

            bg_motion_bytes = sc.get("bg_motion_bytes") or sc.get("px_video_bytes")
            bg_motion_kind = sc.get("bg_media_kind", "video")
            if bg_motion_bytes:
                bg_ext = _media_suffix(bg_motion_bytes, bg_motion_kind)
                raw_vid_path = os.path.join(tmpdir, f"bg_motion_{i}{bg_ext}")
                if not os.path.exists(raw_vid_path):
                    with open(raw_vid_path, "wb") as f:
                        f.write(bg_motion_bytes)
                # 连续视频：从本片段对应的原视频时间位置开始解码
                video_start = 0.0
                if bg_motion_kind == "video":
                    video_start = _safe_video_start(raw_vid_path, sc.get("bg_video_start", 0.0), fps)
                    # 素材比本镜短：先把背景补成“播完定格最后一帧”的整段视频。
                    # 主滤镜链拿到的永远是一条够长的普通视频，不再依赖 tpad 补帧。
                    if _probe_media_duration(raw_vid_path) - video_start < dur - 0.02:
                        _exact_path = os.path.join(tmpdir, f"bg_exact_{i}.mp4")
                        if _make_bg_exact_video(raw_vid_path, _exact_path, video_start, dur, (w, h), fps):
                            raw_vid_path = _exact_path
                            video_start = 0.0

                # GIF 保持循环；视频只解码一次，不足部分已在上一步补成定格帧。
                if bg_motion_kind == "gif":
                    vid_inputs.extend(["-stream_loop", "-1", "-i", raw_vid_path])
                else:
                    vid_inputs.extend(["-fflags", "+genpts", "-i", raw_vid_path])

                video_trim = (
                    f"trim=start={video_start:.6f},setpts=PTS-STARTPTS,"
                    if bg_motion_kind == "video" and video_start > 0
                    else ""
                )

                vf_chains.append(
                    f"[0:v]{video_trim}"
                    f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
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
                    vid_inputs.extend(["-stream_loop", "-1", "-i", lyr["gif_path"]])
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
                        f"[{prev_pad}][{scaled_pad}]overlay=x='{x_expr}':y='{y_expr}':enable='gte(t,{t0:.2f})'[{next_pad}]"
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

            # 保证最终前景合成流至少有本镜目标帧数；素材提前 EOF 时只冻结本镜最后一帧，
            # 不会让后续镜头被连带截短。trim=end_frame 锁定逐镜帧数。
            vf_chains.append(
                f"[{prev_pad}]tpad=stop_mode=clone:stop_duration={dur:.3f},"
                f"fps={fps},trim=end_frame={frame_count},settb=AVTB,"
                f"setpts=N/({fps}*TB),format=yuv420p[vout]"
            )
            vid_inputs.extend(["-i", mixed_audio_path])
            audio_map_idx = v_in_idx

            # 使用 CRF 17 视觉无损高画质 + 限制 2 线程防爆 1GB 内存
            run_ffmpeg([
                "ffmpeg", "-y", *vid_inputs,
                "-filter_complex", ";".join(vf_chains),
                "-map", "[vout]", "-map", f"{audio_map_idx}:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "2",
                "-pix_fmt", "yuv420p", "-r", str(fps), "-vsync", "cfr", "-video_track_timescale", "90000",
                "-frames:v", str(frame_count),
                "-af", f"aresample=44100,asetpts=PTS-STARTPTS,apad,atrim=duration={dur:.3f}",
                "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                clip_out,
            ])
            # 逐镜验证：任何一镜明显短于预定时长，都不继续拼接成“一闪而过”的错误成片。
            clip_probe = subprocess.run(
                ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                 "format=duration:stream=codec_type,nb_frames,nb_read_frames,avg_frame_rate",
                 "-of", "json", clip_out],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                clip_info = json.loads(clip_probe.stdout or "{}")
                clip_actual = float(clip_info.get("format", {}).get("duration", 0) or 0)
                clip_video = next((x for x in clip_info.get("streams", []) if x.get("codec_type") == "video"), {})
                raw_frames = str(clip_video.get("nb_read_frames", clip_video.get("nb_frames", "0")) or "0").strip()
                clip_frames = int(raw_frames) if raw_frames.isdigit() else 0
            except Exception:
                clip_actual, clip_frames = 0.0, 0
            if clip_probe.returncode != 0 or clip_frames != frame_count:
                raise RuntimeError(
                    f"镜头 {sc.get('seq', i + 1)} 输出帧数不符：目标 {frame_count} 帧 "
                    f"（约 {frame_count / fps:.3f}s），实际 {clip_frames} 帧，容器 {clip_actual:.3f}s。"
                    "本镜未通过校验，已停止拼接；旧成片不会被覆盖。"
                )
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
        total_dur = sum(float(s["duration"]) for s in scenes)
        expected_total_frames = sum(int(s.get("frame_count") or max(1, round(float(s["duration"]) * fps))) for s in scenes)
        # 所有 clip 在上一阶段已被编码为相同分辨率、30fps、H.264、AAC、像素格式和音频参数。
        # 因此这里只做 concat demuxer stream copy：不再二次 setpts/fps/转码，避免整片视频尾部掉帧。
        run_ffmpeg([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy", "-movflags", "+faststart", merged_mp4,
        ])

        current_mp4 = merged_mp4

        # 5. 将每条合并配音作为一个连续音频组，从该组第一个镜头的时间轴位置开始播放。
        # 音频一直延续到整组镜头范围结束（或源 WAV 自然结束），不会在首镜时长处截断。
        if merged_voice_groups:
            voice_inputs = ["-i", current_mp4]
            voice_filters = []
            voice_labels = ["[0:a]"]
            for group_no, group in enumerate(merged_voice_groups.values(), start=1):
                voice_path = os.path.join(tmpdir, f"voice_group_{group_no}.audio")
                with open(voice_path, "wb") as f:
                    f.write(group["bytes"])
                voice_inputs.extend(["-ss", f"{group['source_start']:.3f}", "-i", voice_path])
                input_idx = group_no
                delay_ms = max(0, int(round(group["start"] * 1000)))
                group_span = max(0.01, float(group["end"] - group["start"]))
                label = f"[mergedvoice{group_no}]"
                voice_filters.append(
                    f"[{input_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                    f"volume={DEFAULT_VOICE_GAIN},atrim=duration={group_span:.3f},"
                    f"asetpts=PTS-STARTPTS,adelay={delay_ms}|{delay_ms}{label}"
                )
                voice_labels.append(label)
            voice_filters.append(
                f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:duration=first:"
                f"dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
            )
            voice_mixed_mp4 = os.path.join(tmpdir, "with_merged_voice.mp4")
            run_ffmpeg([
                "ffmpeg", "-y", *voice_inputs,
                "-filter_complex", ";".join(voice_filters),
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                voice_mixed_mp4,
            ])
            current_mp4 = voice_mixed_mp4

        # 6. 可选：混入全局背景音乐 BGM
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
                bgm_mp4,
            ])
            current_mp4 = bgm_mp4

        # 7. 可选：烧录中文字幕（自动适配 1080p/720p 比例，高画质输出）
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
                "-vsync", "0", "-movflags", "+faststart",
                "-c:a", "copy", final_mp4,
            ])
        else:
            final_mp4 = current_mp4

        # 无论是否烧录字幕/混入全局 BGM，最终统一重封装 faststart，保证网页播放器能尽早读取 moov atom。
        faststart_mp4 = os.path.join(tmpdir, "final_faststart.mp4")
        run_ffmpeg([
            "ffmpeg", "-y", "-i", current_mp4 if not enable_subtitles else final_mp4,
            "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            "-movflags", "+faststart",
            faststart_mp4,
        ])
        if not os.path.isfile(faststart_mp4) or os.path.getsize(faststart_mp4) < 1024:
            raise RuntimeError("最终 MP4 文件为空或过小，已停止覆盖旧成片。")
        probe_final = subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height,duration,nb_frames,nb_read_frames,avg_frame_rate",
             "-of", "json", faststart_mp4],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        if probe_final.returncode != 0:
            raise RuntimeError(f"最终 MP4 校验失败：{probe_final.stderr[-1000:]}")
        try:
            probe_info = json.loads(probe_final.stdout or "{}")
            final_duration = float(probe_info.get("format", {}).get("duration", 0) or 0)
            video_stream = next((x for x in probe_info.get("streams", []) if x.get("codec_type") == "video"), None)
            has_video_stream = video_stream is not None
            raw_frames = str((video_stream or {}).get("nb_read_frames", (video_stream or {}).get("nb_frames", "0")) or "0").strip()
            final_video_frames = int(raw_frames) if raw_frames.isdigit() else 0
        except Exception:
            final_duration, has_video_stream, final_video_frames = 0.0, False, 0
        expected_duration = sum(float(s["duration"]) for s in scenes)
        expected_total_frames = sum(int(s.get("frame_count") or max(1, round(float(s["duration"]) * fps))) for s in scenes)
        if not has_video_stream or final_duration <= 0:
            raise RuntimeError("最终 MP4 未检测到有效视频流或时长为 0，旧成片已保留。")
        if final_video_frames <= 0:
            raise RuntimeError("FFprobe 无法读取最终视频帧数，不能确认每个镜头都完整，旧成片已保留。")
        if abs(final_video_frames - expected_total_frames) > 1:
            actual_video_duration = final_video_frames / fps
            raise RuntimeError(
                f"最终视频帧数与逐镜计划不一致：目标 {expected_total_frames} 帧 "
                f"（约 {expected_total_frames / fps:.2f}s），实际 {final_video_frames} 帧 "
                f"（约 {actual_video_duration:.2f}s）；旧成片已保留。"
            )
        # MP4 音频 AAC 编码会有少量封装延迟；以视频帧数作为画面完整性的准据。
        duration_tolerance = max(1.0, len(scenes) / fps + 0.2)
        if abs(final_duration - expected_duration) > duration_tolerance:
            raise RuntimeError(
                f"最终文件容器时长异常：表格时间轴 {expected_duration:.2f}s，容器 {final_duration:.2f}s。"
                "视频帧数已单独核对；为避免音画时间轴不一致，旧成片已保留。"
            )

        persist_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
        os.makedirs(persist_dir, exist_ok=True)
        export_stamp = time.time_ns()
        out_disk_path = os.path.join(persist_dir, f"final_video_{export_stamp}.mp4")
        temp_export_path = out_disk_path + ".part"
        import shutil
        shutil.copyfile(faststart_mp4, temp_export_path)
        if os.path.getsize(temp_export_path) != os.path.getsize(faststart_mp4):
            raise RuntimeError("导出文件复制不完整，已保留旧成片。")
        os.replace(temp_export_path, out_disk_path)

        # 生成轻量网页预览，高清原片仅用于下载，避免浏览器预览额外占用大量内存。
        preview_path = os.path.join(persist_dir, f"preview_{export_stamp}.mp4")
        run_ffmpeg([
            "ffmpeg", "-y", "-i", out_disk_path,
            "-vf", f"scale={PREVIEW_MAX_SIDE}:{PREVIEW_MAX_SIDE}:force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-threads", "1",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", preview_path,
        ])
        preview_ok = os.path.isfile(preview_path) and os.path.getsize(preview_path) >= 1024
        if preview_ok:
            preview_probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", preview_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                preview_info = json.loads(preview_probe.stdout or "{}")
                preview_ok = preview_probe.returncode == 0 and float(preview_info.get("format", {}).get("duration", 0) or 0) > 0
                preview_ok = preview_ok and any(x.get("codec_type") == "video" for x in preview_info.get("streams", []))
            except Exception:
                preview_ok = False
        if not preview_ok:
            # 预览转码失败不影响已经校验成功的高清原片导出。
            try:
                os.remove(preview_path)
            except OSError:
                pass
            preview_path = out_disk_path

        progress_bar.progress(1.0)
        st.session_state["_p4_last_render_duration"] = final_duration
        st.session_state["_p4_last_render_preview"] = preview_path
        return out_disk_path

# ==============================================================================
# 🧩 【素材适配、片段标记解析、逐镜时长和 Google Sheet 回填】
# ============================================================================== 
def _extract_binary(item, preferred_keys=()):
    if isinstance(item, (bytes, bytearray)):
        return bytes(item)
    if isinstance(item, Image.Image):
        buf = BytesIO()
        item.save(buf, format="PNG")
        return buf.getvalue()
    if isinstance(item, dict):
        keys = tuple(preferred_keys) + (
            "bytes", "audio_bytes", "video_bytes", "image_bytes", "raw_bytes",
            "preview_bytes", "data", "content", "image", "video", "gif",
        )
        for key in keys:
            value = item.get(key)
            if isinstance(value, (bytes, bytearray)) and value:
                return bytes(value)
            if isinstance(value, Image.Image):
                buf = BytesIO()
                value.save(buf, format="PNG")
                return buf.getvalue()
            if hasattr(value, "getvalue"):
                try:
                    data = value.getvalue()
                    if isinstance(data, (bytes, bytearray)) and data:
                        return bytes(data)
                except Exception:
                    pass
            if isinstance(value, str) and os.path.isfile(value):
                try:
                    with open(value, "rb") as f:
                        return f.read()
                except OSError:
                    pass
    if isinstance(item, str) and os.path.isfile(item):
        try:
            with open(item, "rb") as f:
                return f.read()
        except OSError:
            return None
    return None

def _detect_media_kind(data: bytes | None, forced_video=False) -> str:
    if not data:
        return "missing"
    if forced_video:
        return "video"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(data) > 12 and data[4:8] == b"ftyp":
        return "video"
    if data.startswith(b"\x1a\x45\xdf\xa3") or (data[:4] == b"RIFF" and b"AVI " in data[:16]):
        return "video"
    try:
        with Image.open(BytesIO(data)) as im:
            frame_count = getattr(im, "n_frames", 1)
            fmt = (im.format or "").upper()
            if frame_count > 1:
                return "gif" if fmt == "GIF" else "animated_image"
            return "image"
    except Exception:
        return "unknown"


def _media_suffix(data: bytes, kind: str) -> str:
    """根据文件头而不是猜测的缓存类型选择 FFmpeg 输入后缀。"""
    if kind == "gif" or data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and b"WEBP" in data[:16]:
        return ".webp"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    if data[:4] == b"RIFF" and b"AVI " in data[:16]:
        return ".avi"
    if len(data) > 12 and data[4:8] == b"ftyp":
        brand = data[8:12].lower()
        return ".mov" if brand in (b"qt  ",) else ".mp4"
    return ".mp4" if kind == "video" else ".bin"

def _make_thumbnail(data: bytes | None, kind: str, max_side: int = 360):
    if not data or kind in ("unknown", "missing", "dark_grid"):
        return None
    try:
        if kind == "video":
            suffix = _media_suffix(data, kind)
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
                f.write(data)
                src = f.name
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
                dst = f.name
            try:
                proc = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", "0.2", "-i", src,
                     "-frames:v", "1", "-vf", f"scale={max_side}:{max_side}:force_original_aspect_ratio=decrease",
                     "-q:v", "5", dst],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                )
                if proc.returncode == 0 and os.path.getsize(dst) > 0:
                    return Path(dst).read_bytes()
                return None
            finally:
                for path in (src, dst):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        with Image.open(BytesIO(data)) as im:
            try:
                im.seek(0)
            except Exception:
                pass
            thumb = im.convert("RGB")
            thumb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = BytesIO()
            thumb.save(buf, format="JPEG", quality=72, optimize=True)
            return buf.getvalue()
    except Exception:
        return None

def _cache_item(cache, idx, seq=None):
    return _index_cache_item(cache if isinstance(cache, dict) else {}, idx, seq)


def _audio_duration_seconds(data: bytes | None) -> float:
    if not data:
        return 0.0
    try:
        if data[:4] == b"RIFF":
            with wave.open(BytesIO(data), "rb") as wf:
                return wf.getnframes() / float(wf.getframerate() or 24000)
    except Exception:
        pass
    # MP3/M4A 等格式用 ffprobe 解码时长；写小临时文件，不把音频转成 PCM 留在内存。
    try:
        suffix = ".audio"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(data)
            temp_name = f.name
        try:
            p = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", temp_name],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
            return max(0.0, float((p.stdout or "0").strip())) if p.returncode == 0 else 0.0
        finally:
            try:
                os.remove(temp_name)
            except OSError:
                pass
    except Exception:
        return 0.0


def _seconds_value(value):
    if isinstance(value, (int, float)):
        return float(value)
    value = str(value or "").strip().replace(",", ".")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    try:
        parts = value.split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except Exception:
        pass
    return None


def _marker_payload(audio_item):
    if not isinstance(audio_item, dict):
        return None
    keys = (
        "segments", "scene_segments", "segment_map", "segment_markers", "markers",
        "scene_markers", "timestamps", "chapters", "clip_markers", "片段标记",
    )
    for source in (audio_item, audio_item.get("metadata")):
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except Exception:
                continue
        if isinstance(source, dict):
            for key in keys:
                value = source.get(key)
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except Exception:
                        continue
                if value:
                    return value
    return None


def _parse_merged_voice_segments(audio_item, records):
    """只按明确的场景标记截取合并配音；没有标记就不猜切点。"""
    payload = _marker_payload(audio_item)
    if payload is None:
        return {}
    voice_rows = [(i, r) for i, r in enumerate(records) if str(r.get("配音文字", "")).strip()]
    if isinstance(payload, dict):
        segments = []
        for key, value in payload.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault("seq", key)
                segments.append(entry)
            elif isinstance(value, (list, tuple)) and len(value) >= 2:
                segments.append({"seq": key, "start": value[0], "end": value[1]})
    elif isinstance(payload, list):
        segments = [dict(x) if isinstance(x, dict) else {"time": x} for x in payload]
    else:
        return {}

    # 统一读取常见的毫秒标记字段。
    def marker_start(item):
        for key in ("start", "start_time", "start_sec", "begin", "time", "timestamp"):
            value = _seconds_value(item.get(key))
            if value is not None:
                return value
        for key in ("start_ms", "start_time_ms", "timestamp_ms", "time_ms"):
            value = _seconds_value(item.get(key))
            if value is not None:
                return value / 1000.0
        return None

    # 形式：[{seq:1,time:0}, {seq:2,time:4.5}, ...]；最后一段延伸到源音频结束。
    boundary_only = bool(segments) and all(
        marker_start(x) is not None
        and _seconds_value(x.get("end", x.get("end_time", x.get("duration")))) is None
        for x in segments
    )
    if boundary_only:
        segments = sorted(segments, key=lambda x: marker_start(x) or 0.0)
        total_duration = _audio_duration_seconds(_extract_binary(audio_item, ("bytes", "audio_bytes", "data")))
        converted = []
        for pos, entry in enumerate(segments):
            start_t = marker_start(entry)
            if start_t is None:
                continue
            end_t = marker_start(segments[pos + 1]) if pos + 1 < len(segments) else total_duration
            if end_t and end_t > start_t:
                converted.append({**entry, "start": start_t, "end": end_t})
        segments = converted

    result = {}
    for pos, seg in enumerate(segments):
        start_t = marker_start(seg)
        end_t = _seconds_value(seg.get("end", seg.get("end_time", seg.get("end_sec"))))
        duration = _seconds_value(seg.get("duration", seg.get("dur", seg.get("length"))))
        if start_t is None:
            continue
        if end_t is None and duration is not None:
            end_t = start_t + duration
        if end_t is None or end_t <= start_t:
            continue

        seq_value = seg.get("seq", seg.get("scene", seg.get("scene_seq", seg.get("scene_id", seg.get("shot", seg.get("镜头", seg.get("序号")))))))
        idx_value = seg.get("idx", seg.get("index", seg.get("scene_index")))
        if seq_value is not None:
            target = str(seq_value).strip()
            try:
                number = float(target)
                if number.is_integer():
                    target = str(int(number))
            except Exception:
                pass
            result[target] = {"start": start_t, "duration": end_t - start_t}
        elif idx_value is not None:
            try:
                result[f"__idx_{int(idx_value)}"] = {"start": start_t, "duration": end_t - start_t}
            except Exception:
                pass
        elif pos < len(voice_rows):
            scene_idx, scene_row = voice_rows[pos]
            target = _norm_seq_id(scene_row, scene_idx)
            result[target] = {"start": start_t, "duration": end_t - start_t}
    return result


def _no_voice_duration(row):
    chart_text = str(row.get("图表数据", "") or "")
    visible = re.sub(r"[\s|｜,:，、;；=]+", "", chart_text)
    return max(NO_VOICE_MIN_DURATION_SEC, len(visible) * NO_VOICE_SECONDS_PER_CHAR)

def _get_page_caches():
    """读取同一会话前三页缓存的快照；第四页只读，不回写或改动第一页缓存。"""
    result = {}
    for key in _CACHE_DICT_KEYS:
        value = st.session_state.get(key)
        if isinstance(value, dict):
            # 复制顶层字典，第四页后续即使替换/清理自己的条目，也不会改动第一页字典。
            result[key] = dict(value)
        else:
            fallback = _store.get(key, {})
            result[key] = dict(fallback) if isinstance(fallback, dict) else {}
    return result


def _valid_audio(data):
    return isinstance(data, (bytes, bytearray)) and len(data) > 256 and _audio_duration_seconds(bytes(data)) > 0.08


def _scene_cache_index_by_seq(scene_cache_meta: dict, records: list[dict] | None = None) -> dict[str, int]:
    """反向建立 seq -> cache_idx；同序号有多份历史元数据时优先匹配当前背景提示词，再选最近更新。"""
    buckets: dict[str, list[tuple[int, dict]]] = {}
    if not isinstance(scene_cache_meta, dict):
        return {}
    for raw_idx, meta in scene_cache_meta.items():
        if not isinstance(meta, dict):
            continue
        seq = _normalize_seq_value(meta.get("seq", ""))
        if not seq:
            continue
        try:
            idx = int(raw_idx)
        except (TypeError, ValueError):
            continue
        buckets.setdefault(seq, []).append((idx, meta))

    out: dict[str, int] = {}
    if records is None:
        for seq, candidates in buckets.items():
            out[seq] = max(candidates, key=lambda x: float(x[1].get("updated_at", 0) or 0))[0]
        return out

    for row_idx, row in enumerate(records):
        seq = _norm_seq_id(row, row_idx)
        candidates = buckets.get(seq, [])
        if not candidates:
            continue
        wanted_prompt = str(row.get("背景提示词", "") or "").strip()
        exact = [
            item for item in candidates
            if str(item[1].get("bg_prompt", "") or "").strip() == wanted_prompt
        ]
        pool = exact or candidates
        # 若 Dubbing/其他页面重排过缓存，scene_cache_meta 也应同步重排；
        # 这里再以提示词和更新时间作防御性选择，避免旧元数据把多个镜头指向同一缓存。
        selected = max(pool, key=lambda x: float(x[1].get("updated_at", 0) or 0))
        out[seq] = selected[0]
    return out


def _character_asset_info(row: dict):
    """返回本镜人物素材路径与状态；与实际渲染函数使用相同的查找顺序。"""
    spec = str(row.get("出场人物", "") or "").strip()
    pos_raw = str(row.get("人物位置", "none") or "none").strip().lower()
    pos = pos_raw.split(":", 1)[0].strip()
    if not spec:
        return None, "未设置出场人物", ""
    if "-" not in spec:
        return None, f"人物字段格式不正确：{spec}", pos
    if pos not in ("left", "right"):
        return None, f"已填写 {spec}，但人物位置为 {pos_raw or 'none'}，本镜不叠加", pos
    name, expr = (x.strip() for x in spec.split("-", 1))
    for ext in (".gif", ".png", ".webp"):
        path = os.path.join(CHARACTER_DIR, name, expr + ext)
        if os.path.isfile(path):
            return path, f"✅ 人物（{ext[1:].upper()}）· {pos}", pos
    return None, f"人物文件未找到：{name}/{expr}（GIF/PNG/WEBP）", pos


def _chart_match_summary(chart_type: str, chart_data: str) -> str:
    """只报告图表读取结果，不作是否允许渲染的判断。"""
    ct = str(chart_type or "none").strip().lower()
    data = str(chart_data or "").strip()
    if ct in ("", "none"):
        return "无图表"
    if not data:
        return f"{ct} · 表格数据为空"
    if ct in ("timeline", "card"):
        count = sum(1 for x in re.split(r"[|｜]", data) if re.search(r"[:：]", x))
        return f"{ct} · 读取 {count} 项"
    if ct in ("line", "bar"):
        count = sum(1 for x in re.split(r"[,，、;；|｜]", data) if "=" in x and re.search(r"[-+]?\d*\.?\d+", x.split("=", 1)[1]))
        return f"{ct} · 读取 {count} 个数据点"
    if ct == "bubble":
        return "bubble · 读取 1 条气泡文字"
    return f"{ct} · 已读取原始数据"


def _build_ready_scenes(records, caches):
    bg_raw_cache = caches.get("bg_raw_cache", {})
    px_video_cache = caches.get("px_video_cache", {})
    scene_cache_meta = caches.get("scene_cache_meta", {})
    voice_cache = caches.get("voice_cache", {})
    sfx_cache = caches.get("sfx_cache", {})
    sfx_final_cache = caches.get("sfx_final_cache", {})
    audio_cache = caches.get("audio_cache", {})

    seq_to_cache_idx = _scene_cache_index_by_seq(scene_cache_meta, records)

    # 环境音按本镜缓存索引优先，提示词仅作兼容兜底。
    sfx_by_prompt = {}
    for source in (sfx_cache, sfx_final_cache):
        for value in (source or {}).values():
            data = _extract_binary(value, ("bytes", "audio_bytes", "data"))
            if _valid_audio(data) and isinstance(value, dict):
                prompt = str(value.get("prompt", "") or "").strip()
                if prompt:
                    sfx_by_prompt[prompt] = bytes(data)
                    clean = re.sub(r"^\[.*?\]\s*", "", prompt).strip()
                    if clean:
                        sfx_by_prompt[clean] = bytes(data)

    # 合并配音：只按 segments[].seq 寻址。audio_cache 的 group_idx 绝不是镜头序号。
    merged_audio_by_seq = {}
    parsed_audio_items = set()
    for possible_cache in (audio_cache, voice_cache):
        if not isinstance(possible_cache, dict):
            continue
        for _group_key, candidate_item in possible_cache.items():
            if id(candidate_item) in parsed_audio_items:
                continue
            parsed_audio_items.add(id(candidate_item))
            if _marker_payload(candidate_item) is None:
                continue
            candidate_bytes = _extract_binary(candidate_item, ("bytes", "audio_bytes", "data"))
            if not candidate_bytes:
                continue
            candidate_segments = _parse_merged_voice_segments(candidate_item, records)
            for segment_key, segment_value in candidate_segments.items():
                target_seq = str(segment_key).strip()
                if target_seq.startswith("__idx_"):
                    try:
                        target_idx = int(target_seq.rsplit("_", 1)[1])
                        if 0 <= target_idx < len(records):
                            target_seq = _norm_seq_id(records[target_idx], target_idx)
                    except (TypeError, ValueError):
                        continue
                # 两组音频不应重复声明同一个镜头；首次匹配优先，避免旧缓存覆盖新缓存。
                group_name = str(candidate_item.get("filename", "") or _group_key)
                group_id = group_name + ":" + hashlib.sha256(candidate_bytes).hexdigest()[:16]
                merged_audio_by_seq.setdefault(target_seq, {
                    "bytes": candidate_bytes,
                    "group_id": group_id,
                    "start": float(segment_value["start"]),
                    "duration": float(segment_value["duration"]),
                    "group_total": len(candidate_segments),  # 记录本组总片段数
                })

    ready_scenes = []
    last_bg = None
    timeline_cursor = 0.0
   
    last_video_source_key = None  # 记录连续视频的来源和已播放时长
    last_video_elapsed = 0.0      # 记录连续视频的来源和已播放时长

    for idx, row in enumerate(records):
        seq = _norm_seq_id(row, idx)
        bg_prompt = str(row.get("背景提示词", "") or "").strip()
        chart_type = str(row.get("图表类型", "none") or "none").strip().lower()
        chart_data = str(row.get("图表数据", "") or "").strip()

        # 只按第一页写入的序号元数据定位素材；未命中时不再用表格行号猜测，避免串镜。
        cache_idx = seq_to_cache_idx.get(seq)
        cache_meta = (
            scene_cache_meta.get(cache_idx, scene_cache_meta.get(str(cache_idx), {}))
            if cache_idx is not None and isinstance(scene_cache_meta, dict) else {}
        )
        meta_prompt = str(cache_meta.get("bg_prompt", "") or "").strip() if isinstance(cache_meta, dict) else ""
        cache_source = str(cache_meta.get("source", "") or "") if isinstance(cache_meta, dict) else ""
        # 用户明确上传的素材，在上传时记录的背景提示词未改变时，优先于 AI/PX/dark_grid/继承规则。
        # 这样上传图片/视频确实替换本镜头底图；若用户后来改了背景提示词，则以新提示词为准。
        manual_upload_active = cache_source in ("uploaded_image", "uploaded_video") and meta_prompt == bg_prompt
        prompt_mismatch = bool(meta_prompt != bg_prompt) if isinstance(cache_meta, dict) and cache_meta else False
        if manual_upload_active:
            prompt_mismatch = False
        if seq in seq_to_cache_idx:
            cache_mapping_status = "序号锚点匹配；提示词一致" if not prompt_mismatch else "序号锚点命中；提示词与缓存记录不一致"
        else:
            cache_mapping_status = "未找到对应序号的素材缓存；不使用行号兜底"

        own_px_item = _cache_item(px_video_cache, cache_idx, seq)
        own_raw_item = _cache_item(bg_raw_cache, cache_idx, seq)
        own_px = _extract_binary(own_px_item, ("video_bytes", "bytes", "data"))
        own_raw = _extract_binary(own_raw_item, ("image_bytes", "raw_bytes", "bytes", "data"))

        # 背景规则：本镜手动上传（且上传时提示词未变）优先；否则 dark_grid 重置、空提示词继承、其他提示词读取本镜素材。
        if manual_upload_active:
            if own_px and _detect_media_kind(own_px) == "video":
                media_bytes, media_kind = own_px, "video"
            elif own_raw:
                media_kind = _detect_media_kind(own_raw)
                media_bytes = own_raw if media_kind in ("image", "gif", "animated_image", "video") else None
            else:
                media_bytes, media_kind = None, "missing"
            if media_bytes:
                current_bg = {
                    "bytes": media_bytes,
                    "kind": media_kind,
                    "origin": seq,
                    "source": "第 1 页手动上传素材（覆盖本镜背景）",
                    "preview": _make_thumbnail(media_bytes, media_kind),
                    "fingerprint": hashlib.sha256(media_bytes).hexdigest()[:12],
                }
                last_bg = current_bg
            else:
                current_bg = {"bytes": None, "kind": "dark_grid", "origin": seq, "source": "手动上传记录存在，但素材缓存缺失（暗色网格占位）", "preview": None, "fingerprint": "missing"}
                last_bg = current_bg
        elif bg_prompt.lower() == "dark_grid":
            current_bg = {"bytes": None, "kind": "dark_grid", "origin": seq, "source": "✅ dark_grid", "preview": None, "fingerprint": "dark_grid"}
            last_bg = current_bg
        elif bg_prompt == "":
            current_bg = dict(last_bg) if last_bg else {"bytes": None, "kind": "dark_grid", "origin": None, "source": "无上一镜底图，使用暗色网格", "preview": None, "fingerprint": "dark_grid"}
            current_bg["source"] = f"✅ 前序镜头 {current_bg['origin']}" if current_bg.get("origin") else current_bg["source"]
        else:
            is_px_prompt = bool(re.match(r"^px\s*[:：]", bg_prompt, flags=re.IGNORECASE))
            media_bytes, media_kind, media_source = None, "missing", "没有找到本镜素材"

            # 首先检查视频缓存：它可能是 PX 检索视频、上传视频或静态图的微动视频。
            if own_px:
                detected_kind = _detect_media_kind(own_px)
                if detected_kind == "video":
                    media_bytes, media_kind, media_source = own_px, "video", "✅ px_video"

            # px: 明确指定必须使用视频，不允许回退到抽取的首帧 JPG。
            if media_bytes is None and not is_px_prompt and own_raw:
                detected_kind = _detect_media_kind(own_raw)
                if detected_kind in ("image", "gif", "animated_image", "video"):
                    media_bytes, media_kind, media_source = own_raw, detected_kind, "✅ 自定义/AI 素材"

            if media_bytes:
                fingerprint = hashlib.sha256(media_bytes).hexdigest()[:12]
                current_bg = {
                    "bytes": media_bytes,
                    "kind": media_kind,
                    "origin": seq,
                    "source": media_source,
                    "preview": _make_thumbnail(media_bytes, media_kind),
                    "fingerprint": fingerprint,
                }
                last_bg = current_bg
            else:
                # 不拿上一镜图片代替；显示缺素材占位，但仍允许用户决定是否生成。
                why = "PX 视频未匹配到" if is_px_prompt else "未匹配"
                current_bg = {"bytes": None, "kind": "dark_grid", "origin": seq, "source": why + "（以暗色网格占位）", "preview": None, "fingerprint": "missing"}
                last_bg = current_bg

        # 独立配音优先；合并配音按 seq 标记切片。空配音文字始终强制静音，不读取残留缓存。
        voice_text = str(row.get("配音文字", "") or "").strip()
        voice_item = _cache_item(voice_cache, cache_idx, seq) if voice_text else None
        voice_data = None
        voice_duration = 0.0
        voice_source_bytes = None
        voice_source_id = None
        voice_start = 0.0
        voice_status = "未填写配音文字 · 静音轨" if not voice_text else "未匹配到音频 · 静音轨"

        # 当前 Dubbing 组标记优先，避免上一轮逐镜模式留下的 voice_cache 覆盖新合并音频。
        segment = merged_audio_by_seq.get(seq) if voice_text else None
        if segment:
            voice_source_bytes = segment["bytes"]
            voice_source_id = segment.get("group_id")
            voice_start = float(segment["start"])
            voice_duration = float(segment["duration"])
            # 本组>1个片段才是真合并；单片段本质就是独立配音
            if segment.get("group_total", 1) > 1:
                voice_status = "✅ 合并配音"
            else:
                voice_status = "✅ 独立配音"
        elif voice_text:

            voice_data = _extract_binary(voice_item, ("audio_bytes", "bytes", "data"))
            if voice_data:
                voice_duration = float(voice_item.get("duration", 0) or 0) if isinstance(voice_item, dict) else 0.0
                if voice_duration <= 0:
                    voice_duration = _audio_duration_seconds(voice_data)
                if voice_duration > 0:
                    voice_status = "✅ 独立配音"
                else:
                    voice_data = None

        if voice_data or voice_source_bytes:
            if voice_duration <= 0:
                voice_duration = _audio_duration_seconds(voice_data)
            if voice_duration <= 0:
                voice_data = None
                voice_source_bytes = None
                voice_status = "音频缓存存在但无法读取 · 静音轨"

        # 所有镜头统一、严格采用 Google 表格【片段时长】。
        # 该字段由 Dubbing 回填并由用户人工检查/调整；Render 不再按 WAV 时长、文字长度或图表字数重新计算。
        # 独立配音：音频在输出时按本镜 duration 截断或补静音。
        # 合并配音：segments 标记只负责从源 WAV 定位本句，不决定画面镜头长度。
        sheet_duration = _seconds_value(row.get("片段时长", ""))
        if sheet_duration is None or not math.isfinite(float(sheet_duration)) or float(sheet_duration) <= 0:
            raise ValueError(
                f"Google 表格镜头 {seq} 的【片段时长】为空或不是正数；"
                "请在 Google 表格中填写并检查片段时长后再生成。Render 不会自动估算或改写该数值。"
            )
        duration = float(sheet_duration)
        if not voice_data and not voice_source_bytes:
            voice_data = create_silent_wav(duration)

        # 环境音：空白/none 正常留空；有提示词时先按当前 0-based 镜头索引读取，再按提示词兜底。
        sfx_prompt = str(row.get("背景音", "") or "").strip()
        sfx_data = None
        if not sfx_prompt or sfx_prompt.lower() == "none":
            sfx_status = "未设置环境音"
        else:
            sfx_item = _cache_item(sfx_final_cache, cache_idx, seq) or _cache_item(sfx_cache, cache_idx, seq)
            sfx_data = _extract_binary(sfx_item, ("audio_bytes", "bytes", "data"))
            if sfx_data and not _valid_audio(sfx_data):
                sfx_data = None
            item_prompt = str(sfx_item.get("prompt", "") or "").strip() if isinstance(sfx_item, dict) else ""
            cleaned_prompt = re.sub(r"^\[.*?\]\s*", "", item_prompt).strip()
            if sfx_data and (not item_prompt or not cleaned_prompt or cleaned_prompt == sfx_prompt or sfx_prompt in item_prompt):
                sfx_status = "✅ 背景音"
            else:
                sfx_data = sfx_by_prompt.get(sfx_prompt)
                if sfx_data and _valid_audio(sfx_data):
                    sfx_status = "按背景音文字匹配"
                else:
                    sfx_data = None
                    sfx_status = "本镜环境音未匹配"

        bg_motion_bytes = current_bg["bytes"] if current_bg["kind"] in ("video", "gif", "animated_image") else None
        raw_bg_bytes = current_bg["bytes"] if current_bg["kind"] == "image" else None

# ============================================================
# 连续视频播放：计算当前片段在原始视频中的起播时间
# ============================================================
        bg_video_start = 0.0

        if current_bg["kind"] == "video" and bg_motion_bytes:
            video_source_key = current_bg.get("fingerprint") or hashlib.sha256(bg_motion_bytes).hexdigest()[:12]

            if video_source_key == last_video_source_key:
# 同一个视频连续使用：从上一片段结束的位置继续
                bg_video_start = last_video_elapsed
            else:
# 新视频：从0秒开始
                bg_video_start = 0.0
                last_video_elapsed = 0.0

# 累计当前片段的播放时长
            last_video_elapsed = bg_video_start + duration
            last_video_source_key = video_source_key

        else:
# 遇到图片、GIF、暗色网格等，结束上一段视频连续播放
            last_video_source_key = None
            last_video_elapsed = 0.0

        character_path, character_status, character_position = _character_asset_info(row)

        # 将每个表格时长映射到全片连续 30fps 帧边界。
        # 通过累计时间取整，避免逐镜单独取整造成全片帧数逐镜累积漂移。
        timeline_start = timeline_cursor
        timeline_end = timeline_cursor + duration
        frame_start = round(timeline_start * RENDER_FPS)
        frame_end = round(timeline_end * RENDER_FPS)
        frame_count = max(1, frame_end - frame_start)
        aligned_start = frame_start / RENDER_FPS
        aligned_end = frame_end / RENDER_FPS
        render_row = dict(row)
        render_row["__render_character_path"] = character_path

        ready_scenes.append({
            "idx": idx,
            "seq": seq,
            "cache_idx": cache_idx,
            "cache_mapping_status": cache_mapping_status,
            "cache_prompt_mismatch": prompt_mismatch,
            "cache_meta_prompt": meta_prompt,
            "row": render_row,
            "duration": duration,
            "frame_start": frame_start,
            "frame_end": frame_end,
            "frame_count": frame_count,
            "timeline_start": aligned_start,
            "timeline_end": aligned_end,
            "raw_bg_bytes": raw_bg_bytes,
            "bg_motion_bytes": bg_motion_bytes,
            "px_video_bytes": bg_motion_bytes if current_bg["kind"] == "video" else None,
            "bg_media_kind": "gif" if current_bg["kind"] in ("gif", "animated_image") else current_bg["kind"],
            "bg_video_start": bg_video_start,
            "bg_preview_bytes": current_bg.get("preview"),
            "bg_source_desc": current_bg["source"],
            "bg_origin_seq": current_bg.get("origin"),
            "bg_fingerprint": current_bg.get("fingerprint", ""),
            "character_path": character_path,
            "character_status": character_status,
            "character_position": character_position,
            "chart_status": _chart_match_summary(chart_type, chart_data),
            "voice_bytes": voice_data,
            "voice_source_bytes": voice_source_bytes,
            "voice_source_id": voice_source_id,
            "voice_start": voice_start,
            "voice_source_duration": voice_duration if voice_source_bytes else 0.0,
            "sfx_bytes": sfx_data,
            "sfx_status": sfx_status,
            "voice_status": voice_status,
            "voice_text": voice_text,
        })
        timeline_cursor += duration

    return {"scenes": ready_scenes, "total_duration": timeline_cursor}

# 🖥️ 【Render 页面：抓取匹配 → 检查结果 → 生成成片】
# ============================================================================== 
col_title, col_refresh = st.columns([3.5, 1.25])
with col_title:
    st.title("🎞️ 全自动视频合成中心（成片渲染）")
    st.caption("抓取第 1～3 页已生成素材，按 Google 表格镜头序号匹配；确认后再合成高清 MP4。")
with col_refresh:
    st.write("")
    refresh_clicked = st.button(
        "🔄 抓取并匹配最新素材",
        type="secondary",
        use_container_width=True,
        help="重新读取 Google 表格及第 1～3 页当前缓存；不会重新生成素材，也不会删除现有成片。",
    )

# 刷新按钮只在用户点击时重新抓表、重新匹配；普通 Streamlit rerun 不再重算缓存映射。
# 逐镜卡片展示的就是本次 render_plan，点击生成时直接消费同一个对象，不再二次抓取/二次选素材。
PLAN_VERSION = 5
plan_ready = (
    st.session_state.get("_p4_render_plan_version") == PLAN_VERSION
    and isinstance(st.session_state.get("_p4_render_plan"), list)
    and bool(st.session_state.get("_p4_render_plan"))
)

if refresh_clicked or not plan_ready:
    try:
        with st.spinner("正在抓取最新 Google 表格，并按镜头序号读取第 1～3 页已生成素材……"):
            if refresh_clicked:
                records = sync_sheet_and_retag_caches()
            else:
                records = st.session_state.get("script_data") or _store.get("script_data") or []
            if not records:
                raise RuntimeError("当前没有可用分镜数据，请先点击刷新按钮。")
            caches = _get_page_caches()
            newly_built = _build_ready_scenes(records, caches)
            ready_scenes = newly_built["scenes"]
            st.session_state["_p4_render_plan"] = ready_scenes
            st.session_state["_p4_render_plan_version"] = PLAN_VERSION
            st.session_state["_p4_render_plan_total_duration"] = newly_built["total_duration"]
            st.session_state["_p4_render_plan_records"] = [dict(x) for x in records]
            st.session_state["_p4_render_plan_built_at"] = time.time()
            gc.collect()
    except Exception as e:
        st.error(f"抓取或匹配失败：{e}。已有匹配方案和旧成片均保留。")
        ready_scenes = st.session_state.get("_p4_render_plan", [])
        if not ready_scenes:
            st.stop()
else:
    ready_scenes = st.session_state["_p4_render_plan"]

records = st.session_state.get("_p4_render_plan_records") or st.session_state.get("script_data") or _store.get("script_data") or []
match_result = {
    "scenes": ready_scenes,
    "total_duration": float(st.session_state.get("_p4_render_plan_total_duration", sum(float(x["duration"]) for x in ready_scenes))),
}

# 页面顶部只保留总分镜数和成片时长。
metric_cols = st.columns(2)
metric_cols[0].metric("总分镜数", f"{len(ready_scenes)} 镜")
metric_cols[1].metric("成片时长", f"{match_result['total_duration']:.2f} 秒")
st.caption("当前逐镜匹配清单就是本次渲染清单；未点击刷新前，预览与生成始终使用同一份素材和镜头序号。")

st.markdown("### 2. 逐镜素材匹配结果")
st.caption("实际图层顺序：背景底图 → 出场人物 GIF/立绘 → 图表 → 标题文字 → 全片字幕。")
for scene in ready_scenes:
    row = scene["row"]
    with st.container(border=True):
        c_seq, c_bg, c_info, c_layers, c_audio = st.columns([0.68, 1.1, 2.4, 1.9, 2.2])
        with c_seq:
            st.markdown(f"**镜头 {scene['seq']}**")
            st.caption(f"{scene['duration']:.2f}s")
            st.caption(f"全片 {scene['timeline_start']:.2f}–{scene['timeline_end']:.2f}s · {scene.get('frame_count', 0)}帧")
        with c_bg:
            if scene.get("bg_preview_bytes"):
                st.image(scene["bg_preview_bytes"], use_container_width=True)
            elif scene.get("bg_media_kind") == "video":
                st.markdown("🎬 **动态视频**")
            elif scene.get("bg_media_kind") == "gif":
                st.markdown("🌀 **动态图片**")
            else:
                st.markdown("⬛ **暗色网格**")
        with c_info:
            st.markdown(f"**背景：** {scene['bg_source_desc']}")
            prompt = str(row.get("背景提示词", "") or "").strip()
            st.caption(prompt[:100] if prompt else "背景提示词留空：继承上一镜")
            st.caption(f"缓存锚点：表格序号 {scene['seq']} ← cache[{scene['cache_idx']}] · {scene['cache_mapping_status']}")
            if scene.get("bg_fingerprint"):
                st.caption(f"底图指纹：`{scene['bg_fingerprint']}` · 来源镜头 {scene.get('bg_origin_seq') or '—'}")
            if scene.get("cache_prompt_mismatch"):
                st.warning(f"缓存生成提示词与当前表格不同：{scene['cache_meta_prompt'][:70]}")
        with c_layers:
            st.markdown(f"**人物：** {scene['character_status']}")
            if scene.get("character_path"):
                # 直接展示将交给 FFmpeg 的角色资源，方便在导出前核对人物是否对镜。
                st.image(scene["character_path"], width=45)
                st.caption(os.path.relpath(scene["character_path"], os.getcwd()))
            st.markdown(f"**图表：** {scene['chart_status']}")
            chart_data = str(row.get("图表数据", "") or "").strip()
            if chart_data:
                st.caption(chart_data[:95])
        with c_audio:
            st.markdown(f"**配音：** {scene['voice_status']}")
            voice_text_preview = str(row.get("配音文字", "") or "").strip()
            if voice_text_preview:
                st.caption(voice_text_preview[:85])
            st.markdown(f"**环境音：** {scene['sfx_status']}")
            sound_prompt = str(row.get("背景音", "") or "").strip()
            if sound_prompt:
                st.caption(sound_prompt[:70])


st.markdown("---")
st.markdown("### 3. 后期包装与混音参数")
RES_OPTIONS = {
    "16:9 横屏快速 (1280x720)": (1280, 720),
    "16:9 横屏高清 (1920x1080)": (1920, 1080),
    "9:16 竖屏快速 (720x1280)": (720, 1280),
    "9:16 竖屏高清 (1080x1920)": (1080, 1920),
}
c_set1, c_set2, c_set3 = st.columns(3)
with c_set1:
    res_choice = st.selectbox("输出分辨率比例（推荐 1080p 发布）", list(RES_OPTIONS.keys()))
    out_size = RES_OPTIONS[res_choice]
    enable_kb = st.checkbox("启用背景图微幅景深推进", value=DEFAULT_KEN_BURNS)
with c_set2:
    enable_sub = st.checkbox("自动切分并烧录中文字幕", value=True)
    sfx_vol = st.slider("环境音/动效音量", min_value=0.0, max_value=1.0, value=DEFAULT_SFX_VOLUME, step=0.05)
with c_set3:
    bgm_file = st.file_uploader("可选：全局 BGM（MP3/WAV）", type=["mp3", "wav", "m4a"])
    bgm_vol = st.slider("视频原声 / BGM 音量", min_value=0.0, max_value=0.5, value=DEFAULT_BGM_VOLUME, step=0.02)

if st.button("🚀 生成并替换最终 MP4", type="primary", use_container_width=True):
    progress = st.progress(0.0)
    status = st.empty()
    try:
        gc.collect()
        bgm_bytes = bgm_file.getvalue() if bgm_file else None
        new_mp4 = render_full_video(
            scenes=ready_scenes,
            size=out_size,
            enable_ken_burns=enable_kb,
            enable_subtitles=enable_sub,
            sfx_volume=sfx_vol,
            bgm_bytes=bgm_bytes,
            bgm_volume=bgm_vol,
            progress_bar=progress,
            status_box=status,
        )
        if not os.path.isfile(new_mp4) or os.path.getsize(new_mp4) < 1024:
            raise RuntimeError("新成片不存在或文件大小异常；旧成片未删除。")

        preview_path = st.session_state.get("_p4_last_render_preview") or new_mp4
        _store["final_rendered_mp4"] = new_mp4
        _store["final_rendered_preview"] = preview_path
        st.session_state["final_rendered_mp4"] = new_mp4
        st.session_state["final_rendered_preview"] = preview_path

        export_dir = os.path.dirname(new_mp4)
        for fname in os.listdir(export_dir):
            fpath = os.path.join(export_dir, fname)
            if fname.startswith("final_video_") and fname.endswith(".mp4") and os.path.abspath(fpath) != os.path.abspath(new_mp4):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
            elif fname.startswith("preview_") and fname.endswith(".mp4") and os.path.abspath(fpath) != os.path.abspath(preview_path):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
        status.success("🎉 新成片已通过 MP4 校验，旧成片已安全替换。")
        st.rerun()
    except Exception as e:
        status.error(f"合成失败：{e}。旧成片仍然保留。")

# 预览与下载：预览用轻量版；下载使用完整高清母版。
saved_video = st.session_state.get("final_rendered_mp4") or _store.get("final_rendered_mp4")
saved_preview = st.session_state.get("final_rendered_preview") or _store.get("final_rendered_preview")
if not (isinstance(saved_video, str) and os.path.isfile(saved_video) and os.path.getsize(saved_video) > 1024):
    export_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
    if os.path.isdir(export_dir):
        mp4_files = [os.path.join(export_dir, f) for f in os.listdir(export_dir) if f.startswith("final_video_") and f.endswith(".mp4")]
        mp4_files = [p for p in mp4_files if os.path.isfile(p) and os.path.getsize(p) > 1024]
        if mp4_files:
            saved_video = max(mp4_files, key=os.path.getmtime)
            _store["final_rendered_mp4"] = saved_video
            st.session_state["final_rendered_mp4"] = saved_video
            candidate_preview = os.path.join(export_dir, os.path.basename(saved_video).replace("final_video_", "preview_"))
            saved_preview = candidate_preview if os.path.isfile(candidate_preview) else saved_video

if isinstance(saved_video, str) and os.path.isfile(saved_video) and os.path.getsize(saved_video) > 1024:
    st.markdown("### 4. 成片预览与导出")
    preview_to_show = saved_preview if isinstance(saved_preview, str) and os.path.isfile(saved_preview) else saved_video
    try:
        st.video(str(preview_to_show), format="video/mp4")
    except Exception as e:
        st.warning(f"预览文件读取失败，但高清 MP4 仍保存在服务器：{e}")

    size_mb = os.path.getsize(saved_video) / (1024 * 1024)
    st.caption(f"高清文件：{os.path.basename(saved_video)}｜{size_mb:.1f} MB｜预览：{os.path.basename(preview_to_show)}")

    try:
        version_parts = tuple(int(x) for x in re.findall(r"\d+", getattr(st, "__version__", "0.0"))[:2])
    except Exception:
        version_parts = (0, 0)
    if version_parts >= (1, 52):
        # Streamlit 1.52+ 支持 callable 延迟读取；1GB 部署不要把整部 MP4 常驻下载缓存。
        def _open_mp4_for_download():
            # Streamlit 在用户点击时才调用；返回文件句柄，不提前把整部 MP4 放进 session 内存。
            return open(saved_video, "rb")

        st.download_button(
            label="⬇️ 下载最终高清 MP4 视频成片",
            data=_open_mp4_for_download,
            file_name=os.path.basename(saved_video),
            mime="video/mp4",
            type="primary",
            use_container_width=True,
            key=f"download_{os.path.basename(saved_video)}",
            on_click="ignore",
        )
    else:
        st.warning(f"当前 Streamlit 版本为 {getattr(st, '__version__', '未知')}；建议升级至 1.52+ 以启用大文件延迟下载，降低 1GB 内存压力。")
        with open(saved_video, "rb") as video_file:
            st.download_button(
                label="⬇️ 下载最终高清 MP4 视频成片",
                data=video_file,
                file_name=os.path.basename(saved_video),
                mime="video/mp4",
                type="primary",
                use_container_width=True,
                key=f"download_{os.path.basename(saved_video)}",
            )
else:
    st.info("还没有可预览的成片。先完成素材匹配，再点击「生成并替换最终 MP4」。")
#（注：内容由AI生成）
