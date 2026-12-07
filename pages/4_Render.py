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

# 10. 画框视频轨道配置（位于背景素材上方、左侧显示，播完停在最后一帧，保留音频）
FRAME_VIDEO_WIDTH_RATIO = 0.36           # 画框宽度占画面总宽度比例（高度按原视频比例自适应，最大不超过画面高 72%）
FRAME_VIDEO_MAX_HEIGHT_RATIO = 0.72      # 画框最大高度占画面总高度比例
FRAME_VIDEO_MARGIN_X_RATIO = 0.04        # 画框距离画面左边缘的水平边距比例
FRAME_VIDEO_CENTER_Y_RATIO = 0.54        # 画框垂直中心位置（0.50 为正中，略偏下避开顶部标题）
FRAME_VIDEO_AUDIO_GAIN = 1.0             # 画框视频自带音频的混音音量增益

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
        "frame_video_cache": {},
        "frame_video_mode_map": {},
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
_store.setdefault("frame_video_cache", {})
_store.setdefault("frame_video_mode_map", {})
_CACHE_DICT_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "frame_video_cache", "frame_video_mode_map", "scene_cache_meta",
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

    # 用户指定的图层顺序：背景底图（FFmpeg base）→ 画框视频 → 人物 GIF/立绘 → 图表 → 标题文字。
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


def _probe_video_audio_info(video_path: str) -> tuple[bool, float]:
    """检测视频是否自带音轨及视频流真实时长（秒）。"""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration", "-of", "json", video_path],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if probe.returncode != 0:
        return False, 0.0
    try:
        info = json.loads(probe.stdout or "{}")
        streams = info.get("streams", [])
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        vid_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        dur = float(vid_stream.get("duration") or info.get("format", {}).get("duration") or 0.0)
        return has_audio, max(0.0, dur)
    except Exception:
        return False, 0.0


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

            # 准备画框视频文件（若当前镜头启用画框视频）
            frame_vid_bytes = sc.get("frame_video_bytes")
            frame_vid_start = max(0.0, float(sc.get("frame_video_start", 0.0) or 0.0))
            frame_vid_path = None
            if isinstance(frame_vid_bytes, (bytes, bytearray)) and frame_vid_bytes:
                fv_ext = _media_suffix(bytes(frame_vid_bytes), "video")
                frame_vid_path = os.path.join(tmpdir, f"frame_vid_{i}{fv_ext}")
                with open(frame_vid_path, "wb") as f:
                    f.write(frame_vid_bytes)

# 2. 准备本镜音轨（人声 + 表格背景音 + 卡片弹出卡点音效 + 实拍视频原声 + 画框视频原声）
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
                    audio_inputs.extend(["-stream_loop", "-1", "-fflags", "+genpts", "-i", raw_vid_path])
                    
                    video_audio_start = max(0.0, float(sc.get("bg_video_start", 0.0)))
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                        f"atrim=start={video_audio_start:.6f},"
                        f"asetpts=N/SR/TB,volume={bgm_volume}[pxa{in_idx}]"
                    )
                    mix_labels.append(f"[pxa{in_idx}]")
                    in_idx += 1
            # 👆 === 实拍视频部分结束 ===

            # 👇检测画框视频是否自带音轨，有则按当前片段时间窗混入（不循环，播完自然静音） ===
            if frame_vid_path and FRAME_VIDEO_AUDIO_GAIN > 0:
                fv_has_audio, fv_total_dur = _probe_video_audio_info(frame_vid_path)
                if fv_has_audio and (fv_total_dur <= 0 or frame_vid_start < fv_total_dur):
                    audio_inputs.extend(["-fflags", "+genpts", "-i", frame_vid_path])
                    fv_audio_end = frame_vid_start + dur
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                        f"atrim=start={frame_vid_start:.6f}:end={fv_audio_end:.6f},"
                        f"asetpts=N/SR/TB,volume={FRAME_VIDEO_AUDIO_GAIN}[fva{in_idx}]"
                    )
                    mix_labels.append(f"[fva{in_idx}]")
                    in_idx += 1
            # 👆 === 画框视频音频部分结束 ===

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

# 3. 渲染底层干净背景 + 画框视频层（背景上方 · 左侧） + 0.18s 果决弹出前景图层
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
                # MP4/AI 视频/PX 视频/GIF 均作为底层动态背景；循环、统一帧率并重建 PTS。
                if bg_motion_kind == "gif":
                    vid_inputs.extend(["-stream_loop", "-1", "-i", raw_vid_path])
                else:
                    vid_inputs.extend(["-stream_loop", "-1", "-fflags", "+genpts", "-i", raw_vid_path])
                # 连续视频：从本片段对应的原视频时间位置开始解码
                video_start = max(0.0, float(sc.get("bg_video_start", 0.0)))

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

            # 画框视频叠加在背景底图上方、靠左侧显示；不循环，播完后停留在最后一帧
            if frame_vid_path:
                vid_inputs.extend(["-fflags", "+genpts", "-i", frame_vid_path])
                fv_max_w = max(32, (int(w * FRAME_VIDEO_WIDTH_RATIO) // 2) * 2)
                fv_max_h = max(32, (int(h * FRAME_VIDEO_MAX_HEIGHT_RATIO) // 2) * 2)
                fv_x = int(w * FRAME_VIDEO_MARGIN_X_RATIO)
                fv_cy = int(h * FRAME_VIDEO_CENTER_Y_RATIO)
                fv_end = frame_vid_start + dur
                fv_pad = f"fv{v_in_idx}"
                next_pad = f"bg_fv{v_in_idx}"
                # 若原视频比 frame_vid_start 更短，trim 可能输出 0 帧，故先 tpad 克隆尾帧后再 trim，确保跨镜衔接永不空帧
                vf_chains.append(
                    f"[{v_in_idx}:v]fps={fps},"
                    f"scale=w='min({fv_max_w},trunc(iw*min({fv_max_w}/iw,{fv_max_h}/ih)/2)*2)':"
                    f"h='min({fv_max_h},trunc(ih*min({fv_max_w}/iw,{fv_max_h}/ih)/2)*2)':flags=lanczos,"
                    f"setsar=1,tpad=stop_mode=clone:stop_duration={fv_end + 1.0:.3f},"
                    f"trim=start={frame_vid_start:.6f}:end={fv_end:.6f},"
                    f"setpts=PTS-STARTPTS,format=rgba[{fv_pad}]"
                )
                vf_chains.append(
                    f"[{prev_pad}][{fv_pad}]overlay=x='{fv_x}':y='max(16,min({h}-overlay_h-16,{fv_cy}-overlay_h/2))'[{next_pad}]"
                )
                prev_pad = next_pad
                v_in_idx += 1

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
        with open(concat_txt, "w", encoding)
