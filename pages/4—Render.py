from io import BytesIO
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
import gc
import hashlib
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
MEDIA_CACHE_DIR = os.path.join(os.getcwd(), "media_cache")

# 2. 双字体配置
FONT_FILE_TITLE = "SUPERheavy.ttf"              # 【粗体】用于顶部主标题、大数字强调
FONT_FILE_BODY = "heavyPOP.ttf"                 # 【正文字体】用于副标题、卡片内容、时间轴及底部字幕

# 3. 画面配色自定义区（RGB 颜色值，按需直接修改数字即可）
COLOR_TITLE_MAIN = (255, 255, 255)              # 主标题普通文字颜色（默认白）
COLOR_TITLE_HIGHLIGHT = (255, 255, 0)          # 主标题 [方括号] 强调词颜色（默认黄）
COLOR_SUBTITLE = (0, 0, 255)                # 顶部副标题颜色（默认蓝）
COLOR_THEME_PRIMARY = (0, 0, 0)            # 图表/卡片默认主色调（默认黑）
COLOR_THEME_ACCENT = (245, 166, 35)             # 图表/卡片默认强调色（默认琥珀橙）

# 4. 画面前景字号比例设置（按视频画面高度 h 的百分比计算，自动适配 1080p 与 720p）
TITLE_FONT_RATIO = 0.068                        # 顶部主标题字号比例
SUBTITLE_FONT_RATIO = 0.035                     # 顶部副标题字号比例
BUBBLE_FONT_RATIO = 0.040                       # 气泡提示文字字号比例
CARD_FONT_RATIO = 0.040                         # 卡片正文、柱状图/折线图标签字号比例
TIMELINE_DESC_RATIO = 0.035                     # 时间轴节点下方说明小字比例

# 5. 底部硬字幕字号与位置配置
CAPTION_RATIO_LANDSCAPE = 0.042                 # 16:9 横屏字幕字号比例（1080p 约 26px）
CAPTION_RATIO_PORTRAIT = 0.015                  # 9:16 竖屏字幕字号比例
CAPTION_MARGIN_V_RATIO = 0.050                  # 字幕距离画面最底部的距离比例（越小越靠下，推荐 0.012~0.018）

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
DEFAULT_VOICE_GAIN = 1.20                       # 人声配音音量增益倍数
DEFAULT_SFX_VOLUME = 0.40                       # 环境音/动效默认音量（0.0 ~ 1.0）
DEFAULT_BGM_VOLUME = 0.50                       # 全局背景音乐默认音量（0.0 ~ 0.5）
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
TITLE_MAX_WIDTH_RATIO = 0.85             # 普通模式标题最大宽度占画面比例
BUBBLE_TITLE_MAX_WIDTH_RATIO = 0.85       # Bubble模式大标题最大宽度占画面比例

# 9. 图表人物避让配置
CHART_AVOID_CHAR_ENABLE = True           # 有人物时图表是否自动避让
CHART_AVOID_CHAR_RATIO = 0.20            # 人物侧图表避让的宽度比例（占画面总宽度）

# 10. 画框视频轨道配置（位于背景素材上方、左侧显示，播完停在最后一帧，保留音频）
FRAME_VIDEO_WIDTH_RATIO = 0.50           # 画框宽度占画面总宽度比例（高度按原视频比例自适应，最大不超过画面高 72%）
FRAME_VIDEO_MAX_HEIGHT_RATIO = 0.50      # 画框最大高度占画面总高度比例
FRAME_VIDEO_CENTER_X_RATIO = 0.35        # 画框水平中心位置（0.50 为屏幕正中，0.56 略偏右避开左侧人物）
FRAME_VIDEO_CENTER_Y_RATIO = 0.55        # 画框垂直中心位置（0.50 为正中，略偏下避开顶部标题）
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
    """【修改1】严格优先按片段“序号”查找缓存，杜绝表格增删改行后按行号 idx 串台。"""
    if not isinstance(cache, dict):
        return None
    if seq:
        norm_s = _normalize_seq_value(seq)
        if norm_s:
            for key in (f"seq:{norm_s}", f"scene:{norm_s}", norm_s):
                if key in cache:
                    return cache[key]
            for val in cache.values():
                if isinstance(val, dict) and _normalize_seq_value(val.get("seq", "")) == norm_s:
                    return val
    for key in (idx, str(idx)):
        if key in cache:
            return cache[key]
    return None


def _rebind_local_media_by_seq(records: list[dict]):
    """【修改2】按表格最新“序号”校准内存与本地 media_cache 文件映射，确保跨页/刷新时 100% 锚定序号。"""
    if not records:
        return
    seq_to_new_idx: dict[str, int] = {}
    for idx, row in enumerate(records):
        seq = _normalize_seq_value(row.get("序号", ""))
        if seq and seq not in seq_to_new_idx:
            seq_to_new_idx[seq] = idx

    meta_dict = st.session_state.get("scene_cache_meta")
    if not isinstance(meta_dict, dict):
        meta_dict = _store.get("scene_cache_meta") if isinstance(_store.get("scene_cache_meta"), dict) else {}

    old_idx_to_seq: dict[int, str] = {}
    for raw_k, m_val in meta_dict.items():
        if isinstance(m_val, dict):
            s = _normalize_seq_value(m_val.get("seq", ""))
            if s:
                try:
                    old_idx_to_seq[int(raw_k)] = s
                except (TypeError, ValueError):
                    pass

    # 若内存中已有按旧行号存储且带有明确 seq 元数据的缓存，按最新序号重排到当前行号
    if old_idx_to_seq:
        for dict_key in ("bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "frame_video_cache", "frame_video_mode_map"):
            cur_map = st.session_state.get(dict_key)
            if not isinstance(cur_map, dict):
                cur_map = _store.get(dict_key) if isinstance(_store.get(dict_key), dict) else {}
            if not cur_map:
                continue
            remapped = {}
            for k, v in cur_map.items():
                if isinstance(k, int) or (isinstance(k, str) and k.lstrip("-").isdigit()):
                    old_i = int(k)
                    bound_seq = old_idx_to_seq.get(old_i)
                    if bound_seq and bound_seq in seq_to_new_idx:
                        remapped[seq_to_new_idx[bound_seq]] = v
                else:
                    remapped[k] = v
            cur_map.clear()
            cur_map.update(remapped)
            st.session_state[dict_key] = cur_map
            _store[dict_key] = cur_map

        new_meta = {}
        for old_i, m_val in list(meta_dict.items()):
            if not isinstance(m_val, dict):
                continue
            s = _normalize_seq_value(m_val.get("seq", ""))
            if s and s in seq_to_new_idx:
                ni = seq_to_new_idx[s]
                entry = dict(m_val)
                entry["seq"] = s
                new_meta[ni] = entry
        meta_dict.clear()
        meta_dict.update(new_meta)
        st.session_state["scene_cache_meta"] = meta_dict
        _store["scene_cache_meta"] = meta_dict

    # 兜底：若内存某序号仍为空，但本地 media_cache 目录存在对应序号文件（scene_{token}_bg.bin / vid.mp4 / frame_vid.mp4），按序号补齐
    if os.path.isdir(MEDIA_CACHE_DIR):
        bg_cache = st.session_state.setdefault("bg_raw_cache", _store.setdefault("bg_raw_cache", {}))
        vid_cache = st.session_state.setdefault("px_video_cache", _store.setdefault("px_video_cache", {}))
        fv_cache = st.session_state.setdefault("frame_video_cache", _store.setdefault("frame_video_cache", {}))
        fv_mode = st.session_state.setdefault("frame_video_mode_map", _store.setdefault("frame_video_mode_map", {}))
        for seq, idx in seq_to_new_idx.items():
            token = quote(seq, safe="")
            bg_p = os.path.join(MEDIA_CACHE_DIR, f"scene_{token}_bg.bin")
            vid_p = os.path.join(MEDIA_CACHE_DIR, f"scene_{token}_vid.mp4")
            fv_p = os.path.join(MEDIA_CACHE_DIR, f"scene_{token}_frame_vid.mp4")
            if not bg_cache.get(idx) and os.path.isfile(bg_p):
                try:
                    data = Path(bg_p).read_bytes()
                    if data:
                        bg_cache[idx] = data
                        meta_dict.setdefault(idx, {"seq": seq})["seq"] = seq
                except OSError:
                    pass
            if not vid_cache.get(idx) and os.path.isfile(vid_p):
                try:
                    data = Path(vid_p).read_bytes()
                    if data:
                        vid_cache[idx] = data
                        meta_dict.setdefault(idx, {"seq": seq})["seq"] = seq
                except OSError:
                    pass
            if not fv_cache.get(idx) and os.path.isfile(fv_p):
                try:
                    data = Path(fv_p).read_bytes()
                    if data:
                        fv_cache[idx] = data
                        if fv_mode.get(idx) not in ("self", "continue"):
                            fv_mode[idx] = "self"
                        meta_dict.setdefault(idx, {"seq": seq})["seq"] = seq
                except OSError:
                    pass


def sync_sheet_and_retag_caches() -> list[dict]:
    try:
        fetch_motion_records.clear()
    except Exception:
        pass
    new_records = fetch_motion_records()
    if not new_records:
        raise RuntimeError("Google 表格没有返回分镜数据；本次不修改现有缓存和成片。")
    _rebind_local_media_by_seq(new_records)
    _store["script_data"] = new_records
    st.session_state["script_data"] = new_records
    st.session_state["_p4_sheet_synced"] = True
    return new_records


_store = get_global_store()
_store.setdefault("scene_cache_meta", {})
_store.setdefault("frame_video_cache", {})
_store.setdefault("frame_video_mode_map", {})
_CACHE_DICT_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "frame_video_cache", "frame_video_mode_map", "scene_cache_meta",
    "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)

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
def _normalize_chart_type(raw_type: str) -> str:
    t = str(raw_type or "").strip().lower()
    if not t or t in ("none", "无", "null", "nan", "-"):
        return "none"
    if "bubble" in t or "气泡" in t or "标签" in t:
        return "bubble"
    if "timeline" in t or "时间轴" in t or "时间线" in t or "历程" in t:
        return "timeline"
    if "card" in t or "卡片" in t or "要点" in t or "分栏" in t:
        return "card"
    if "line" in t or "折线" in t or "趋势" in t or "曲线" in t:
        return "line"
    if "bar" in t or "柱" in t or "对比" in t or "排行" in t:
        return "bar"
    return t


def _extract_chart_spec(row: dict) -> tuple[str, str]:
    """智能识别图表类型与图表数据，兼容多列名、别名、换行/全角符号分隔与内嵌格式。"""
    raw_type = ""
    for k in ("图表类型", "chart_type", "图表", "组件类型", "版式"):
        v = str(row.get(k, "") or "").strip()
        if v:
            raw_type = v
            break
    chart_type = _normalize_chart_type(raw_type)

    raw_data = ""
    for k in ("图表数据", "chart_data", "数据", "图表内容", "卡片内容", "时间轴数据"):
        v = str(row.get(k, "") or "").strip()
        if v:
            raw_data = v
            break

    # 若图表类型单元格里直接写了 "bar: A=10, B=20" 这种内嵌写法，自动拆分
    if not raw_data and ":" in raw_type:
        prefix, rest = raw_type.split(":", 1)
        cand_type = _normalize_chart_type(prefix)
        if cand_type in ("bubble", "timeline", "card", "bar", "line") and rest.strip():
            chart_type = cand_type
            raw_data = rest.strip()

    # 若图表类型有效但图表数据列为空，尝试从标题文字第三段（主标题|副标题|图表数据）兜底提取
    if chart_type != "none" and not raw_data:
        title_parts = [p.strip() for p in str(row.get("标题文字", "") or "").split("|") if p.strip()]
        if len(title_parts) >= 3:
            raw_data = " | ".join(title_parts[2:])

    return chart_type, raw_data


def _parse_kv_pairs(chart_data: str) -> list[tuple[str, str]]:
    """通用键值条目提取：兼容 | / ｜ / ； / ; / 换行 分隔，以及 : / ： / = 键值连接。"""
    if not chart_data:
        return []
    segments = [s.strip() for s in re.split(r"[|｜\r\n;；]+", chart_data) if s.strip()]
    if len(segments) <= 1:
        comma_segs = [s.strip() for s in re.split(r"[,，、]+", chart_data) if s.strip()]
        if len(comma_segs) > 1:
            segments = comma_segs

    items = []
    for seg in segments:
        clean_seg = re.sub(r"^(?:[\d①②③④⑤⑥⑦⑧⑨⑩]+[\.、\)\）]\s*|[-•·]\s*)", "", seg).strip()
        if not clean_seg:
            continue
        m = re.split(r"\s*[:：=]\s*", clean_seg, maxsplit=1)
        if len(m) == 2 and m[0].strip():
            items.append((m[0].strip(), m[1].strip()))
        else:
            ws_parts = clean_seg.split(None, 1)
            if len(ws_parts) == 2:
                items.append((ws_parts[0].strip(), ws_parts[1].strip()))
            else:
                items.append((f"要点 {len(items) + 1}", clean_seg))
    return items


def _parse_numeric_pairs(chart_data: str) -> list[tuple[str, float | None, str, str]]:
    """通用柱状图/折线图数据提取：兼容 =、:、：、空格 以及逗号/竖线/分号/换行分隔。"""
    if not chart_data:
        return []
    segments = [s.strip() for s in re.split(r"[,，、;；|｜\r\n]+", chart_data) if s.strip()]
    pairs = []
    for seg in segments:
        clean_seg = re.sub(r"^(?:[\d]+[\.、\)\）]\s*|[-•·]\s*)", "", seg).strip()
        if not clean_seg:
            continue
        m = re.split(r"\s*(?:=|[:：]|->|→)\s*", clean_seg, maxsplit=1)
        if len(m) == 2 and m[0].strip():
            k, v = m[0].strip(), m[1].strip()
        else:
            tail_m = re.match(r"^(.+?)\s+([-+]?\d*\.?\d+.*)$", clean_seg)
            if not tail_m:
                continue
            k, v = tail_m.group(1).strip(), tail_m.group(2).strip()

        clean_v_display = re.sub(r"#[0-9a-fA-F]{6}", "", v).strip()
        num_match = re.search(r"[-+]?\d*\.?\d+", clean_v_display)
        pairs.append((k, float(num_match.group()) if num_match else None, clean_v_display, v))
    return pairs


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


def _wrap_text(text: str, font, max_width: int) -> list[str]:
    if not text or max_width <= 0:
        return [text]
    lines = []
    current_line = ""
    current_width = 0
    i = 0
    in_highlight = False
    while i < len(text):
        if text[i] == '[' and not in_highlight:
            end = text.find(']', i)
            if end != -1:
                current_line += text[i:end + 1]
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
    r, g, b = rgb[:3]
    hi = (min(255, r + 110), min(255, g + 110), min(255, b + 110), 245)
    d.line(pts, fill=(r, g, b, 85), width=width + 2)
    d.line(pts, fill=(r, g, b, 220), width=width)
    d.line(pts, fill=hi, width=max(2, width // 3))


def build_animated_fg_layers(row: dict, size=(1920, 1080), duration: float = 6.0) -> list[dict]:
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

    chart_type, chart_data = _extract_chart_spec(row)

    font_md = get_chinese_font(int(h * BUBBLE_FONT_RATIO), is_title=False)
    font_sm = get_chinese_font(int(h * CARD_FONT_RATIO), is_title=False)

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

    # 1B. 独立图层：主标题 + 副标题
    base_canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(base_canvas)

    title_raw = str(row.get("标题文字", "")).strip()
    if title_raw:
        title_ratio = TITLE_FONT_RATIO * 2 if chart_type == "bubble" else TITLE_FONT_RATIO
        font_lg = get_chinese_font(int(h * title_ratio), is_title=True)
        font_sub = get_chinese_font(int(h * SUBTITLE_FONT_RATIO), is_title=False)
        parts = title_raw.split("|")
        main_title = parts[0]

        if chart_type == "bubble":
            max_title_w = int(area_w * BUBBLE_TITLE_MAX_WIDTH_RATIO)
        else:
            max_title_w = int(w * TITLE_MAX_WIDTH_RATIO)

        manual_lines = main_title.split("\n")
        title_lines = []
        for ml in manual_lines:
            if TITLE_AUTO_WRAP:
                title_lines.extend(_wrap_text(ml, font_lg, max_title_w))
            else:
                title_lines.append(ml)

        line_height = int(h * title_ratio * 1.2)
        total_title_h = line_height * len(title_lines)

        if chart_type == "bubble":
            center_x = (area_left + area_right) // 2
            ty = int(h * 0.32) - total_title_h // 2 + line_height // 2
        else:
            tx = int(w * 0.08)
            ty = int(h * 0.08)

        for line_idx, line_text in enumerate(title_lines):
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

            if chart_type == "bubble":
                cur_x = center_x - total_line_w // 2
            else:
                cur_x = tx
            cur_y = ty + line_idx * line_height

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

            for clean_t, col, tw in tokens:
                b_draw.text((cur_x, cur_y), clean_t, fill=col, font=font_lg)
                cur_x += tw + 4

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
            b_draw.text((sub_x, sub_y), sub_str, fill=COLOR_TITLE_MAIN, font=font_sub)

        if title_raw:
            buf = BytesIO()
            base_canvas.save(buf, format="PNG")
            layers.append({"png": buf.getvalue(), "start": 0.05, "dir": "up", "cue": "pop", "role": "title"})

    # 2. 图表/卡片依次果决弹出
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
        by = int(h * 0.58)

        draw_metal_box(c, (bx, by, bx + bw, by + bh), bh // 2, COLOR_SUBTITLE, a_top=185, a_bot=85)
        text_x = bx + (bw - text_w) // 2
        text_y = by + (bh - text_h) // 2 - b_tb[1]
        d.text((text_x, text_y), chart_data, fill=COLOR_TITLE_MAIN, font=font_md)

        buf = BytesIO()
        c.save(buf, format="PNG")
        layers.append({"png": buf.getvalue(), "start": min(1.2, duration * 0.2), "dir": "up", "cue": "pop", "role": "chart"})

    elif chart_type == "timeline" and chart_data:
        items = _parse_kv_pairs(chart_data)
        if items:
            cy = int(h * 0.52)
            count = len(items)
            gap_px = int(w * 0.02)
            card_w = min(int(w * 0.22), max(int(w * 0.13), (area_w - gap_px * (count - 1)) // count))
            first_x = area_left + card_w // 2
            last_x = area_right - card_w // 2
            step = (last_x - first_x) // max(1, count - 1) if count > 1 else 0

            line_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw_metal_line(ImageDraw.Draw(line_c), [(first_x, cy), (last_x, cy)], COLOR_TITLE_MAIN, width=max(3, int(h * 0.002)))
            lbuf = BytesIO()
            line_c.save(lbuf, format="PNG")
            layers.append({"png": lbuf.getvalue(), "start": 0.35, "dir": "right", "cue": None, "role": "chart"})

            dot_r = max(10, int(h * 0.012))
            box_top_offset = int(h * 0.036)
            box_bottom_offset = int(h * 0.22)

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
                    COLOR_SUBTITLE,
                    a_top=205,
                    a_bot=130,
                    border_w=max(3, int(h * 0.003 * ss)),
                )
                desc_str = desc.strip()
                chars_per_line = max(5, (card_w - int(w * 0.02)) // max(1, int(h * TIMELINE_DESC_RATIO * 1.05)))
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
                layers.append({"png": buf.getvalue(), "start": t_start, "dir": "up", "cue": "whoosh", "role": "chart"})

    elif chart_type == "card" and chart_data:
        cards = _parse_kv_pairs(chart_data)
        if cards:
            count = len(cards)
            gap = int(w * 0.03)
            card_w = min(int(w * 0.28), (area_w - gap * (count - 1)) // count)
            start_x = area_left + (area_w - (card_w * count + gap * (count - 1))) // 2
            
            card_top, card_bottom, header_h = int(h * 0.35), int(h * 0.75), int(h * 0.12)
            
            for i, (c_title, c_body) in enumerate(cards):
                c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                d = ImageDraw.Draw(c)
                cx1 = start_x + i * (card_w + gap)
                cx2 = cx1 + card_w
                rad_card = int(h * 0.018)
                draw_metal_box(c, (cx1, card_top, cx2, card_bottom), rad_card, COLOR_SUBTITLE, a_top=210, a_bot=140, border_w=max(2, int(h * 0.003)), round_bottom=True)
                draw_metal_box(c, (cx1, card_top, cx2, card_top + header_h), rad_card, COLOR_THEME_PRIMARY, a_top=165, a_bot=65, border_w=max(2, int(h * 0.003)), round_bottom=False)
                d.text((cx1 + int(w * 0.014), card_top + int(header_h * 0.24)), c_title.strip(), fill=COLOR_TITLE_MAIN, font=font_sm)
                body_str = c_body.strip()
                line_len = max(5, (card_w - int(w * 0.028)) // max(1, int(h * CARD_FONT_RATIO * 1.05)))
                wrapped = [body_str[j : j + line_len] for j in range(0, len(body_str), line_len)]
                ty = card_top + header_h + int(h * 0.032)
                for w_line in wrapped[:5]:
                    d.text((cx1 + int(w * 0.014), ty), w_line, fill=(235, 240, 248, 255), font=font_sm)
                    ty += int(h * 0.052)

                buf = BytesIO()
                c.save(buf, format="PNG")
                t_start = 0.6 + (i * (usable_span / count))
                layers.append({"png": buf.getvalue(), "start": t_start, "dir": "up", "cue": "whoosh", "role": "chart"})

    elif chart_type in ("bar", "line") and chart_data:
        pairs = _parse_numeric_pairs(chart_data)
        if pairs:
            axis_pad = int(area_w * 0.15)
            plot_left = area_left + axis_pad
            plot_right = area_right - axis_pad
            plot_w = plot_right - plot_left

            area_top = int(h * 0.32)
            area_bottom = int(h * 0.75)
            area_h = area_bottom - area_top
            has_nums = any(p[1] is not None for p in pairs)
            max_val = max((p[1] for p in pairs if p[1] is not None), default=1.0) or 1.0

            axis_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw_metal_line(
                ImageDraw.Draw(axis_c),
                [(plot_left, area_bottom), (plot_right, area_bottom)],
                COLOR_THEME_PRIMARY,
                width=max(2, int(h * 0.001)),
            )
            abuf = BytesIO()
            axis_c.save(abuf, format="PNG")
            layers.append({"png": abuf.getvalue(), "start": 0.35, "dir": "right", "cue": None, "role": "chart"})

            count = len(pairs)
            if chart_type == "line" and count >= 2:
                step_x = (plot_w - int(w * 0.08)) // max(1, count - 1)
                start_x = plot_left + int(w * 0.04)
                pts = []
                for i, (label, val, disp_v, raw_v) in enumerate(pairs):
                    px = start_x + i * step_x
                    ratio_h = (val / max_val) * 0.78 if (has_nums and val is not None) else (0.35 + 0.45 * (i / max(1, count - 1)))
                    py = area_bottom - max(int(h * 0.05), int(ratio_h * area_h))
                    pts.append((px, py, label, disp_v, raw_v))

                line_c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                draw_metal_line(ImageDraw.Draw(line_c), [(p[0], p[1]) for p in pts], COLOR_TITLE_MAIN, width=max(3, int(h * 0.002)))
                lbuf = BytesIO()
                line_c.save(lbuf, format="PNG")
                layers.append({"png": lbuf.getvalue(), "start": 0.65, "dir": "right", "cue": None, "role": "chart"})

                for i, (px, py, label, disp_v, raw_v) in enumerate(pts):
                    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    d = ImageDraw.Draw(c)
                    r_dot = max(10, int(h * 0.013))
                    d.ellipse([px - r_dot, py - r_dot, px + r_dot, py + r_dot], fill=(*COLOR_TITLE_HIGHLIGHT, 255), outline=(255, 255, 255, 245), width=3)
                    d.text((px - int(w * 0.025), py - int(h * 0.075)), disp_v, fill=COLOR_TITLE_MAIN, font=font_sm)
                    d.text((px - int(w * 0.028), area_bottom + int(h * 0.018)), label, fill=(235, 240, 248, 250), font=font_sm)
                    buf = BytesIO()
                    c.save(buf, format="PNG")
                    layers.append({"png": buf.getvalue(), "start": 0.65 + (i * (usable_span / count)), "dir": "up", "cue": "pop", "role": "chart"})
            else:
                bar_w = min(int(w * 0.09), max(int(w * 0.04), int(plot_w / (count * 1.8))))
                gap = (plot_w - bar_w * count) // (count + 1)
                for i, (label, val, disp_v, raw_v) in enumerate(pairs):
                    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    d = ImageDraw.Draw(c)
                    bx = plot_left + gap + i * (bar_w + gap)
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

    def _layer_priority(layer):
        role = layer.get("role")
        if role == "character":
            return 10
        if role == "title":
            return 30
        return 20

    layers.sort(key=_layer_priority)
    return layers


# ==============================================================================
# 🖼️ 【实时全图层参数化静态合成预览（背景 + 画框视频 + 人物 + 标题图表 + 字幕）】
# ==============================================================================
def _extract_first_frame_image(data: bytes | None, kind: str, at_sec: float = 0.0) -> Image.Image | None:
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
                seek_pos = max(0.0, float(at_sec))
                proc = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{seek_pos:.3f}",
                     "-i", src, "-frames:v", "1", "-q:v", "3", dst],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                )
                if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
                    proc = subprocess.run(
                        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                         "-i", src, "-frames:v", "1", "-q:v", "3", dst],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                    )
                if proc.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0:
                    with Image.open(dst) as im:
                        return im.convert("RGB")
                return None
            finally:
                for p in (src, dst):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        with Image.open(BytesIO(data)) as im:
            try:
                im.seek(0)
            except Exception:
                pass
            return im.convert("RGB")
    except Exception:
        return None


def compose_scene_preview(
    sc: dict,
    target_size: tuple[int, int] = (1920, 1080),
    show_subtitles: bool = True,
    preview_max_w: int = 720,
) -> tuple[bytes, int]:
    """严格读取顶部【全局自定义配置区】参数，将当前镜头的所有素材合成为预览图，并返回有效图表图层数。"""
    tw, th = target_size
    scale = min(1.0, preview_max_w / float(max(tw, th)))
    w = max(320, (int(round(tw * scale)) // 2) * 2)
    h = max(180, (int(round(th * scale)) // 2) * 2)

    # 1. 底层背景层（图片 / 视频首帧 / GIF首帧 / 暗色网格）
    bg_kind = sc.get("bg_media_kind", "missing")
    bg_source_bytes = sc.get("bg_motion_bytes") or sc.get("raw_bg_bytes")
    bg_seek = float(sc.get("bg_video_start", 0.0) or 0.0)
    bg_rgb = _extract_first_frame_image(bg_source_bytes, bg_kind, at_sec=bg_seek)

    if bg_rgb is not None:
        base = ImageOps.fit(bg_rgb, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5)).convert("RGBA")
    else:
        base = Image.new("RGBA", (w, h), (15, 20, 28, 255))
        d_bg = ImageDraw.Draw(base)
        step_g = max(24, int(w * 0.045))
        for gx in range(0, w, step_g):
            d_bg.line([(gx, 0), (gx, h)], fill=(26, 34, 46, 255), width=1)
        for gy in range(0, h, step_g):
            d_bg.line([(0, gy), (w, gy)], fill=(26, 34, 46, 255), width=1)

    # 2. 画框视频层（位于背景上方、靠左侧，严格按 FRAME_VIDEO_* 参数定位缩放）
    fv_bytes = sc.get("frame_video_bytes")
    if isinstance(fv_bytes, (bytes, bytearray)) and fv_bytes:
        fv_seek = float(sc.get("frame_video_start", 0.0) or 0.0)
        fv_rgb = _extract_first_frame_image(bytes(fv_bytes), "video", at_sec=fv_seek)
        if fv_rgb is not None:
            fv_max_w = max(32, (int(w * FRAME_VIDEO_WIDTH_RATIO) // 2) * 2)
            fv_max_h = max(32, (int(h * FRAME_VIDEO_MAX_HEIGHT_RATIO) // 2) * 2)
            ratio = min(fv_max_w / max(1, fv_rgb.width), fv_max_h / max(1, fv_rgb.height))
            fv_w = max(16, (int(fv_rgb.width * ratio) // 2) * 2)
            fv_h = max(16, (int(fv_rgb.height * ratio) // 2) * 2)
            fv_resized = fv_rgb.resize((fv_w, fv_h), resample=Image.Resampling.LANCZOS).convert("RGBA")
            fv_cx = int(w * FRAME_VIDEO_CENTER_X_RATIO)
            fv_x = max(8, min(w - fv_w - 8, fv_cx - fv_w // 2))
            fv_cy = int(h * FRAME_VIDEO_CENTER_Y_RATIO)
            fv_y = max(8, min(h - fv_h - 8, fv_cy - fv_h // 2))
            base.alpha_composite(fv_resized, dest=(fv_x, fv_y))
            ImageDraw.Draw(base).rectangle([fv_x, fv_y, fv_x + fv_w, fv_y + fv_h], outline=(*COLOR_SUBTITLE, 200), width=2)

    # 3. 前景层（人物立绘 + 标题 + 副标题 + 卡片/柱状图/折线图/时间轴/气泡）
    fg_layers = build_animated_fg_layers(sc["row"], (w, h), duration=float(sc.get("duration", 4.0) or 4.0))
    chart_layer_count = sum(1 for l in fg_layers if l.get("role") in ("chart", "bar"))
    for lyr in fg_layers:
        if lyr.get("gif_path") and os.path.exists(lyr["gif_path"]):
            gx, gy, gw, gh = lyr["gif_box"]
            with Image.open(lyr["gif_path"]) as gim:
                try:
                    gim.seek(0)
                except Exception:
                    pass
                g_frame = gim.convert("RGBA").resize((gw, gh), resample=Image.Resampling.LANCZOS)
                char_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                char_layer.paste(g_frame, (gx, gy), g_frame)
                base.alpha_composite(char_layer)
        elif lyr.get("png"):
            with Image.open(BytesIO(lyr["png"])) as pim:
                base.alpha_composite(pim.convert("RGBA"))

    # 4. 底部硬字幕层（按 CAPTION_RATIO_* 与 CAPTION_MARGIN_V_RATIO 参数渲染）
    voice_text = str(sc.get("voice_text", "") or "").strip()
    if show_subtitles and voice_text:
        raw_chunks = [c.strip() for c in re.split(r"[，。！？；：、,\.!\?;]+", voice_text) if c.strip()]
        sample_caption = raw_chunks[0] if raw_chunks else voice_text
        if len(sample_caption) > 18:
            sample_caption = sample_caption[: len(sample_caption) // 2]

        cap_ratio = CAPTION_RATIO_LANDSCAPE if w >= h else CAPTION_RATIO_PORTRAIT
        cap_font_size = max(11, int(h * cap_ratio))
        cap_font = get_chinese_font(cap_font_size, is_title=False)
        d_cap = ImageDraw.Draw(base)
        cb = d_cap.textbbox((0, 0), sample_caption, font=cap_font)
        cw = cb[2] - cb[0]
        ch = cb[3] - cb[1]
        margin_v = int(h * CAPTION_MARGIN_V_RATIO)
        cx = (w - cw) // 2
        cy = h - margin_v - ch - cb[1]
        outline_px = max(1, cap_font_size // 14)
        for ox in range(-outline_px, outline_px + 1):
            for oy in range(-outline_px, outline_px + 1):
                if ox != 0 or oy != 0:
                    d_cap.text((cx + ox, cy + oy), sample_caption, fill=(0, 0, 0, 235), font=cap_font)
        d_cap.text((cx, cy), sample_caption, fill=(255, 255, 255, 255), font=cap_font)

    out_buf = BytesIO()
    base.convert("RGB").save(out_buf, format="JPEG", quality=86, optimize=True)
    return out_buf.getvalue(), chart_layer_count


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

        for i, sc in enumerate(scenes):
            dur = float(sc["duration"])
            frame_count = int(sc.get("frame_count") or max(1, round(dur * fps)))
            exact_dur = frame_count / float(fps)
            exact_samples = int(round(exact_dur * 44100))

            status_box.info(
                f"🎬 正在高清渲染镜头 {sc.get('seq', i + 1)}（{i + 1}/{len(scenes)} · "
                f"{sc.get('bg_media_kind', 'image')} · {w}x{h} · {exact_dur:.2f}s）..."
            )

            # 1. 生成当前镜头的依次出场前景图层
            fg_layers = build_animated_fg_layers(sc["row"], (w, h), duration=exact_dur)

            # 准备画框视频文件（若当前镜头启用画框视频）
            frame_vid_bytes = sc.get("frame_video_bytes")
            frame_vid_start = max(0.0, float(sc.get("frame_video_start", 0.0) or 0.0))
            frame_vid_path = None
            if isinstance(frame_vid_bytes, (bytes, bytearray)) and frame_vid_bytes:
                fv_ext = _media_suffix(bytes(frame_vid_bytes), "video")
                frame_vid_path = os.path.join(tmpdir, f"frame_vid_{i}{fv_ext}")
                with open(frame_vid_path, "wb") as f:
                    f.write(frame_vid_bytes)

            # 2. 【修改4】准备本镜音轨（无论是独立配音还是合并配音切片，直接扣进本镜序号的片段时长容器内）
            voice_source = sc.get("voice_source_bytes")
            if isinstance(voice_source, (bytes, bytearray)) and voice_source:
                voice_path = os.path.join(tmpdir, f"voice_merged_src_{i}.audio")
                with open(voice_path, "wb") as f:
                    f.write(voice_source)
                v_start = max(0.0, float(sc.get("voice_start", 0.0) or 0.0))
                audio_inputs = ["-ss", f"{v_start:.6f}", "-i", voice_path]
            else:
                voice_path = os.path.join(tmpdir, f"voice_{i}.audio")
                with open(voice_path, "wb") as f:
                    f.write(sc.get("voice_bytes") or create_silent_wav(exact_dur))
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

            # 实拍背景视频自带音轨检测与混入
            bg_motion_bytes = sc.get("bg_motion_bytes") or sc.get("px_video_bytes")
            bg_motion_kind = sc.get("bg_media_kind", "video")
            raw_vid_path = None
            if bg_motion_bytes:
                bg_ext = _media_suffix(bg_motion_bytes, bg_motion_kind)
                raw_vid_path = os.path.join(tmpdir, f"bg_motion_{i}{bg_ext}")
                with open(raw_vid_path, "wb") as f:
                    f.write(bg_motion_bytes)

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

            # 画框视频自带音轨检测与混入（不循环，播完自然静音）
            if frame_vid_path and FRAME_VIDEO_AUDIO_GAIN > 0:
                fv_has_audio, fv_total_dur = _probe_video_audio_info(frame_vid_path)
                if fv_has_audio and (fv_total_dur <= 0 or frame_vid_start < fv_total_dur):
                    audio_inputs.extend(["-fflags", "+genpts", "-i", frame_vid_path])
                    fv_audio_end = frame_vid_start + exact_dur
                    filter_parts.append(
                        f"[{in_idx}:a]aresample=44100,aformat=channel_layouts=stereo,"
                        f"atrim=start={frame_vid_start:.6f}:end={fv_audio_end:.6f},"
                        f"asetpts=N/SR/TB,volume={FRAME_VIDEO_AUDIO_GAIN}[fva{in_idx}]"
                    )
                    mix_labels.append(f"[fva{in_idx}]")
                    in_idx += 1

            filter_parts.append(
                f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
                f"alimiter=limit=0.95,aresample=44100,asetpts=PTS-STARTPTS,apad,atrim=end_sample={exact_samples}[aout]"
            )

            mixed_audio_path = os.path.join(tmpdir, f"mixed_{i}.wav")
            run_ffmpeg([
                "ffmpeg", "-y", *audio_inputs,
                "-filter_complex", ";".join(filter_parts),
                "-map", "[aout]",
                "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
                mixed_audio_path,
            ])

            # 3. 【修改5】渲染底层干净背景 + 画框视频层（背景上方 · 左侧） + 前景图层，单镜使用 mkv + pcm_s16le 零漂移封口
            clip_out = os.path.join(tmpdir, f"clip_{i}.mkv")
            vid_inputs = []
            vf_chains = []

            bg_motion_bytes = sc.get("bg_motion_bytes") or sc.get("px_video_bytes")
            bg_motion_kind = sc.get("bg_media_kind", "video")
            has_valid_video_stream = False
            if bg_motion_bytes:
                bg_ext = _media_suffix(bg_motion_bytes, bg_motion_kind)
                raw_vid_path = os.path.join(tmpdir, f"bg_motion_{i}{bg_ext}")
                if not os.path.exists(raw_vid_path):
                    with open(raw_vid_path, "wb") as f:
                        f.write(bg_motion_bytes)
                v_probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", raw_vid_path],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                has_valid_video_stream = (v_probe.returncode == 0 and "video" in (v_probe.stdout or ""))

            if has_valid_video_stream:
                if bg_motion_kind == "gif":
                    vid_inputs.extend(["-stream_loop", "-1", "-i", raw_vid_path])
                else:
                    vid_inputs.extend(["-stream_loop", "-1", "-fflags", "+genpts", "-i", raw_vid_path])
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
                fallback_img = None
                for cand_bytes in (sc.get("raw_bg_bytes"), bg_motion_bytes):
                    if cand_bytes:
                        try:
                            fallback_img = Image.open(BytesIO(cand_bytes)).convert("RGB")
                            break
                        except Exception:
                            pass
                if fallback_img is not None:
                    im = ImageOps.fit(fallback_img, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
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
                    total_frames = max(1, int(exact_dur * fps))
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
                fv_cx = int(w * FRAME_VIDEO_CENTER_X_RATIO)
                fv_cy = int(h * FRAME_VIDEO_CENTER_Y_RATIO)
                fv_end = frame_vid_start + exact_dur
                fv_pad = f"fv{v_in_idx}"
                next_pad = f"bg_fv{v_in_idx}"
                vf_chains.append(
                    f"[{v_in_idx}:v]fps={fps},"
                    f"scale=w='min({fv_max_w},trunc(iw*min({fv_max_w}/iw,{fv_max_h}/ih)/2)*2)':"
                    f"h='min({fv_max_h},trunc(ih*min({fv_max_w}/iw,{fv_max_h}/ih)/2)*2)':flags=lanczos,"
                    f"setsar=1,tpad=stop_mode=clone:stop_duration={fv_end + 1.0:.3f},"
                    f"trim=start={frame_vid_start:.6f}:end={fv_end:.6f},"
                    f"setpts=PTS-STARTPTS,format=rgba[{fv_pad}]"
                )
                vf_chains.append(
                    f"[{prev_pad}][{fv_pad}]overlay=x='max(16,min({w}-overlay_w-16,{fv_cx}-overlay_w/2))':y='max(16,min({h}-overlay_h-16,{fv_cy}-overlay_h/2))'[{next_pad}]"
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
                    y_expr = f"if(between({dt},0,{t_snap:.2f}),{int(h * 0.04)}*pow(1-({dt}/{t_snap:.2f}),3),0)"
                    vf_chains.append(
                        f"[{v_in_idx}:v]format=rgba[fga{v_in_idx}];"
                        f"[{prev_pad}][fga{v_in_idx}]overlay=x='0':y='{y_expr}':enable='gte(t,{t0:.2f})'[{next_pad}]"
                    )
                elif lyr.get("dir") == "right":
                    x_expr = f"if(between({dt},0,{snap:.3f}),-{int(w * 0.045)}*pow(1-{p},3),0)"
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
                    c_wobble = f"{int(w * 0.012 * (c_amp / 0.25))}*exp(-5.0*{c_p})*sin(13.0*{c_p})"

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
                    dx_wobble = f"{int(w * 0.016 * (amp / 0.30))}*exp(-4.8*{p})*sin(13.5*{p})"
                    dy_bounce = f"{int(h * 0.042)}*exp(-5.5*{p})*cos(10.5*{p})"
                    dy_breath = f"if(gt(t,{t0 + snap:.2f}),{breath_px:.1f}*sin((t-{t0 + snap:.2f})*2.5),0)" if breath_px > 0 else "0"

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

            vf_chains.append(
                f"[{prev_pad}]tpad=stop_mode=clone:stop_duration={exact_dur:.3f},"
                f"fps={fps},trim=end_frame={frame_count},settb=AVTB,"
                f"setpts=N/({fps}*TB),format=yuv420p[vout]"
            )
            vid_inputs.extend(["-i", mixed_audio_path])
            audio_map_idx = v_in_idx

            run_ffmpeg([
                "ffmpeg", "-y", *vid_inputs,
                "-filter_complex", ";".join(vf_chains),
                "-map", "[vout]", "-map", f"{audio_map_idx}:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "2",
                "-pix_fmt", "yuv420p", "-r", str(fps), "-vsync", "cfr", "-video_track_timescale", "90000",
                "-frames:v", str(frame_count),
                "-c:a", "copy",
                clip_out,
            ])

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
            for _tmp_k in ("raw_bg_bytes", "px_video_bytes", "bg_motion_bytes", "voice_bytes", "sfx_bytes", "frame_video_bytes"):
                sc[_tmp_k] = None
            gc.collect()

            clip_paths.append(clip_out)
            progress_bar.progress((i + 1) / (len(scenes) + 1))

        # 4. 无损拼接全片分镜（MKV + PCM 音轨无任何分帧填充延迟）
        status_box.info("🔗 正在无缝拼接全片分镜、叠加全局背景音乐与烧录高清字幕...")
        concat_txt = os.path.join(tmpdir, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for cp in clip_paths:
                f.write(f"file '{cp}'\n")

        merged_mkv = os.path.join(tmpdir, "merged.mkv")
        total_dur = sum(float(s["duration"]) for s in scenes)
        expected_total_frames = sum(int(s.get("frame_count") or max(1, round(float(s["duration"]) * fps))) for s in scenes)
        run_ffmpeg([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy", merged_mkv,
        ])

        current_media = merged_mkv

        # 5. 可选：混入全局背景音乐 BGM
        if bgm_bytes and bgm_volume > 0:
            bgm_path = os.path.join(tmpdir, "bgm.audio")
            with open(bgm_path, "wb") as f:
                f.write(bgm_bytes)
            bgm_mkv = os.path.join(tmpdir, "with_bgm.mkv")
            fade_start = max(0.0, total_dur - 2.0)
            run_ffmpeg([
                "ffmpeg", "-y", "-i", current_media,
                "-stream_loop", "-1", "-i", bgm_path,
                "-filter_complex",
                f"[1:a]aresample=44100,volume={bgm_volume},afade=t=out:st={fade_start:.2f}:d=2.0[bgm];"
                f"[0:a][bgm]amix=inputs=2:duration=first:normalize=0[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "pcm_s16le",
                bgm_mkv,
            ])
            current_media = bgm_mkv

        # 6. 可选：烧录中文字幕
        final_mkv = os.path.join(tmpdir, "final_output.mkv")
        if enable_subtitles:
            srt_path = os.path.join(tmpdir, "captions.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(build_srt_content(scenes))

            ass_path = os.path.join(tmpdir, "captions.ass")
            font_path = find_chinese_font_path(FONT_FILE_BODY)
            fonts_dir = os.path.dirname(font_path) if font_path else "assets"
            font_family = "sans-serif"
            if font_path:
                try:
                    font_family = ImageFont.truetype(font_path, size=20).getname()[0]
                except Exception:
                    pass

            font_size = max(12, int(h * CAPTION_RATIO_LANDSCAPE) if w >= h else int(h * CAPTION_RATIO_PORTRAIT))
            margin_v = int(h * CAPTION_MARGIN_V_RATIO)
            outline_w = max(1.5, round(font_size / 14.0, 1))

            raw_ass_path = os.path.join(tmpdir, "raw_captions.ass")
            run_ffmpeg(["ffmpeg", "-y", "-i", srt_path, raw_ass_path])
            with open(raw_ass_path, "r", encoding="utf-8", errors="ignore") as f:
                ass_events = [line for line in f.readlines() if line.startswith("Dialogue:")]

            ass_header = (
                "[Script Info]\n"
                "ScriptType: v4.00+\n"
                f"PlayResX: {w}\n"
                f"PlayResY: {h}\n"
                "ScaledBorderAndShadow: yes\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding\n"
                f"Style: Default,{font_family},{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H66000000,"
                f"0,0,0,0,100,100,0,0,1,{outline_w},1,2,20,20,{margin_v},1\n\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            )
            with open(ass_path, "w", encoding="utf-8") as f:
                f.write(ass_header + "".join(ass_events))

            esc_ass = ass_path.replace("\\", "/").replace(":", "\\:")
            esc_fdir = fonts_dir.replace("\\", "/").replace(":", "\\:")
            run_ffmpeg([
                "ffmpeg", "-y", "-i", current_media,
                "-vf", f"ass='{esc_ass}':fontsdir='{esc_fdir}'",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2",
                "-vsync", "0",
                "-c:a", "copy", final_mkv,
            ])
        else:
            final_mkv = current_media

        # 7. 全片一次性封装为标准 MP4 + AAC，彻底消除分段封装累积延迟
        faststart_mp4 = os.path.join(tmpdir, "final_faststart.mp4")
        run_ffmpeg([
            "ffmpeg", "-y", "-i", final_mkv,
            "-map", "0:v:0", "-map", "0:a?",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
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
        shutil.copyfile(faststart_mp4, temp_export_path)
        if os.path.getsize(temp_export_path) != os.path.getsize(faststart_mp4):
            raise RuntimeError("导出文件复制不完整，已保留旧成片。")
        os.replace(temp_export_path, out_disk_path)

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
    result = {}
    for key in _CACHE_DICT_KEYS:
        value = st.session_state.get(key)
        if isinstance(value, dict):
            result[key] = dict(value)
        else:
            fallback = _store.get(key, {})
            result[key] = dict(fallback) if isinstance(fallback, dict) else {}
    return result


def _valid_audio(data):
    return isinstance(data, (bytes, bytearray)) and len(data) > 256 and _audio_duration_seconds(bytes(data)) > 0.08


def _scene_cache_index_by_seq(scene_cache_meta: dict, records: list[dict] | None = None) -> dict[str, int]:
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
            cache_idx = int(raw_idx)
        except (TypeError, ValueError):
            continue
        buckets.setdefault(seq, []).append((cache_idx, meta))

    prompt_by_seq: dict[str, str] = {}
    for row in records or []:
        seq = _normalize_seq_value(row.get("序号", ""))
        if seq and seq not in prompt_by_seq:
            prompt_by_seq[seq] = str(row.get("背景提示词", "") or "").strip()

    mapping: dict[str, int] = {}
    for seq, items in buckets.items():
        target_prompt = prompt_by_seq.get(seq, "")

        def _score(pair: tuple[int, dict]):
            cache_idx, meta = pair
            prompt_match = 1 if target_prompt and str(meta.get("bg_prompt", "") or "").strip() == target_prompt else 0
            try:
                updated_at = float(meta.get("updated_at") or 0.0)
            except (TypeError, ValueError):
                updated_at = 0.0
            return (prompt_match, updated_at, cache_idx)

        best_idx, _ = max(items, key=_score)
        mapping[seq] = best_idx
    return mapping


def _find_character_asset(row):
    char_pos_raw = str(row.get("人物位置", "none")).strip().lower()
    char_parts = [p.strip() for p in char_pos_raw.split(":")]
    char_pos = char_parts[0] if char_parts else "none"
    char_spec = str(row.get("出场人物", "")).strip()
    if not char_spec or "-" not in char_spec or char_pos not in ("left", "right"):
        return None
    c_name, c_expr = char_spec.split("-", 1)
    for ext in (".gif", ".png", ".webp"):
        c_file = os.path.join(CHARACTER_DIR, c_name.strip(), f"{c_expr.strip()}{ext}")
        if os.path.exists(c_file):
            return c_file
    return None


def _build_ready_scenes(records: list[dict], caches: dict, voice_mode: str):
    bg_raw_cache = caches["bg_raw_cache"]
    px_video_cache = caches["px_video_cache"]
    visual_cache = caches["visual_cache"]
    frame_video_cache = caches.get("frame_video_cache", {})
    frame_video_mode_map = caches.get("frame_video_mode_map", {})
    scene_cache_meta = caches["scene_cache_meta"]
    audio_cache = caches["audio_cache"]
    voice_cache = caches["voice_cache"]
    sfx_cache = caches["sfx_cache"]
    sfx_final_cache = caches["sfx_final_cache"]

    merged_voice_entry = None
    merged_segments = {}
    if voice_mode == "merged":
        for key in ("__merged__", "merged", "all", "__all__"):
            if key in audio_cache or key in voice_cache:
                merged_voice_entry = audio_cache.get(key) or voice_cache.get(key)
                break
        if merged_voice_entry is None and len(audio_cache) == 1 and len(records) > 1:
            merged_voice_entry = next(iter(audio_cache.values()))
        if merged_voice_entry is None and len(voice_cache) == 1 and len(records) > 1:
            merged_voice_entry = next(iter(voice_cache.values()))
        merged_segments = _parse_merged_voice_segments(merged_voice_entry, records)

    seq_to_cache_idx = _scene_cache_index_by_seq(scene_cache_meta, records)
    seen_seqs: dict[str, int] = {}
    duplicate_seqs: dict[str, list[int]] = {}
    for row_idx, row in enumerate(records):
        seq = _norm_seq_id(row, row_idx)
        if seq in seen_seqs:
            duplicate_seqs.setdefault(seq, [seen_seqs[seq] + 1]).append(row_idx + 1)
        else:
            seen_seqs[seq] = row_idx

    resolved_cache_idx: dict[int, int] = {}
    used_cache_indices: set[int] = set()
    for row_idx, row in enumerate(records):
        seq = _norm_seq_id(row, row_idx)
        if seq in duplicate_seqs:
            continue
        if seq in seq_to_cache_idx:
            resolved_cache_idx[row_idx] = seq_to_cache_idx[seq]
            used_cache_indices.add(seq_to_cache_idx[seq])

    for row_idx, row in enumerate(records):
        seq = _norm_seq_id(row, row_idx)
        if row_idx in resolved_cache_idx or seq in duplicate_seqs:
            continue
        meta_at_row = scene_cache_meta.get(row_idx)
        if isinstance(meta_at_row, dict) and _normalize_seq_value(meta_at_row.get("seq", "")) not in ("", seq):
            continue
        if row_idx not in used_cache_indices:
            resolved_cache_idx[row_idx] = row_idx
            used_cache_indices.add(row_idx)

    scenes = []
    active_frame_video_bytes = None
    active_frame_origin_seq = None
    active_frame_elapsed = 0.0

    # 【修改3】记录上一个有效片段的背景素材，供缺失背景的后续片段沿用
    last_valid_bg_video = None
    last_valid_bg_image = None
    last_valid_is_dark_grid = False
    last_valid_bg_origin_seq = None

    for idx, row in enumerate(records):
        seq = _norm_seq_id(row, idx)
        problems = []
        duration = 3.0
        if seq in duplicate_seqs:
            rows_desc = "、".join(str(r) for r in duplicate_seqs[seq])
            problems.append(f"Google 表格中存在重复序号 {seq}（第 {rows_desc} 行），无法安全匹配缓存素材")

        cache_idx = resolved_cache_idx.get(idx)
        meta_item = scene_cache_meta.get(cache_idx, {}) if cache_idx is not None else {}
        if not isinstance(meta_item, dict):
            meta_item = {}
        meta_seq = _normalize_seq_value(meta_item.get("seq", ""))
        if meta_seq and meta_seq != seq:
            problems.append(f"缓存素材绑定的是序号 {meta_seq}，与当前第 {idx + 1} 行序号 {seq} 不一致")

        video_item = _cache_item(px_video_cache, cache_idx, seq) if cache_idx is not None else None
        raw_bg_item = _cache_item(bg_raw_cache, cache_idx, seq) if cache_idx is not None else None
        visual_item = _cache_item(visual_cache, cache_idx, seq) if cache_idx is not None else None
        video_bytes = _extract_binary(video_item, ("video_bytes", "bytes", "data"))
        raw_bg_bytes = _extract_binary(raw_bg_item, ("image_bytes", "bytes", "data"))
        visual_bytes = _extract_binary(visual_item, ("preview_bytes", "bytes", "data"))

        bg_prompt = str(row.get("背景提示词", "") or "").strip()
        # 只有表格里明确填写 dark_grid 时才视为暗色网格；空提示词不能被缓存里的 source="dark_grid" 劫持
        is_dark_grid = (bg_prompt.lower() == "dark_grid")

        # 当前镜头没有自带视频/图片，且表格未指定 dark_grid 时，逐级沿用上一个有效镜头（含上一镜继承来的背景）
        bg_inherited_from = None
        if not video_bytes and not raw_bg_bytes and not is_dark_grid:
            if last_valid_bg_video or last_valid_bg_image or last_valid_is_dark_grid:
                video_bytes = last_valid_bg_video
                raw_bg_bytes = last_valid_bg_image
                is_dark_grid = last_valid_is_dark_grid
                bg_inherited_from = last_valid_bg_origin_seq

        bg_media_bytes = None
        bg_media_kind = "missing"
        if video_bytes:
            bg_media_bytes = video_bytes
            bg_media_kind = _detect_media_kind(video_bytes, forced_video=True)
        elif raw_bg_bytes:
            detected = _detect_media_kind(raw_bg_bytes)
            if detected == "animated_image":
                problems.append("底层背景为动态 WebP/APNG，当前渲染器仅支持 MP4/MOV/GIF/静态图")
            elif detected in ("video", "gif"):
                bg_media_bytes = raw_bg_bytes
                bg_media_kind = detected
            elif detected == "image":
                bg_media_bytes = raw_bg_bytes
                bg_media_kind = "image"
            else:
                problems.append("底层背景无法识别为有效图片或视频")
        elif is_dark_grid:
            bg_media_kind = "dark_grid"
        else:
            problems.append("缺少背景素材（未找到动态视频、GIF 或原始背景图片，且前序无可用背景可沿用）")
            if visual_bytes:
                problems.append("检测到静态合成预览图，但缺少底层干净背景图，已拒绝直接使用预览图")

        # 更新“上一个有效片段背景”，如果当前镜是沿用来的，last_valid_* 会原封不动传给再下一个空背景镜头
        if bg_media_kind in ("video", "gif", "image", "dark_grid"):
            last_valid_bg_video = video_bytes if bg_media_kind in ("video", "gif") else None
            last_valid_bg_image = raw_bg_bytes if bg_media_kind == "image" else None
            last_valid_is_dark_grid = (bg_media_kind == "dark_grid")
            if not bg_inherited_from:
                last_valid_bg_origin_seq = seq

        char_spec = str(row.get("出场人物", "")).strip()
        char_pos = str(row.get("人物位置", "none")).strip().lower().split(":")[0]
        char_asset = _find_character_asset(row)
        char_kind = "none"
        if char_spec and char_pos in ("left", "right"):
            if not char_asset:
                problems.append(f"缺少出场人物素材 {char_spec}")
            else:
                char_kind = "gif" if char_asset.lower().endswith(".gif") else "image"

        raw_sheet_dur = str(row.get("片段时长", "")).strip()
        sheet_dur = _seconds_value(raw_sheet_dur)
        voice_text = str(row.get("配音文字", "")).strip()
        voice_bytes = None
        voice_source_bytes = None
        voice_source_id = None
        voice_start = None
        voice_kind = "无配音"
        if not voice_text:
            duration = sheet_dur if sheet_dur and sheet_dur > 0 else _no_voice_duration(row)
            voice_kind = f"无配音（{'表格时长' if sheet_dur and sheet_dur > 0 else '按字数'} {duration:.1f}s）"
        elif voice_mode == "merged":
            merged_bytes = _extract_binary(merged_voice_entry, ("bytes", "audio_bytes", "data"))
            seg = merged_segments.get(seq) or merged_segments.get(f"__idx_{idx}")
            if not _valid_audio(merged_bytes):
                problems.append("合并配音模式未找到有效的整段配音音频")
            elif not seg:
                problems.append("合并配音缺少明确的片段时间标记，无法安全分配到当前镜头")
            else:
                voice_source_bytes = merged_bytes
                voice_source_id = str(
                    (merged_voice_entry.get("group_id") or merged_voice_entry.get("audio_id") or merged_voice_entry.get("id"))
                    if isinstance(merged_voice_entry, dict) else ""
                ) or hashlib.sha256(merged_bytes).hexdigest()
                voice_start = seg["start"]
                duration = seg["duration"]
                voice_kind = f"合并配音（{voice_start:.2f}s–{voice_start + duration:.2f}s）"
        else:
            v_item = _cache_item(audio_cache, idx, seq)
            if v_item is None:
                v_item = _cache_item(voice_cache, idx, seq)

            merged_item = None
            for cache_obj in (audio_cache, voice_cache):
                if not isinstance(cache_obj, dict):
                    continue
                for key in (f"seq:{seq}", f"scene:{seq}", seq, idx, str(idx), "__merged__", "merged", "all", "__all__"):
                    candidate = cache_obj.get(key)
                    if isinstance(candidate, dict) and candidate.get("is_merged"):
                        merged_item = candidate
                        break
                if merged_item:
                    break

            if merged_item:
                merged_bytes = _extract_binary(merged_item, ("bytes", "audio_bytes", "data"))
                seg_map = _parse_merged_voice_segments(merged_item, records)
                seg = seg_map.get(seq) or seg_map.get(f"__idx_{idx}")
                if not _valid_audio(merged_bytes):
                    problems.append("合并配音文件无效")
                elif not seg:
                    problems.append("合并配音缺少该镜头的起止时间标记")
                else:
                    voice_source_bytes = merged_bytes
                    voice_source_id = str(
                        merged_item.get("group_id") or merged_item.get("audio_id") or merged_item.get("id") or ""
                    ) or hashlib.sha256(merged_bytes).hexdigest()
                    voice_start = seg["start"]
                    duration = seg["duration"]
                    voice_kind = f"合并配音（{voice_start:.2f}s–{voice_start + duration:.2f}s）"
            else:
                v_bytes = _extract_binary(v_item, ("bytes", "audio_bytes", "data"))
                if not _valid_audio(v_bytes):
                    problems.append("缺少当前镜头的有效配音")
                else:
                    voice_bytes = v_bytes
                    duration = _audio_duration_seconds(v_bytes)
                    voice_kind = f"独立配音（{duration:.2f}s）"

        bg_audio_desc = str(row.get("背景音", "")).strip()
        sfx_item = _cache_item(sfx_final_cache, idx, seq)
        if sfx_item is None:
            sfx_item = _cache_item(sfx_cache, idx, seq)
        sfx_bytes = _extract_binary(sfx_item, ("bytes", "audio_bytes", "data"))
        sfx_kind = "无"
        if bg_audio_desc:
            if _valid_audio(sfx_bytes):
                sfx_kind = f"已就绪（{bg_audio_desc[:14]}）"
            else:
                problems.append(f"缺少背景音素材：{bg_audio_desc[:18]}")

        # 【最高指令】表格填写的“片段时长”覆盖计算时长
        if sheet_dur and sheet_dur > 0:
            duration = sheet_dur

        thumb_source = raw_bg_bytes if raw_bg_bytes else (video_bytes if bg_media_kind == "video" else None)
        thumb_kind = "image" if raw_bg_bytes else bg_media_kind

        # 🖼️ 解析画框视频轨道（支持「独立画框视频」与跨片段「延续上一镜画框视频」）
        frame_vid_mode = frame_video_mode_map.get(cache_idx) if cache_idx is not None else None
        raw_frame_vid = _extract_binary(
            _cache_item(frame_video_cache, cache_idx, seq) if cache_idx is not None else None,
            ("video_bytes", "bytes", "data"),
        )
        if frame_vid_mode not in ("none", "self", "continue"):
            frame_vid_mode = "self" if raw_frame_vid else "none"

        scene_frame_video_bytes = None
        scene_frame_video_start = 0.0
        frame_kind = "无"
        if frame_vid_mode == "self":
            if raw_frame_vid:
                active_frame_video_bytes = raw_frame_vid
                active_frame_origin_seq = seq
                active_frame_elapsed = 0.0
                scene_frame_video_bytes = active_frame_video_bytes
                scene_frame_video_start = 0.0
                active_frame_elapsed += float(duration)
                frame_kind = f"独立画框 ({scene_frame_video_start:.2f}–{active_frame_elapsed:.2f}s)"
            else:
                active_frame_video_bytes = None
                active_frame_origin_seq = None
                active_frame_elapsed = 0.0
                problems.append("当前镜头已设为「独立画框视频」，但尚未上传画框视频文件")
        elif frame_vid_mode == "continue":
            if active_frame_video_bytes:
                scene_frame_video_bytes = active_frame_video_bytes
                scene_frame_video_start = active_frame_elapsed
                active_frame_elapsed += float(duration)
                frame_kind = f"延续镜头 {active_frame_origin_seq} ({scene_frame_video_start:.2f}–{active_frame_elapsed:.2f}s)"
            else:
                frame_kind = "无（前序无可用画框）"
        else:
            active_frame_video_bytes = None
            active_frame_origin_seq = None
            active_frame_elapsed = 0.0
            frame_kind = "无"

        row_for_render = dict(row)
        row_for_render["__render_character_path"] = char_asset
        parsed_chart_type, parsed_chart_data = _extract_chart_spec(row_for_render)
        bg_kind_display = f"{bg_media_kind}(沿用镜{bg_inherited_from})" if bg_inherited_from else bg_media_kind
        scenes.append({
            "idx": idx,
            "seq": seq,
            "sheet_row_number": row.get("__sheet_row_number"),
            "segment_title": str(row.get("片段", "")).strip(),
            "row": row_for_render,
            "duration": float(duration),
            "voice_text": voice_text,
            "voice_bytes": voice_bytes,
            "voice_source_bytes": voice_source_bytes,
            "voice_source_id": voice_source_id,
            "voice_start": voice_start,
            "sfx_bytes": sfx_bytes if _valid_audio(sfx_bytes) else None,
            "raw_bg_bytes": raw_bg_bytes if bg_media_kind == "image" else None,
            "px_video_bytes": video_bytes,
            "bg_motion_bytes": bg_media_bytes if bg_media_kind in ("video", "gif") else None,
            "bg_media_kind": bg_media_kind,
            "bg_kind_display": bg_kind_display,
            "frame_video_bytes": scene_frame_video_bytes,
            "frame_video_start": scene_frame_video_start,
            "frame_kind": frame_kind,
            "chart_kind": f"{parsed_chart_type}" if parsed_chart_data else f"{parsed_chart_type}(无数据)",
            "char_asset": char_asset,
            "char_kind": char_kind,
            "voice_kind": voice_kind,
            "sfx_kind": sfx_kind,
            "thumb_bytes": _make_thumbnail(thumb_source, thumb_kind, 320),
            "problems": problems,
            "ready": len(problems) == 0,
        })

    timeline_cursor = 0.0
    frame_cursor = 0
    for sc in scenes:
        sc["timeline_start"] = timeline_cursor
        sc["duration"] = max(0.05, float(sc["duration"]))
        scene_frames = max(1, int(round(sc["duration"] * RENDER_FPS)))
        sc["frame_count"] = scene_frames
        sc["duration"] = scene_frames / float(RENDER_FPS)
        sc["timeline_end"] = timeline_cursor + sc["duration"]
        sc["frame_start"] = frame_cursor
        sc["frame_end"] = frame_cursor + scene_frames
        timeline_cursor = sc["timeline_end"]
        frame_cursor = sc["frame_end"]

    video_elapsed = 0.0
    prev_video_hash = None
    for sc in scenes:
        bg_bytes = sc.get("bg_motion_bytes")
        if bg_bytes and sc.get("bg_media_kind") == "video":
            vid_hash = hashlib.sha256(bg_bytes).hexdigest()
            if vid_hash == prev_video_hash:
                sc["bg_video_start"] = video_elapsed
                video_elapsed += float(sc["duration"])
            else:
                sc["bg_video_start"] = 0.0
                video_elapsed = float(sc["duration"])
                prev_video_hash = vid_hash
        else:
            sc["bg_video_start"] = 0.0
            video_elapsed = 0.0
            prev_video_hash = None

    return scenes


def _sync_merged_durations_to_sheet(scenes: list[dict]) -> int:
    ws = _get_motion_worksheet()
    all_values = ws.get_all_values()
    if not all_values:
        raise RuntimeError("motion-Script 工作表为空，找不到表头。")
    headers = [str(h).strip() for h in all_values[0]]
    if "序号" not in headers or "片段时长" not in headers:
        raise RuntimeError("motion-Script 表格缺少“序号”或“片段时长”列。")

    seq_col = headers.index("序号")
    dur_col = headers.index("片段时长")

    def _column_letter(n: int) -> str:
        res = ""
        while n:
            n, rem = divmod(n - 1, 26)
            res = chr(65 + rem) + res
        return res

    dur_letter = _column_letter(dur_col + 1)
    seq_to_sheet_row = {}
    for sheet_row_no, row_vals in enumerate(all_values[1:], start=2):
        s_val = row_vals[seq_col] if seq_col < len(row_vals) else ""
        norm_s = _normalize_seq_value(s_val)
        if norm_s:
            seq_to_sheet_row[norm_s] = sheet_row_no

    batch_updates = []
    for sc in scenes:
        target_seq = str(sc.get("seq", "")).strip()
        sheet_row = seq_to_sheet_row.get(target_seq)
        if sheet_row:
            dur_str = f"{float(sc['duration']):.2f}"
            batch_updates.append({
                "range": f"{dur_letter}{sheet_row}",
                "values": [[dur_str]],
            })

    if not batch_updates:
        return 0
    ws.batch_update(batch_updates, value_input_option="RAW")
    return len(batch_updates)


# ==============================================================================
# 🖥️ 【Streamlit UI 界面与成片渲染控制】
# ==============================================================================
st.markdown(
    """
    <style>
        footer { visibility: hidden; }
        header[data-testid="stHeader"] { background-color: transparent !important; }
        .block-container {
            max-width: 1200px !important;
            padding-top: 2rem !important;
            padding-bottom: 2.5rem !important;
        }
        .scene-card {
            border: 1px solid rgba(148, 163, 184, 0.25);
            border-radius: 12px;
            padding: 12px 14px;
            margin-bottom: 10px;
            background: rgba(15, 23, 42, 0.28);
        }
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("🎞️ 全自动视频合成中心（4/4）")
st.caption("数据先从 Google 表格抓取；图文素材与配音、背景音来自前三页缓存，全部核对通过后渲染最终成片。")

# 1. 抓取 Google 表格
top_c1, top_c2 = st.columns([2.2, 1])
with top_c1:
    st.subheader("1. 读取 Google 表格并匹配前三页缓存")
with top_c2:
    if st.button("🔄 从 Google 表格抓取并匹配", type="primary", width="stretch"):
        try:
            with st.spinner("正在读取 Google 表格 motion-Script 最新分镜..."):
                sync_sheet_and_retag_caches()
                temp_caches = _get_page_caches()
                temp_scenes = _build_ready_scenes(_store["script_data"], temp_caches, "auto")
                has_merged_voice = any(sc.get("voice_source_bytes") for sc in temp_scenes)
                updated_rows = 0
                if has_merged_voice:
                    raw_records_no_dur = [{**r, "片段时长": ""} for r in _store["script_data"]]
                    pure_merged_scenes = _build_ready_scenes(raw_records_no_dur, temp_caches, "auto")
                    merged_only = [s for s in pure_merged_scenes if s.get("voice_source_bytes")]
                    if merged_only:
                        updated_rows = _sync_merged_durations_to_sheet(merged_only)
                        sync_sheet_and_retag_caches()
            if updated_rows > 0:
                st.success(f"已抓取 {len(_store['script_data'])} 行分镜，并将 {updated_rows} 条合并配音时长同步写入表格「片段时长」列。")
            else:
                st.success(f"已抓取最新分镜，共 {len(_store['script_data'])} 行。")
            st.rerun()
        except Exception as e:
            st.error(f"抓取或同步 Google 表格失败：{e}")

if not st.session_state.get("_p4_sheet_synced"):
    try:
        sync_sheet_and_retag_caches()
        temp_caches = _get_page_caches()
        temp_scenes = _build_ready_scenes(_store["script_data"], temp_caches, "auto")
        if any(sc.get("voice_source_bytes") for sc in temp_scenes):
            raw_records_no_dur = [{**r, "片段时长": ""} for r in _store["script_data"]]
            pure_merged_scenes = _build_ready_scenes(raw_records_no_dur, temp_caches, "auto")
            merged_only = [s for s in pure_merged_scenes if s.get("voice_source_bytes")]
            if merged_only and _sync_merged_durations_to_sheet(merged_only) > 0:
                sync_sheet_and_retag_caches()
    except Exception as e:
        st.warning(f"自动读取 Google 表格失败：{e}。请点击右上角“从 Google 表格抓取并匹配”。")

script_records = _store.get("script_data") or []
caches = _get_page_caches()

if not script_records:
    st.info("尚未获取到 Google 表格分镜数据。请点击上方“从 Google 表格抓取并匹配”。")
    st.stop()

voice_mode = "auto"

# 2. 匹配状态展示
scenes = _build_ready_scenes(script_records, caches, voice_mode)
ready_count = sum(1 for s in scenes if s["ready"])
total_duration = sum(s["duration"] for s in scenes)

m1, m2, m3, m4 = st.columns(4)
m1.metric("表格总分镜数", f"{len(scenes)} 镜")
m2.metric("素材完全就绪", f"{ready_count} / {len(scenes)} 镜")
m3.metric("预计成片总时长", f"{total_duration:.1f} 秒")
m4.metric("缺失 / 异常分镜", f"{len(scenes) - ready_count} 镜")

if ready_count < len(scenes):
    st.error("存在未就绪或缓存与表格不匹配的分镜。请按下方逐镜提示回到对应页面补齐后再合成。")
else:
    st.success("所有分镜的 Google 表格字段、图文素材、画框视频、配音和背景音已全部核对通过。")

# 读取下方导出参数状态，使上方逐镜全图层预览实时同步输出比例与字幕开关
_cur_res = st.session_state.get("p4_res_choice", "1920x1080 (16:9 横屏)")
_preview_target_size = (
    (1920, 1080) if "1920x1080" in _cur_res else ((1080, 1920) if "1080x1920" in _cur_res else (1280, 720))
)
_preview_show_sub = bool(st.session_state.get("p4_enable_subtitles", True))

st.subheader("2. 逐镜全图层合成预览（实时读取全局自定义配置）")
st.caption("已将底层背景 + 左侧画框视频 + 顶层人物 + 标题/图表/卡片 + 底部字幕按顶部【全局自定义配置区】参数实时叠加显示；调整顶部参数后刷新即可看效果。")

cols_per_row = 2
for row_start in range(0, len(scenes), cols_per_row):
    row_cols = st.columns(cols_per_row)
    for col_offset, sc in enumerate(scenes[row_start : row_start + cols_per_row]):
        with row_cols[col_offset]:
            status_badge = "✅ 就绪" if sc["ready"] else "❌ 缺失/异常"
            st.markdown(f"**镜头 {sc['seq']}** · {sc['segment_title'] or '未命名片段'}（{status_badge}）")
            composed_preview, chart_layers = compose_scene_preview(
                sc,
                target_size=_preview_target_size,
                show_subtitles=_preview_show_sub,
                preview_max_w=720,
            )
            st.image(composed_preview, width="stretch")
            st.caption(
                f"背景：{sc.get('bg_kind_display', sc['bg_media_kind'])} ｜ 图表：{sc['chart_kind']}(图层{chart_layers}) ｜ "
                f"画框：{sc['frame_kind']} ｜ 人物：{sc['char_kind']} ｜ "
                f"配音：{sc['voice_kind']} ｜ 背景音：{sc['sfx_kind']} ｜ 时长：{sc['duration']:.2f}s"
            )
            if sc["voice_text"]:
                st.caption(f"字幕：{sc['voice_text'][:42]}{'…' if len(sc['voice_text']) > 42 else ''}")
            if not sc["ready"]:
                for p in sc["problems"]:
                    st.warning(p)

st.divider()

# 3. 合成参数与全局背景音乐
st.subheader("3. 导出参数与全局音频配置")
c1, c2, c3, c4 = st.columns(4)
with c1:
    res_choice = st.selectbox(
        "输出分辨率",
        ["1920x1080 (16:9 横屏)", "1080x1920 (9:16 竖屏)", "1280x720 (720P 极速)"],
        key="p4_res_choice",
    )
    target_size = (1920, 1080) if "1920x1080" in res_choice else ((1080, 1920) if "1080x1920" in res_choice else (1280, 720))
with c2:
    enable_ken_burns = st.checkbox("背景微幅推近运镜", value=DEFAULT_KEN_BURNS)
with c3:
    enable_subtitles = st.checkbox("烧录底部中文字幕", value=True, key="p4_enable_subtitles")
with c4:
    sfx_volume = st.slider("表格背景音/动效音量", 0.0, 1.0, DEFAULT_SFX_VOLUME, 0.05)

bgm_c1, bgm_c2 = st.columns([2, 1])
with bgm_c1:
    bgm_file = st.file_uploader("可选：上传全局背景音乐 BGM（MP3 / WAV）", type=["mp3", "wav", "m4a"])
with bgm_c2:
    bgm_volume = st.slider("BGM / 实拍视频原声音量", 0.0, 0.5, DEFAULT_BGM_VOLUME, 0.02)

# 4. 开始一键合成视频
all_ready = ready_count == len(scenes) and len(scenes) > 0

if _store.get("last_render_error"):
    st.error(_store["last_render_error"])

if st.button("🚀 一键合成完整视频成片", type="primary", disabled=not all_ready, width="stretch"):
    _store["last_render_error"] = None
    progress_bar = st.progress(0.0)
    status_box = st.empty()
    bgm_bytes = bgm_file.getvalue() if bgm_file else None
    try:
        gc.collect()
        final_mp4_path = render_full_video(
            scenes=scenes,
            size=target_size,
            enable_ken_burns=enable_ken_burns,
            enable_subtitles=enable_subtitles,
            sfx_volume=sfx_volume,
            bgm_bytes=bgm_bytes,
            bgm_volume=bgm_volume,
            progress_bar=progress_bar,
            status_box=status_box,
        )
        old_mp4 = _store.get("final_rendered_mp4")
        old_preview = _store.get("final_rendered_preview")
        _store["final_rendered_mp4"] = final_mp4_path
        _store["final_rendered_preview"] = st.session_state.get("_p4_last_render_preview") or final_mp4_path
        _store["last_render_error"] = None
        for stale_path in {old_mp4, old_preview}:
            if (
                isinstance(stale_path, str)
                and stale_path not in {final_mp4_path, _store["final_rendered_preview"]}
                and os.path.exists(stale_path)
            ):
                try:
                    os.remove(stale_path)
                except OSError:
                    pass
        status_box.success("视频合成成功，高清母带与网页预览均已通过时长校验。")
    except Exception as e:
        err_msg = f"合成中断（已保留旧成片，未被损坏文件覆盖）：{e}"
        _store["last_render_error"] = err_msg
        status_box.error(err_msg)
```[cite: 3]

# 5. 成片预览与下载
final_video_path = _store.get("final_rendered_mp4")
preview_video_path = _store.get("final_rendered_preview") or final_video_path
if isinstance(final_video_path, str) and os.path.isfile(final_video_path) and os.path.getsize(final_video_path) > 1024:
    st.divider()
    st.subheader("4. 最终成片预览与下载")
    preview_target = preview_video_path if isinstance(preview_video_path, str) and os.path.isfile(preview_video_path) else final_video_path
    st.caption("下方播放器使用低分辨率轻量预览（节省浏览器内存）；下载按钮导出原始高清成片。")
    st.video(preview_target)
    with open(final_video_path, "rb") as f_mp4:
        st.download_button(
            label="📥 下载最终高清 MP4 视频成片",
            data=f_mp4,
            file_name=f"AutoVideo_Final_{int(time.time())}.mp4",
            mime="video/mp4",
            type="primary",
            width="stretch",
        )
