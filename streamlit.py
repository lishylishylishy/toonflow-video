from io import BytesIO
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
def _patch_canvas_bg():
    import streamlit.elements.image as st_image
    if getattr(st_image, "_canvas_bg_patched", False):
        return
    def _compat_image_to_url(image, width=-1, clamp=True, channels="RGB", output_format="PNG", image_id=""):
        try:
            from streamlit.elements.lib.image_utils import image_to_url as _fn
            from streamlit.elements.lib.layout_utils import LayoutConfig
            w_val = width if isinstance(width, int) and width > 0 else "content"
            return _fn(image, LayoutConfig(width=w_val), clamp, channels, output_format, image_id)
        except Exception:
            pass
        try:
            from streamlit.elements.lib.image_utils import image_to_url as _fn
            return _fn(image, width, clamp, channels, output_format, image_id)
        except Exception:
            pass
        from streamlit.runtime import get_instance
        buf = BytesIO()
        raw = image
        if isinstance(image, Image.Image):
            image.save(buf, format="PNG")
            raw = buf.getvalue()
        return get_instance().media_file_mgr.add(raw, "image/png", str(image_id or "canvas_bg"))
    st_image.image_to_url = _compat_image_to_url
    st_image._canvas_bg_patched = True
try:
    _patch_canvas_bg()
    from streamlit_drawable_canvas import st_canvas
    HAS_CANVAS = True
except Exception:
    HAS_CANVAS = False
    
import streamlit as st
st.set_page_config(
    page_title="Auto Video Studio",
    page_icon="🎬",
    layout="wide",
    initial_sidebar_state="expanded",
)
@st.cache_resource
def get_global_store() -> dict:
    return {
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
    }
_store = get_global_store()
_store.setdefault("scene_cache_meta", {})
_store.setdefault("frame_video_cache", {})
_store.setdefault("frame_video_mode_map", {})
_SHARED_PAGE_CACHE_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "frame_video_cache", "frame_video_mode_map",
    "scene_cache_meta", "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)
for _key in _SHARED_PAGE_CACHE_KEYS:
    _state_value = st.session_state.get(_key)
    _store_value = _store.get(_key)
    if isinstance(_state_value, dict):
        _store[_key] = _state_value
    elif isinstance(_store_value, dict):
        st.session_state[_key] = _store_value
if isinstance(st.session_state.get("script_data"), list) and st.session_state.get("script_data"):
    _store["script_data"] = st.session_state["script_data"]
elif _store.get("script_data"):
    st.session_state["script_data"] = _store["script_data"]
import json
import base64
import hashlib
import os
import re
import subprocess
import tempfile
import time
import gspread
from google.oauth2.service_account import Credentials
import requests
from urllib.parse import quote, unquote

# ==============================================================================
# ⚙️ 【全局画面配置区】（与 Render 页参数一一对应）
# ==============================================================================
FONT_FILE_TITLE = "SUPERheavy.ttf"
FONT_FILE_BODY = "heavyPOP.ttf"
CHARACTER_DIR = os.path.join("assets", "characters")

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

TITLE_SHADOW_ENABLE = True
TITLE_SHADOW_OFFSET_X = 2
TITLE_SHADOW_OFFSET_Y = 3
TITLE_SHADOW_COLOR = (0, 0, 0)
TITLE_SHADOW_ALPHA = 180
TITLE_AUTO_WRAP = True
TITLE_MAX_WIDTH_RATIO = 0.75
BUBBLE_TITLE_MAX_WIDTH_RATIO = 0.7

CHAR_HEIGHT_RATIO = 0.88
CHAR_MARGIN_X_RATIO = 0.04

CHART_AVOID_CHAR_ENABLE = True
CHART_AVOID_CHAR_RATIO = 0.20

# ==============================================================================
# ⚙️ 【原有全局配置区】
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit?usp=sharing"
SHEET_EMBED_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/htmlview"
TAB_NAME_MOTION = "motion-Script"
TAB_NAME_PROMPT = "prompt"

GCP_SERVICE_ACCOUNT_SECRET_KEYS = ("GCP_SA_KEY", "gcp_sa_key")
GEMINI_API_KEY_SECRET_KEYS = ("GEMINI_API_KEY", "gemini_api_key", "GOOGLE_API_KEY")
MODELSCOPE_API_KEY_SECRET_KEYS = ("MODELSCOPE_API_KEY", "MODELSCOPE_TOKEN", "modelscope_api_key", "MODELSCOPE_KEY")
PIXABAY_API_KEY_SECRET_KEYS = ("PIXABAY_API_KEY", "PIXABAY_KEY", "PEXELS_API_KEY", "PX_API_KEY")
GOOGLE_API_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

MEDIA_CACHE_DRIVE_FOLDER_ID = "1Wszmy_52gVEFbLPF55o8aTBs2jJ6v0P4"
DRIVE_BRIDGE_URL = "https://script.google.com/macros/s/AKfycbxBqwLwcb6ibOYQQbZws2IQDDnk-tIArWCn0rLBTByiWdwUvsS5wskXh9LgEzFO65hNag/exec"
DRIVE_BRIDGE_TOKEN_SECRET_KEYS = ("STREAMLIT_DRIVE_TOKEN", "streamlit_drive_token")
DRIVE_BRIDGE_MAX_FILE_BYTES = 30 * 1024 * 1024
MEDIA_CACHE_DIR = os.path.join(os.getcwd(), "media_cache")
MOTION_HEADERS = [
    "序号", "片段", "片段时长", "背景提示词", "图表类型", "图表数据",
    "出场人物", "人物位置", "标题文字", "配音人物", "配音语气", "配音文字", "背景音",
]
RECOMMENDED_MODELS = {
    "gemini-3.5-flash-lite": "⚡ gemini-3.5-flash-lite (推荐！)",
    "gemini-3.1-flash-lite": "⚡ gemini-3.1-flash-lite (额度大！)",
    "gemini-3.8-flash": "🧠 gemini-3.8-flash (最新性能王！)",
}
MODELSCOPE_IMG_MODELS = {
    "Tongyi-MAI/Z-Image-Turbo": "⚡ Z-Image-Turbo（魔搭 · 极速出图）",
    "Qwen/Qwen-Image-2512": "🎨 Qwen-Image-2512（魔搭 · 高清精绘）",
    "black-forest-labs/FLUX.1-dev": "✨ FLUX.1-dev（魔搭 · 质感插画）",
}
FRAME_MODE_LABELS = {
    "none": "无",
    "self": "本镜独立画框视频",
    "continue": "延续上一镜画框视频",
}

def get_secret_multi(keys: list[str], default=""):
    for k in keys:
        try:
            if k in st.secrets and st.secrets[k]:
                return str(st.secrets[k]).strip()
        except Exception:
            pass
        if os.getenv(k):
            return os.getenv(k).strip()
    return default
def find_chinese_font_path() -> str | None:
    for root_dir in ["assets", "."]:
        if not os.path.exists(root_dir):
            continue
        for dirpath, _, filenames in os.walk(root_dir):
            for fname in sorted(filenames):
                if fname.lower().endswith((".ttf", ".otf", ".ttc")):
                    return os.path.join(dirpath, fname)
    return None
def get_chinese_font(size: int, is_title: bool = False):
    font_path = find_chinese_font_path()
    if font_path:
        try:
            target = FONT_FILE_TITLE if is_title else FONT_FILE_BODY
            for root_dir in ["assets", "."]:
                if not os.path.exists(root_dir):
                    continue
                for dirpath, _, filenames in os.walk(root_dir):
                    for fname in filenames:
                        if fname.lower() == target.lower():
                            return ImageFont.truetype(os.path.join(dirpath, fname), size=size)
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default(size=size)
def scan_available_characters() -> tuple[list[str], str]:
    if not os.path.exists(CHARACTER_DIR):
        return [], "暂无预设人物图片（请留空出场人物字段）"
    available_items = []
    for char_name in sorted(os.listdir(CHARACTER_DIR)):
        char_path = os.path.join(CHARACTER_DIR, char_name)
        if not os.path.isdir(char_path):
            continue
        for fname in sorted(os.listdir(char_path)):
            if fname.lower().endswith((".gif", ".png", ".webp")):
                expr_name = os.path.splitext(fname)[0]
                available_items.append(f"{char_name}-{expr_name}")
    if not available_items:
        return [], "暂无预设人物图片（请留空出场人物字段）"
    return available_items, "、".join(available_items)
def get_gcp_credentials():
    gcp_key_str = get_secret_multi(GCP_SERVICE_ACCOUNT_SECRET_KEYS)
    if not gcp_key_str:
        raise RuntimeError("未配置 GCP_SA_KEY")
    creds_info = json.loads(gcp_key_str) if isinstance(gcp_key_str, str) else dict(gcp_key_str)
    return Credentials.from_service_account_info(creds_info, scopes=GOOGLE_API_SCOPES)
def get_gspread_client():
    return gspread.authorize(get_gcp_credentials())
def safe_get_sheet_records(ws):
    all_values = ws.get_all_values()
    if not all_values or len(all_values) < 2:
        return []
    headers = [h.strip() for h in all_values[0]]
    records = []
    for row in all_values[1:]:
        if not any(cell.strip() for cell in row):
            continue
        item = {}
        for idx, h in enumerate(headers):
            if h and h not in item:
                item[h] = row[idx] if idx < len(row) else ""
        records.append(item)
    return records
@st.cache_data(ttl=60)
def fetch_prompts_from_sheet():
    try:
        gc = get_gspread_client()
        sh = gc.open_by_url(SHEET_EDIT_URL)
        ws_prompt = sh.worksheet(TAB_NAME_PROMPT)
        records = ws_prompt.get_all_values()
        prompts = {}
        for row in records:
            if len(row) >= 2 and row[0].strip():
                prompts[row[0].strip()] = row[1].strip()
        return prompts if prompts else {"默认": "请在 prompt 表格中添加数据。"}
    except Exception as e:
        return {"读取错误": f"读取 prompt 表格失败: {e}"}
def fetch_motion_records_uncached():
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    ws = sh.worksheet(TAB_NAME_MOTION)
    return safe_get_sheet_records(ws)
@st.cache_data(ttl=10, show_spinner=False)
def fetch_motion_records(_force_refresh_token: int = 0):
    return fetch_motion_records_uncached()
def normalize_scene_seq(value) -> str:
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
def update_motion_row_by_seq(seq: str, fields: dict) -> int:
    target_seq = normalize_scene_seq(seq)
    if not target_seq:
        raise ValueError("当前镜头缺少有效的“序号”，无法定位 Google 表格行。")
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    ws = sh.worksheet(TAB_NAME_MOTION)
    all_values = ws.get_all_values()
    if not all_values:
        raise RuntimeError("motion-Script 工作表为空，找不到表头。")
    headers = [str(h).strip() for h in all_values[0]]
    if "序号" not in headers:
        raise RuntimeError("motion-Script 表格中找不到“序号”列。")
    seq_col = headers.index("序号")
    matched_rows = []
    for sheet_row_no, row_values in enumerate(all_values[1:], start=2):
        current_seq = row_values[seq_col] if seq_col < len(row_values) else ""
        if normalize_scene_seq(current_seq) == target_seq:
            matched_rows.append((sheet_row_no, row_values))
    if not matched_rows:
        raise RuntimeError(f"Google 表格中找不到序号为 {target_seq} 的镜头。")
    if len(matched_rows) > 1:
        raise RuntimeError(f"Google 表格中存在多个序号为 {target_seq} 的镜头。请先确保“序号”唯一。")
    sheet_row_no, _old_values = matched_rows[0]
    def _column_letter(n: int) -> str:
        result = ""
        while n:
            n, rem = divmod(n - 1, 26)
            result = chr(65 + rem) + result
        return result
    update_cells = []
    for field_name, field_value in fields.items():
        if field_name == "序号":
            continue
        if field_name not in headers:
            raise RuntimeError(f"Google 表格缺少列：{field_name}")
        col_letter = _column_letter(headers.index(field_name) + 1)
        update_cells.append({
            "range": f"{col_letter}{sheet_row_no}",
            "values": [["" if field_value is None else str(field_value)]],
        })
    ws.batch_update(update_cells, value_input_option="RAW")
    fetch_motion_records.clear()
    return sheet_row_no
# ==============================================================================
# 🤖 【第一阶段：Gemini 解析草稿写入 Google 表格】
# ==============================================================================
def call_gemini_json(prompt_text, model_name):
    gemini_key = get_secret_multi(GEMINI_API_KEY_SECRET_KEYS)
    if not gemini_key:
        raise RuntimeError("未配置 GEMINI_API_KEY")
    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {"response_mime_type": "application/json"},
    }
    candidate_models = [model_name] + [m for m in RECOMMENDED_MODELS.keys() if m != model_name]
    res = None
    for current_model in candidate_models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{current_model}:generateContent?key={gemini_key}"
        for attempt in range(3):
            res = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=90)
            if res.status_code == 200:
                break
            if res.status_code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"模型 [{current_model}] 请求失败 ({res.status_code}): {res.text}")
        if res is not None and res.status_code == 200:
            break
    if res is None or res.status_code != 200:
        raise RuntimeError("模型无响应")
    text_content = res.json()["candidates"][0]["content"]["parts"][0]["text"]
    start_idx, end_idx = text_content.find("{"), text_content.rfind("}")
    if start_idx == -1:
        start_idx = text_content.find("[")
    if end_idx == -1 or text_content.rfind("]") > end_idx:
        end_idx = text_content.rfind("]")
    clean_json = text_content[start_idx : end_idx + 1] if start_idx != -1 and end_idx != -1 else text_content
    return json.loads(clean_json)
def process_and_append_motion(raw_text, selected_prompt, model_name):
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    st.toast("⏳ 正在请求 AI 拆解 Motion 分镜...")
    _, char_prompt_str = scan_available_characters()
    injected_prompt = selected_prompt.replace("{AVAILABLE_CHARACTERS}", char_prompt_str)
    final_prompt = f"{injected_prompt}\n\n【草稿文案内容】：\n{raw_text}"
    result_data = call_gemini_json(final_prompt, model_name)
    motion_new = (
        result_data.get("motion_script")
        or result_data.get("motion-Script")
        or result_data.get("script")
        or []
    )
    if not motion_new:
        raise RuntimeError("AI 未返回有效的分镜列表，请检查 Prompt 格式。")
    try:
        ws_motion = sh.worksheet(TAB_NAME_MOTION)
        raw_first_row = ws_motion.row_values(1)
        sheet_headers = [str(h).strip() for h in raw_first_row]
        if not any(sheet_headers):
            sheet_headers = list(MOTION_HEADERS)
            ws_motion.append_row(sheet_headers)
    except Exception:
        ws_motion = sh.add_worksheet(title=TAB_NAME_MOTION, rows="100", cols="20")
        sheet_headers = list(MOTION_HEADERS)
        ws_motion.append_row(sheet_headers)

    rows_to_add = []
    for item in motion_new:
        if not isinstance(item, dict):
            continue
        norm_item = {str(k).strip(): v for k, v in item.items()}
        row_values = [
            "" if not col or norm_item.get(col) is None else str(norm_item.get(col, ""))
            for col in sheet_headers
        ]
        rows_to_add.append(row_values)

    if rows_to_add:
        ws_motion.append_rows(rows_to_add, value_input_option="RAW")
    fetch_motion_records.clear()
# ==============================================================================
# 🎥 【Pexels 视频检索 & 魔搭生图 & 三层画面合成引擎】
# ==============================================================================
def extract_first_frame_ffmpeg(video_bytes: bytes) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp_vid:
        tmp_vid.write(video_bytes)
        vid_path = tmp_vid.name
    img_path = vid_path + ".jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", vid_path, "-vframes", "1", "-q:v", "2", img_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
        with open(img_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(vid_path):
            os.remove(vid_path)
        if os.path.exists(img_path):
            os.remove(img_path)
def fetch_pexels_video(query: str, api_key: str, orientation: str = "landscape", pick_offset: int = 0) -> tuple[bytes, bytes]:
    clean_query = re.sub(r"^px\s*[:：]\s*", "", query.strip(), flags=re.IGNORECASE)
    url = "https://pixabay.com/api/videos/"
    params = {"key": api_key, "q": clean_query, "video_type": "all", "safesearch": "true", "per_page": 10}
    resp = requests.get(url, params=params, timeout=25)
    if resp.status_code != 200:
        raise RuntimeError(f"Pixabay 接口报错 ({resp.status_code}): {resp.text}")
    hits = resp.json().get("hits", [])
    if not hits:
        raise RuntimeError(f"Pixabay 未检索到关键词 '{clean_query}' 的相关视频。")
    chosen_video = hits[pick_offset % len(hits)]
    videos_dict = chosen_video.get("videos", {})
    download_url = ""
    for quality in ("medium", "large", "small"):
        if videos_dict.get(quality, {}).get("url"):
            download_url = videos_dict[quality]["url"]
            break
    if not download_url:
        raise RuntimeError("所选 Pixabay 条目无可用 MP4 链接")
    vid_resp = requests.get(download_url, timeout=45)
    if vid_resp.status_code != 200:
        raise RuntimeError("Pixabay 视频文件下载失败")
    mp4_bytes = vid_resp.content
    try:
        frame_bytes = extract_first_frame_ffmpeg(mp4_bytes)
    except Exception:
        frame_bytes = b""
    return mp4_bytes, frame_bytes
def call_modelscope_image(prompt: str, model_id: str, api_key: str, size_str: str = "1280x720") -> bytes:
    url = "https://api-inference.modelscope.cn/v1/images/generations"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "X-ModelScope-Async-Mode": "true"}
    payload = {"model": model_id, "prompt": prompt, "size": size_str}
    resp = requests.post(url, headers=headers, json=payload, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"魔搭接口报错 ({resp.status_code}): {resp.text}")
    data = resp.json()
    if "images" in data and data["images"]:
        img_url = data["images"][0]["url"]
        return requests.get(img_url, timeout=30).content
    task_id = data.get("task_id")
    if not task_id:
        raise RuntimeError(f"未获取到任务 ID: {data}")
    task_url = f"https://api-inference.modelscope.cn/v1/tasks/{task_id}"
    poll_headers = {"Authorization": f"Bearer {api_key}", "X-ModelScope-Task-Type": "image_generation"}
    for _ in range(30):
        time.sleep(2)
        t_resp = requests.get(task_url, headers=poll_headers, timeout=20)
        t_data = t_resp.json()
        status = t_data.get("task_status")
        if status == "SUCCEED":
            img_url = t_data["output_images"][0]
            return requests.get(img_url, timeout=30).content
        elif status == "FAILED":
            raise RuntimeError(f"魔搭生图任务失败: {t_data}")
    raise RuntimeError("魔搭生图超时（超过 60 秒）")
def create_dark_grid_bg(width: int, height: int) -> Image.Image:
    img = Image.new("RGB", (width, height), color=(15, 20, 28))
    draw = ImageDraw.Draw(img)
    step = 60
    for x in range(0, width, step):
        draw.line([(x, 0), (x, height)], fill=(26, 34, 46), width=1)
    for y in range(0, height, step):
        draw.line([(0, y), (width, y)], fill=(26, 34, 46), width=1)
    return img

def _wrap_title_text(text: str, font, max_width: int) -> list[str]:
    if not text or max_width <= 0:
        return [text]
    lines = []
    current_line = ""
    current_width = 0
    i = 0
    while i < len(text):
        if text[i] == '[':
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

def draw_chart_layer(canvas: Image.Image, chart_type: str, chart_data: str, char_pos: str):
    if not chart_type or chart_type == "none" or not chart_data.strip():
        return
    w, h = canvas.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_md = get_chinese_font(int(h * BUBBLE_FONT_RATIO))
    font_sm = get_chinese_font(int(h * CARD_FONT_RATIO))
    font_xs = get_chinese_font(int(h * TIMELINE_DESC_RATIO))

    if CHART_AVOID_CHAR_ENABLE and char_pos == "left":
        area_left = int(w * CHART_AVOID_CHAR_RATIO)
    else:
        area_left = int(w * 0.07)
    if CHART_AVOID_CHAR_ENABLE and char_pos == "right":
        area_right = int(w * (1.0 - CHART_AVOID_CHAR_RATIO))
    else:
        area_right = int(w * 0.93)
    area_w = area_right - area_left

    if chart_type == "bubble":
        text = chart_data.strip()
        center_x = (area_left + area_right) // 2
        text_w = font_md.getbbox(text)[2] - font_md.getbbox(text)[0]
        bw = max(int(w * 0.16), text_w + 60)
        bh = int(h * 0.085)
        bx = center_x - bw // 2
        by = int(h * 0.54)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=(*COLOR_THEME_ACCENT, 240))
        draw.text((bx + 30, by + int(bh * 0.24)), text, fill=(*COLOR_TITLE_MAIN, 255), font=font_md)
        canvas.alpha_composite(overlay)
        return
    if chart_type == "timeline":
        items = [seg.split(":", 1) for seg in chart_data.split("|") if ":" in seg]
        if not items:
            return
        cy = int(h * 0.56)
        draw.line([(area_left + 40, cy), (area_right - 40, cy)], fill=(*COLOR_THEME_PRIMARY, 230), width=6)
        count = len(items)
        step = (area_w - 120) // max(1, count - 1) if count > 1 else 0
        for i, (t_node, desc) in enumerate(items):
            px = area_left + 60 + (i * step if count > 1 else (area_w - 120) // 2)
            draw.ellipse([px - 14, cy - 14, px + 14, cy + 14], fill=(*COLOR_THEME_ACCENT, 255), outline=(255, 255, 255, 255), width=3)
            draw.text((px - 55, cy - int(h * 0.08)), t_node.strip(), fill=(*COLOR_TITLE_HIGHLIGHT, 255), font=font_sm)
            card_w = min(230, int(area_w / count) - 16)
            draw.rounded_rectangle(
                [px - card_w // 2, cy + 28, px + card_w // 2, cy + 105],
                radius=10, fill=(18, 25, 38, 205), outline=(*COLOR_THEME_ACCENT, 180), width=2,
            )
            draw.text((px - card_w // 2 + 12, cy + 48), desc.strip()[:10], fill=(241, 245, 249, 255), font=font_xs)
        canvas.alpha_composite(overlay)
        return
    if chart_type == "card":
        cards = [seg.split(":", 1) for seg in chart_data.split("|") if ":" in seg]
        if not cards:
            return
        count = len(cards)
        gap = 24
        card_w = (area_w - gap * (count - 1)) // count
        card_top = int(h * 0.34)
        card_bottom = int(h * 0.80)
        for i, (c_title, c_body) in enumerate(cards):
            cx1 = area_left + i * (card_w + gap)
            cx2 = cx1 + card_w
            accent = (*COLOR_THEME_ACCENT, 235) if i == count - 1 else (*COLOR_THEME_PRIMARY, 235)
            draw.rounded_rectangle([cx1, card_top, cx2, card_bottom], radius=16, fill=(15, 20, 30, 195), outline=accent, width=3)
            draw.rounded_rectangle([cx1, card_top, cx2, card_top + 68], radius=16, fill=accent)
            draw.text((cx1 + 20, card_top + 16), c_title.strip(), fill=(255, 255, 255, 255), font=font_sm)
            body_str = c_body.strip()
            line_len = max(6, (card_w - 40) // int(h * 0.028))
            wrapped = [body_str[j : j + line_len] for j in range(0, len(body_str), line_len)]
            ty = card_top + 100
            for w_line in wrapped[:5]:
                draw.text((cx1 + 20, ty), w_line, fill=(235, 240, 248, 255), font=font_sm)
                ty += int(h * 0.05)
        canvas.alpha_composite(overlay)
        return
    pairs = []
    for seg in chart_data.split(","):
        if "=" in seg:
            k, v = seg.split("=", 1)
            num_match = re.search(r"[-+]?\d*\.?\d+", v)
            if num_match:
                pairs.append((k.strip(), float(num_match.group()), v.strip()))
    if not pairs:
        return
    area_top = int(h * 0.34)
    area_bottom = int(h * 0.80)
    area_h = area_bottom - area_top
    draw.line([(area_left, area_bottom), (area_right, area_bottom)], fill=(120, 135, 155, 220), width=3)
    max_val = max(p[1] for p in pairs) or 1.0
    if chart_type == "bar":
        count = len(pairs)
        bar_w = min(110, int(area_w / (count * 1.8)))
        gap = (area_w - bar_w * count) // (count + 1)
        for i, (label, val, raw_v) in enumerate(pairs):
            bx = area_left + gap + i * (bar_w + gap)
            bh = int((val / max_val) * (area_h * 0.85))
            by = area_bottom - bh
            color = (*COLOR_THEME_ACCENT, 240) if i == count - 1 else (*COLOR_THEME_PRIMARY, 240)
            draw.rounded_rectangle([bx, by, bx + bar_w, area_bottom], radius=8, fill=color)
            draw.text((bx, by - int(h * 0.045)), raw_v, fill=(255, 255, 255, 255), font=font_sm)
            draw.text((bx, area_bottom + 14), label, fill=(200, 210, 225, 255), font=font_sm)
    elif chart_type == "line":
        pts = []
        count = len(pairs)
        step_x = area_w // max(1, count - 1) if count > 1 else area_w // 2
        for i, (label, val, raw_v) in enumerate(pairs):
            px = area_left + (i * step_x if count > 1 else area_w // 2)
            py = area_bottom - int((val / max_val) * (area_h * 0.82)) - 15
            pts.append((px, py, label, raw_v))
        for i in range(len(pts) - 1):
            line_col = (*COLOR_THEME_PRIMARY, 255) if i == 0 else (*COLOR_THEME_ACCENT, 255)
            draw.line([(pts[i][0], pts[i][1]), (pts[i + 1][0], pts[i + 1][1])], fill=line_col, width=7)
        for i, (px, py, label, raw_v) in enumerate(pts):
            dot_col = (*COLOR_THEME_ACCENT, 255) if i > 0 else (*COLOR_THEME_PRIMARY, 255)
            draw.ellipse([px - 9, py - 9, px + 9, py + 9], fill=dot_col)
            draw.text((px - 30, py - int(h * 0.048)), raw_v, fill=(255, 255, 255, 255), font=font_sm)
            draw.text((px - 35, area_bottom + 14), label, fill=(200, 210, 225, 255), font=font_sm)
    canvas.alpha_composite(overlay)

def compose_motion_frame(row: dict, bg_bytes: bytes | None, size=(1280, 720)) -> bytes:
    w, h = size
    if bg_bytes:
        bg_img = Image.open(BytesIO(bg_bytes)).convert("RGB").resize((w, h))
        bg_img = ImageEnhance.Brightness(bg_img).enhance(0.55)
    else:
        bg_img = create_dark_grid_bg(w, h)
    canvas = bg_img.convert("RGBA")
    char_pos = str(row.get("人物位置", "none")).strip().lower()
    draw_chart_layer(
        canvas,
        str(row.get("图表类型", "none")).strip().lower(),
        str(row.get("图表数据", "")).strip(),
        char_pos,
    )
    char_spec = str(row.get("出场人物", "")).strip()
    if char_spec and "-" in char_spec and char_pos in ("left", "right"):
        c_name, c_expr = char_spec.split("-", 1)
        for ext in (".gif", ".png", ".webp"):
            c_file = os.path.join(CHARACTER_DIR, c_name.strip(), f"{c_expr.strip()}{ext}")
            if os.path.exists(c_file):
                char_img = Image.open(c_file).convert("RGBA")
                target_h = int(h * CHAR_HEIGHT_RATIO)
                ratio = target_h / char_img.height
                target_w = int(char_img.width * ratio)
                char_img = char_img.resize((target_w, target_h))
                cx = int(w * CHAR_MARGIN_X_RATIO) if char_pos == "left" else (w - target_w - int(w * CHAR_MARGIN_X_RATIO))
                cy = h - target_h
                canvas.alpha_composite(char_img, dest=(cx, cy))
                break

    title_raw = str(row.get("标题文字", "")).strip()
    if title_raw:
        draw = ImageDraw.Draw(canvas)
        font_lg = get_chinese_font(int(h * TITLE_FONT_RATIO), is_title=True)
        font_sub = get_chinese_font(int(h * SUBTITLE_FONT_RATIO), is_title=False)
        parts = title_raw.split("|")
        main_title = parts[0]
        
        chart_type = str(row.get("图表类型", "none")).strip().lower()
        if chart_type == "bubble":
            max_title_w = int(w * BUBBLE_TITLE_MAX_WIDTH_RATIO)
        else:
            max_title_w = int(w * TITLE_MAX_WIDTH_RATIO)
        
        manual_lines = main_title.split("\n")
        title_lines = []
        for ml in manual_lines:
            if TITLE_AUTO_WRAP:
                title_lines.extend(_wrap_title_text(ml, font_lg, max_title_w))
            else:
                title_lines.append(ml)
        
        line_height = int(h * TITLE_FONT_RATIO * 1.2)
        total_title_h = line_height * len(title_lines)
        
        if chart_type == "bubble":
            center_x = int(w * 0.5)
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
                tb = draw.textbbox((0, 0), clean_t, font=font_lg)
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
                    draw.text(
                        (shadow_cur, shadow_y), clean_t,
                        fill=(*TITLE_SHADOW_COLOR, TITLE_SHADOW_ALPHA),
                        font=font_lg
                    )
                    shadow_cur += tw + 4
            
            for clean_t, col, tw in tokens:
                draw.text((cur_x, cur_y), clean_t, fill=col, font=font_lg)
                cur_x += tw + 4
        
        if len(parts) > 1 and parts[1].strip():
            sub_str = parts[1].strip()
            if chart_type == "bubble":
                sb = draw.textbbox((0, 0), sub_str, font=font_sub)
                sub_x = int(w * 0.5) - (sb[2] - sb[0]) // 2
                sub_y = ty + total_title_h + int(h * 0.03)
            else:
                sub_x = tx
                sub_y = ty + total_title_h + int(h * 0.02)
            
            if TITLE_SHADOW_ENABLE:
                draw.text(
                    (sub_x + TITLE_SHADOW_OFFSET_X, sub_y + TITLE_SHADOW_OFFSET_Y),
                    sub_str, fill=(*TITLE_SHADOW_COLOR, TITLE_SHADOW_ALPHA), font=font_sub
                )
            draw.text((sub_x, sub_y), sub_str, fill=COLOR_SUBTITLE, font=font_sub)

    out_buf = BytesIO()
    canvas.convert("RGB").save(out_buf, format="JPEG", quality=90)
    return out_buf.getvalue()
os.makedirs(MEDIA_CACHE_DIR, exist_ok=True)
def scene_seq_sort_key(value):
    seq = normalize_scene_seq(value)
    try:
        number = float(seq)
        return (0, number, seq)
    except (TypeError, ValueError):
        return (1, seq.casefold(), seq)
def _seq_token(seq: str) -> str:
    return quote(normalize_scene_seq(seq), safe="")
def _scene_asset_names(seq: str) -> tuple[str, str, str]:
    token = _seq_token(seq)
    return f"scene_{token}_bg.bin", f"scene_{token}_vid.mp4", f"scene_{token}_frame_vid.mp4"
def _scene_asset_path(name: str) -> str:
    return os.path.join(MEDIA_CACHE_DIR, name)
def _drive_bridge_request(action: str, **payload) -> dict:
    if not DRIVE_BRIDGE_URL:
        raise RuntimeError("未配置 DRIVE_BRIDGE_URL。")
    token = get_secret_multi(DRIVE_BRIDGE_TOKEN_SECRET_KEYS)
    if not token:
        raise RuntimeError("未配置 STREAMLIT_DRIVE_TOKEN。")
    request_body = {"token": token, "action": str(action).strip().lower()}
    request_body.update(payload)
    try:
        response = requests.post(
            DRIVE_BRIDGE_URL, json=request_body,
            headers={"Content-Type": "application/json"},
            timeout=240, allow_redirects=True,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        detail = ""
        if getattr(exc, "response", None) is not None:
            detail = (exc.response.text or "")[:1200]
        raise RuntimeError(f"Apps Script Drive 请求失败：{exc}" + (f"；返回内容：{detail}" if detail else "")) from exc
    try:
        result = response.json()
    except ValueError as exc:
        preview = (response.text or "")[:1200]
        raise RuntimeError(
            "Apps Script 没有返回 JSON。请确认 Web App 已部署为 Anyone、网址以 /exec 结尾。"
            f" HTTP {response.status_code}；响应：{preview}"
        ) from exc
    if not isinstance(result, dict) or not result.get("ok"):
        error_obj = result.get("error", {}) if isinstance(result, dict) else {}
        error_message = error_obj.get("message") if isinstance(error_obj, dict) else str(error_obj)
        error_name = error_obj.get("name") if isinstance(error_obj, dict) else ""
        raise RuntimeError(
            "Apps Script Drive 操作失败："
            + (f"{error_name}: " if error_name else "")
            + str(error_message or result)
        )
    return result
def _drive_list_cache_files(refresh: bool = False) -> dict:
    if not MEDIA_CACHE_DRIVE_FOLDER_ID:
        return {}
    if not refresh and st.session_state.get("_drive_cache_file_map_loaded"):
        return st.session_state.get("_drive_cache_file_map", {})
    result = _drive_bridge_request("list")
    file_map = {}
    for item in result.get("files", []):
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        normalized = dict(item)
        normalized["_duplicate_items"] = []
        previous = file_map.get(name)
        if previous is None:
            file_map[name] = normalized
        elif str(normalized.get("modifiedTime", "")) > str(previous.get("modifiedTime", "")):
            duplicates = list(previous.get("_duplicate_items", []))
            duplicates.append({k: v for k, v in previous.items() if k != "_duplicate_items"})
            normalized["_duplicate_items"] = duplicates
            file_map[name] = normalized
        else:
            previous.setdefault("_duplicate_items", []).append(
                {k: v for k, v in normalized.items() if k != "_duplicate_items"}
            )
    st.session_state["_drive_cache_file_map"] = file_map
    st.session_state["_drive_cache_file_map_loaded"] = True
    return file_map
def _drive_upload_blob(name: str, data: bytes, mime_type: str):
    if not MEDIA_CACHE_DRIVE_FOLDER_ID:
        return
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError(f"上传素材为空：{name}")
    if len(data) > DRIVE_BRIDGE_MAX_FILE_BYTES:
        raise ValueError(f"素材 {name} 大小为 {len(data) / (1024 * 1024):.1f} MiB，超过限制 30 MiB。")
    result = _drive_bridge_request(
        "upload", name=name, mimeType=mime_type,
        dataBase64=base64.b64encode(bytes(data)).decode("ascii"),
    )
    item = {
        "id": result.get("id", ""), "name": result.get("name", name),
        "mimeType": result.get("mimeType", mime_type), "size": result.get("size", len(data)),
        "modifiedTime": result.get("modifiedTime", ""), "_duplicate_items": [],
    }
    file_map = st.session_state.get("_drive_cache_file_map", {})
    file_map[name] = item
    st.session_state["_drive_cache_file_map"] = file_map
    st.session_state["_drive_cache_file_map_loaded"] = True
    if result.get("warning"):
        _cache_write_error(f"素材已上传，但清理旧副本时有警告（{name}）：{result['warning']}")
def _drive_delete_blob(name: str):
    if not MEDIA_CACHE_DRIVE_FOLDER_ID:
        return
    result = _drive_bridge_request("delete", name=name)
    file_map = st.session_state.get("_drive_cache_file_map", {})
    file_map.pop(name, None)
    st.session_state["_drive_cache_file_map"] = file_map
    st.session_state["_drive_cache_file_map_loaded"] = True
    return int(result.get("deletedCount", 0))
def _drive_download_blob(item: dict) -> bytes:
    file_id = str(item.get("id", "")).strip()
    if not file_id:
        raise ValueError(f"Drive 素材缺少文件 ID：{item.get('name', 'unknown')}")
    result = _drive_bridge_request("get", id=file_id)
    encoded = result.get("dataBase64", "")
    if not encoded:
        raise RuntimeError(f"Apps Script 返回的素材内容为空：{item.get('name', file_id)}")
    try:
        data = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise RuntimeError(f"Apps Script 返回的 Base64 素材数据损坏：{item.get('name', file_id)}") from exc
    if len(data) > DRIVE_BRIDGE_MAX_FILE_BYTES:
        raise RuntimeError(f"下载素材超过 30 MiB 限制：{item.get('name', file_id)}")
    return data
def _cache_write_error(message: str):
    st.session_state["_media_cache_error"] = str(message)
def _write_local_blob(name: str, data: bytes):
    path = _scene_asset_path(name)
    temp_path = path + ".tmp"
    with open(temp_path, "wb") as f:
        f.write(data)
    os.replace(temp_path, path)
def _write_seq_blob(seq: str, kind: str, data: bytes | None):
    bg_name, vid_name, frame_name = _scene_asset_names(seq)
    if kind == "bg":
        name = bg_name
    elif kind == "frame":
        name = frame_name
    else:
        name = vid_name
    if data:
        _write_local_blob(name, data)
        if kind == "bg":
            _drive_upload_blob(name, data, "application/octet-stream")
        else:
            _drive_upload_blob(name, data, "video/mp4")
    else:
        path = _scene_asset_path(name)
        if os.path.exists(path):
            os.remove(path)
        _drive_delete_blob(name)
def _delete_legacy_index_blob(prefix: str, idx: int):
    if prefix == "bg":
        name = f"bg_{idx}.bin"
    else:
        name = f"vid_{idx}.mp4"
    path = _scene_asset_path(name)
    if os.path.exists(path):
        os.remove(path)
    _drive_delete_blob(name)
def _current_scene_seq_for_idx(idx: int) -> str:
    item = st.session_state.get("scene_cache_meta", {}).get(int(idx), {})
    if isinstance(item, dict) and normalize_scene_seq(item.get("seq")):
        return normalize_scene_seq(item.get("seq"))
    records = st.session_state.get("script_data") or _store.get("script_data") or []
    if 0 <= int(idx) < len(records):
        return normalize_scene_seq(records[int(idx)].get("序号", ""))
    return ""
def _save_bg_disk(idx: int, data):
    seq = _current_scene_seq_for_idx(idx)
    if not seq:
        name = f"bg_{idx}.bin"
        path = _scene_asset_path(name)
        if data:
            _write_local_blob(name, data)
        elif os.path.exists(path):
            os.remove(path)
        return
    try:
        _write_seq_blob(seq, "bg", data)
        _delete_legacy_index_blob("bg", idx)
    except Exception as e:
        _cache_write_error(f"背景图片持久化失败（镜头 {seq}）：{e}")
def _save_vid_disk(idx: int, data):
    seq = _current_scene_seq_for_idx(idx)
    if not seq:
        name = f"vid_{idx}.mp4"
        path = _scene_asset_path(name)
        if data:
            _write_local_blob(name, data)
        elif os.path.exists(path):
            os.remove(path)
        return
    try:
        _write_seq_blob(seq, "vid", data)
        _delete_legacy_index_blob("vid", idx)
    except Exception as e:
        _cache_write_error(f"视频素材持久化失败（镜头 {seq}）：{e}")
def _save_frame_vid_disk(idx: int, data):
    seq = _current_scene_seq_for_idx(idx)
    if not seq:
        name = f"frame_{idx}.mp4"
        path = _scene_asset_path(name)
        if data:
            _write_local_blob(name, data)
        elif os.path.exists(path):
            os.remove(path)
        return
    try:
        _write_seq_blob(seq, "frame", data)
    except Exception as e:
        _cache_write_error(f"画框视频持久化失败（镜头 {seq}）：{e}")
def _save_scene_cache_meta_file():
    meta = st.session_state.setdefault("scene_cache_meta", {})
    name = "scene_cache_meta.json"
    path = _scene_asset_path(name)
    temp_path = path + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as mf:
            json.dump(meta, mf, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_path, path)
        if MEDIA_CACHE_DRIVE_FOLDER_ID:
            with open(path, "rb") as mf:
                _drive_upload_blob(name, mf.read(), "application/json")
    except Exception as e:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        _cache_write_error(f"镜头素材序号索引持久化失败：{e}")
def _load_saved_meta(file_map: dict) -> dict:
    saved = {}
    local_path = _scene_asset_path("scene_cache_meta.json")
    if os.path.isfile(local_path):
        try:
            with open(local_path, "r", encoding="utf-8") as mf:
                parsed = json.load(mf)
            if isinstance(parsed, dict):
                saved.update(parsed)
        except Exception:
            pass
    if MEDIA_CACHE_DRIVE_FOLDER_ID and "scene_cache_meta.json" in file_map:
        try:
            payload = _drive_download_blob(file_map["scene_cache_meta.json"])
            parsed = json.loads(payload.decode("utf-8"))
            if isinstance(parsed, dict):
                saved.update(parsed)
            _write_local_blob("scene_cache_meta.json", payload)
        except Exception as e:
            _cache_write_error(f"读取素材索引元数据失败：{e}")
    return {int(k): v for k, v in saved.items() if str(k).lstrip("-").isdigit() and isinstance(v, dict)}
def _read_seq_blob(seq: str, kind: str, file_map: dict) -> bytes | None:
    bg_name, vid_name, frame_name = _scene_asset_names(seq)
    if kind == "bg":
        name = bg_name
    elif kind == "frame":
        name = frame_name
    else:
        name = vid_name
    local_path = _scene_asset_path(name)
    if os.path.isfile(local_path):
        with open(local_path, "rb") as f:
            data = f.read()
        if data:
            return data
    if MEDIA_CACHE_DRIVE_FOLDER_ID and name in file_map:
        data = _drive_download_blob(file_map[name])
        _write_local_blob(name, data)
        return data
    return None
def _read_legacy_idx_blob(prefix: str, idx: int, file_map: dict) -> bytes | None:
    name = f"{prefix}_{idx}.bin" if prefix == "bg" else f"{prefix}_{idx}.mp4"
    local_path = _scene_asset_path(name)
    if os.path.isfile(local_path):
        with open(local_path, "rb") as f:
            data = f.read()
        if data:
            return data
    if MEDIA_CACHE_DRIVE_FOLDER_ID and name in file_map:
        return _drive_download_blob(file_map[name])
    return None
def _restore_scene_media_for_records(records: list[dict], allow_storage_restore: bool = True):
    active_rows = []
    active_seq_to_idx = {}
    for idx, row in enumerate(records):
        seq = normalize_scene_seq(row.get("序号", ""))
        if not seq:
            continue
        if seq in active_seq_to_idx:
            raise RuntimeError(f"Google 表格存在重复镜头序号 {seq}；请先保证“序号”唯一。")
        active_seq_to_idx[seq] = idx
        active_rows.append((idx, row, seq))
    signature = tuple(seq for _, _, seq in active_rows)
    if st.session_state.get("_media_cache_record_signature") == signature:
        if not allow_storage_restore or st.session_state.get("_media_cache_storage_signature") == signature:
            return
    for key in ("bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "frame_video_cache", "frame_video_mode_map", "scene_cache_meta"):
        st.session_state.setdefault(key, {})
    old_records = st.session_state.get("script_data")
    if not isinstance(old_records, list) or not old_records:
        old_records = _store.get("script_data") if isinstance(_store.get("script_data"), list) else []
    file_map = {}
    storage_restore_success = True
    if allow_storage_restore and MEDIA_CACHE_DRIVE_FOLDER_ID:
        try:
            file_map = _drive_list_cache_files(refresh=not st.session_state.get("_drive_cache_file_map_loaded", False))
        except Exception as e:
            storage_restore_success = False
            _cache_write_error(f"读取 Google Drive 素材目录失败：{e}")
    old_meta = dict(st.session_state.get("scene_cache_meta", {}))
    saved_meta = _load_saved_meta(file_map) if allow_storage_restore else {}
    for k, v in saved_meta.items():
        old_meta.setdefault(k, v)
    old_seq_by_idx = {}
    for key, item in old_meta.items():
        try:
            old_idx = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict) and normalize_scene_seq(item.get("seq")):
            old_seq_by_idx[old_idx] = normalize_scene_seq(item.get("seq"))
    for old_idx, old_row in enumerate(old_records):
        old_seq_by_idx.setdefault(old_idx, normalize_scene_seq(old_row.get("序号", "")))
    if not old_seq_by_idx:
        for old_idx in set(st.session_state["bg_raw_cache"]) | set(st.session_state["px_video_cache"]) | set(st.session_state["frame_video_cache"]):
            if isinstance(old_idx, int) and 0 <= old_idx < len(records):
                old_seq_by_idx[old_idx] = normalize_scene_seq(records[old_idx].get("序号", ""))
    def _remap_cache(cache: dict, keep_only_same_index: bool = False) -> dict:
        remapped = {}
        for old_key, value in list(cache.items()):
            try:
                old_idx = int(old_key)
            except (TypeError, ValueError):
                continue
            seq = old_seq_by_idx.get(old_idx, "")
            new_idx = active_seq_to_idx.get(seq)
            if new_idx is None or not value:
                continue
            if keep_only_same_index and new_idx != old_idx:
                continue
            remapped[new_idx] = value
        return remapped
    old_bg_cache = st.session_state["bg_raw_cache"]
    old_vid_cache = st.session_state["px_video_cache"]
    old_visual_cache = st.session_state["visual_cache"]
    old_offset_map = st.session_state["px_offset_map"]
    old_frame_vid_cache = st.session_state["frame_video_cache"]
    old_frame_mode_map = st.session_state["frame_video_mode_map"]
    for _key, _new_values in (
        ("bg_raw_cache", _remap_cache(old_bg_cache)),
        ("px_video_cache", _remap_cache(old_vid_cache)),
        ("visual_cache", _remap_cache(old_visual_cache)),
        ("px_offset_map", _remap_cache(old_offset_map)),
        ("frame_video_cache", _remap_cache(old_frame_vid_cache)),
        ("frame_video_mode_map", _remap_cache(old_frame_mode_map)),
    ):
        st.session_state[_key].clear()
        st.session_state[_key].update(_new_values)
    new_meta = {}
    for old_idx, item in old_meta.items():
        try:
            old_idx_int = int(old_idx)
        except (TypeError, ValueError):
            continue
        seq = old_seq_by_idx.get(old_idx_int, "")
        new_idx = active_seq_to_idx.get(seq)
        if new_idx is not None and isinstance(item, dict):
            new_meta[new_idx] = dict(item)
            new_meta[new_idx]["seq"] = seq
            if item.get("frame_mode") in FRAME_MODE_LABELS:
                st.session_state["frame_video_mode_map"].setdefault(new_idx, item["frame_mode"])
    st.session_state["scene_cache_meta"].clear()
    st.session_state["scene_cache_meta"].update(new_meta)
    if allow_storage_restore:
        for idx, row, seq in active_rows:
            meta_item = st.session_state["scene_cache_meta"].get(idx, {})
            if not st.session_state["bg_raw_cache"].get(idx):
                try:
                    data = _read_seq_blob(seq, "bg", file_map)
                    if data:
                        st.session_state["bg_raw_cache"][idx] = data
                except Exception as e:
                    storage_restore_success = False
                    _cache_write_error(f"恢复镜头 {seq} 背景图片失败：{e}")
            if not st.session_state["px_video_cache"].get(idx):
                try:
                    data = _read_seq_blob(seq, "vid", file_map)
                    if data:
                        st.session_state["px_video_cache"][idx] = data
                except Exception as e:
                    storage_restore_success = False
                    _cache_write_error(f"恢复镜头 {seq} 视频失败：{e}")
            if not st.session_state["frame_video_cache"].get(idx):
                try:
                    fdata = _read_seq_blob(seq, "frame", file_map)
                    if fdata:
                        st.session_state["frame_video_cache"][idx] = fdata
                        if st.session_state["frame_video_mode_map"].get(idx) not in ("self", "continue"):
                            st.session_state["frame_video_mode_map"][idx] = "self"
                except Exception as e:
                    storage_restore_success = False
                    _cache_write_error(f"恢复镜头 {seq} 画框视频失败：{e}")
            legacy_indices = [k for k, v in old_seq_by_idx.items() if v == seq]
            if not legacy_indices and idx < len(records):
                legacy_indices = [idx]
            for kind in ("bg", "vid"):
                cache_key = "bg_raw_cache" if kind == "bg" else "px_video_cache"
                if st.session_state[cache_key].get(idx):
                    continue
                for legacy_idx in legacy_indices:
                    try:
                        legacy_data = _read_legacy_idx_blob(kind, legacy_idx, file_map)
                        if legacy_data:
                            st.session_state[cache_key][idx] = legacy_data
                            _write_seq_blob(seq, kind, legacy_data)
                            _delete_legacy_index_blob(kind, legacy_idx)
                            break
                    except Exception as e:
                        storage_restore_success = False
                        _cache_write_error(f"迁移镜头 {seq} 的旧缓存失败：{e}")
            if (
                st.session_state["bg_raw_cache"].get(idx)
                or st.session_state["px_video_cache"].get(idx)
                or st.session_state["frame_video_cache"].get(idx)
                or st.session_state["frame_video_mode_map"].get(idx) in ("self", "continue")
            ):
                if idx not in st.session_state["scene_cache_meta"]:
                    st.session_state["scene_cache_meta"][idx] = {
                        "seq": seq, "bg_prompt": str(row.get("背景提示词", "") or "").strip(),
                        "source": "restored", "updated_at": time.time(),
                        "frame_mode": st.session_state["frame_video_mode_map"].get(idx, "none"),
                    }
                else:
                    st.session_state["scene_cache_meta"][idx]["seq"] = seq
                    if st.session_state["frame_video_mode_map"].get(idx):
                        st.session_state["scene_cache_meta"][idx]["frame_mode"] = st.session_state["frame_video_mode_map"][idx]
    st.session_state["_media_cache_record_signature"] = signature
    st.session_state["_disk_cache_loaded"] = True
    if allow_storage_restore:
        if storage_restore_success:
            st.session_state["_media_cache_storage_signature"] = signature
        _save_scene_cache_meta_file()
def _record_scene_cache_meta(idx: int, row: dict, bg_prompt: str | None = None, source: str = "page1"):
    raw_seq = normalize_scene_seq(row.get("序号", ""))
    if not raw_seq:
        raise ValueError("当前行缺少 Google 表格‘序号’，不能保存或覆盖素材。")
    prompt = str(bg_prompt if bg_prompt is not None else row.get("背景提示词", "") or "").strip()
    meta = st.session_state.setdefault("scene_cache_meta", {})
    prev = dict(meta.get(int(idx), {})) if isinstance(meta.get(int(idx)), dict) else {}
    frame_mode = st.session_state.get("frame_video_mode_map", {}).get(int(idx), prev.get("frame_mode", "none"))
    prev.update({
        "seq": raw_seq,
        "bg_prompt": prompt,
        "source": source,
        "frame_mode": frame_mode,
        "updated_at": time.time(),
    })
    meta[int(idx)] = prev
    _save_scene_cache_meta_file()
def _set_scene_frame_mode(idx: int, row: dict, mode: str):
    norm_mode = mode if mode in FRAME_MODE_LABELS else "none"
    st.session_state.setdefault("frame_video_mode_map", {})[int(idx)] = norm_mode
    raw_seq = normalize_scene_seq(row.get("序号", ""))
    if raw_seq:
        meta = st.session_state.setdefault("scene_cache_meta", {})
        prev = dict(meta.get(int(idx), {})) if isinstance(meta.get(int(idx)), dict) else {}
        prev.setdefault("seq", raw_seq)
        prev.setdefault("bg_prompt", str(row.get("背景提示词", "") or "").strip())
        prev.setdefault("source", "frame_video_only")
        prev["frame_mode"] = norm_mode
        prev["updated_at"] = time.time()
        meta[int(idx)] = prev
        _save_scene_cache_meta_file()
def _has_cache_entry(cache_idx: int) -> bool:
    bg_data = st.session_state.get("bg_raw_cache", {}).get(cache_idx)
    video_data = st.session_state.get("px_video_cache", {}).get(cache_idx)
    preview_data = st.session_state.get("visual_cache", {}).get(cache_idx)
    if bg_data or video_data or preview_data:
        return True
    meta = st.session_state.get("scene_cache_meta", {}).get(cache_idx, {})
    return isinstance(meta, dict) and meta.get("source") == "dark_grid"
def _find_cache_idx_for_seq(seq) -> int | None:
    target = normalize_scene_seq(seq)
    records = st.session_state.get("script_data", [])
    for idx, row in enumerate(records):
        if normalize_scene_seq(row.get("序号", "")) == target and _has_cache_entry(idx):
            return idx
    return None
def _allocate_cache_idx_for_scene(seq, row_idx: int) -> int:
    target = normalize_scene_seq(seq)
    records = st.session_state.get("script_data", [])
    if 0 <= int(row_idx) < len(records):
        actual = normalize_scene_seq(records[int(row_idx)].get("序号", ""))
        if actual == target:
            return int(row_idx)
    for idx, row in enumerate(records):
        if normalize_scene_seq(row.get("序号", "")) == target:
            return idx
    raise ValueError(f"当前 Google 表格中不存在镜头序号 {target}。")
def _delete_scene_assets(seq: str, idx: int | None = None):
    bg_name, vid_name, frame_name = _scene_asset_names(seq)
    _drive_delete_blob(bg_name)
    _drive_delete_blob(vid_name)
    _drive_delete_blob(frame_name)
    for name in (bg_name, vid_name, frame_name):
        path = _scene_asset_path(name)
        if os.path.exists(path):
            os.remove(path)
    if idx is not None:
        _delete_legacy_index_blob("bg", idx)
        _delete_legacy_index_blob("vid", idx)
def _clear_scene_media(seq: str, idx: int):
    _delete_scene_assets(seq, idx)
    st.session_state.get("bg_raw_cache", {}).pop(idx, None)
    st.session_state.get("px_video_cache", {}).pop(idx, None)
    st.session_state.get("visual_cache", {}).pop(idx, None)
    st.session_state.get("px_offset_map", {}).pop(idx, None)
    st.session_state.get("frame_video_cache", {}).pop(idx, None)
    st.session_state.get("frame_video_mode_map", {}).pop(idx, None)
    st.session_state.get("scene_cache_meta", {}).pop(idx, None)
    st.session_state.pop(f"_upload_sig_{idx}", None)
    st.session_state.pop(f"_frame_upload_sig_{idx}", None)
    st.session_state.pop(f"frame_mode_sel_{idx}", None)
    _save_scene_cache_meta_file()
def _move_scene_media(source_idx: int, source_seq: str, target_seq: str, records: list[dict], target_size):
    source_seq = normalize_scene_seq(source_seq)
    target_seq = normalize_scene_seq(target_seq)
    if not source_seq or not target_seq:
        raise ValueError("源镜头或目标镜头序号无效。")
    if source_seq == target_seq:
        return
    target_idx = None
    target_row = None
    for idx, row in enumerate(records):
        if normalize_scene_seq(row.get("序号", "")) == target_seq:
            target_idx, target_row = idx, row
            break
    if target_idx is None:
        raise ValueError(f"目标序号 {target_seq} 不在当前 Google 表格中。")
    bg_bytes = st.session_state.get("bg_raw_cache", {}).get(source_idx)
    video_bytes = st.session_state.get("px_video_cache", {}).get(source_idx)
    frame_bytes = st.session_state.get("frame_video_cache", {}).get(source_idx)
    frame_mode = st.session_state.get("frame_video_mode_map", {}).get(source_idx, "none")
    if not bg_bytes and not video_bytes and not frame_bytes:
        raise ValueError(f"镜头 {source_seq} 当前没有可移动的图片或视频素材。")
    old_meta = dict(st.session_state.get("scene_cache_meta", {}).get(source_idx, {}))
    _write_seq_blob(target_seq, "bg", bg_bytes if bg_bytes else None)
    _write_seq_blob(target_seq, "vid", video_bytes if video_bytes else None)
    _write_seq_blob(target_seq, "frame", frame_bytes if frame_bytes else None)
    _delete_legacy_index_blob("bg", target_idx)
    _delete_legacy_index_blob("vid", target_idx)
    _delete_scene_assets(source_seq, source_idx)
    st.session_state["bg_raw_cache"].pop(source_idx, None)
    st.session_state["px_video_cache"].pop(source_idx, None)
    st.session_state["visual_cache"].pop(source_idx, None)
    st.session_state["frame_video_cache"].pop(source_idx, None)
    st.session_state["frame_video_mode_map"].pop(source_idx, None)
    st.session_state["scene_cache_meta"].pop(source_idx, None)
    st.session_state["bg_raw_cache"].pop(target_idx, None)
    st.session_state["px_video_cache"].pop(target_idx, None)
    st.session_state["visual_cache"].pop(target_idx, None)
    st.session_state["frame_video_cache"].pop(target_idx, None)
    st.session_state["frame_video_mode_map"].pop(target_idx, None)
    if bg_bytes:
        st.session_state["bg_raw_cache"][target_idx] = bg_bytes
    if video_bytes:
        st.session_state["px_video_cache"][target_idx] = video_bytes
    if frame_bytes:
        st.session_state["frame_video_cache"][target_idx] = frame_bytes
    if frame_mode in FRAME_MODE_LABELS and frame_mode != "none":
        st.session_state["frame_video_mode_map"][target_idx] = frame_mode
    old_offset = st.session_state.get("px_offset_map", {}).pop(source_idx, 0)
    st.session_state.setdefault("px_offset_map", {})[target_idx] = old_offset
    st.session_state.setdefault("scene_cache_meta", {})[target_idx] = {
        "seq": target_seq, "bg_prompt": old_meta.get("bg_prompt", ""),
        "source": old_meta.get("source", "reassigned"),
        "frame_mode": frame_mode if frame_mode in FRAME_MODE_LABELS else "none",
        "updated_at": time.time(),
    }
    st.session_state["visual_cache"][target_idx] = compose_motion_frame(target_row, bg_bytes, target_size)
    st.session_state.pop(f"cache_target_seq_{source_idx}", None)
    st.session_state[f"cache_target_seq_{target_idx}"] = target_seq
    st.session_state.pop(f"_upload_sig_{source_idx}", None)
    st.session_state.pop(f"_upload_sig_{target_idx}", None)
    st.session_state.pop(f"_frame_upload_sig_{source_idx}", None)
    st.session_state.pop(f"_frame_upload_sig_{target_idx}", None)
    st.session_state.pop(f"frame_mode_sel_{source_idx}", None)
    st.session_state.pop(f"frame_mode_sel_{target_idx}", None)
    _save_scene_cache_meta_file()
def _cleanup_orphan_scene_media(records: list[dict]):
    active = {normalize_scene_seq(row.get("序号", "")) for row in records if normalize_scene_seq(row.get("序号", ""))}
    file_map = _drive_list_cache_files(refresh=True) if MEDIA_CACHE_DRIVE_FOLDER_ID else {}
    meta = st.session_state.get("scene_cache_meta", {})
    for name in os.listdir(MEDIA_CACHE_DIR):
        match = re.match(r"^scene_(.+)_(bg\.bin|vid\.mp4|frame_vid\.mp4)$", name)
        if not match:
            continue
        scene_seq = normalize_scene_seq(unquote(match.group(1)))
        if scene_seq not in active:
            _drive_delete_blob(name)
            continue
    for name in list(file_map):
        if re.match(r"^(bg_\d+\.bin|vid_\d+\.mp4|frame_\d+\.mp4)$", name):
            _drive_delete_blob(name)
    for name in os.listdir(MEDIA_CACHE_DIR):
        if re.match(r"^(bg_\d+\.bin|vid_\d+\.mp4|frame_\d+\.mp4)$", name):
            path = _scene_asset_path(name)
            if os.path.exists(path):
                os.remove(path)
    for name in os.listdir(MEDIA_CACHE_DIR):
        match = re.match(r"^scene_(.+)_(bg\.bin|vid\.mp4|frame\.mp4)$", name)
        if match and normalize_scene_seq(unquote(match.group(1))) not in active:
            path = _scene_asset_path(name)
            if os.path.exists(path):
                os.remove(path)
    for key, item in list(meta.items()):
        if not isinstance(item, dict) or normalize_scene_seq(item.get("seq", "")) not in active:
            meta.pop(key, None)
    _save_scene_cache_meta_file()
def generate_single_scene_bg(idx: int, bg_prompt: str, ms_model: str, ms_key: str, px_key: str, ms_size: str, px_orient: str, pick_offset: int = 0):
    clean_p = bg_prompt.strip()
    if not clean_p or clean_p == "dark_grid":
        st.session_state["bg_raw_cache"][idx] = None
        st.session_state["px_video_cache"].pop(idx, None)
        _save_bg_disk(idx, None)
        _save_vid_disk(idx, None)
        return
    if clean_p.lower().startswith(("px:", "px：")):
        if not px_key:
            raise RuntimeError("未检测到 Pexels API Key（请在 Secrets 中配置 PEXELS_API_KEY）")
        mp4_bytes, frame_bytes = fetch_pexels_video(clean_p, px_key, orientation=px_orient, pick_offset=pick_offset)
        st.session_state["px_video_cache"][idx] = mp4_bytes
        st.session_state["bg_raw_cache"][idx] = frame_bytes if frame_bytes else None
        _save_vid_disk(idx, mp4_bytes)
        _save_bg_disk(idx, frame_bytes if frame_bytes else None)
    else:
        if not ms_key:
            raise RuntimeError("未检测到魔搭 API Key（请在 Secrets 中配置 MODELSCOPE_API_KEY）")
        raw_bg = call_modelscope_image(clean_p, ms_model, ms_key, ms_size)
        st.session_state["bg_raw_cache"][idx] = raw_bg
        st.session_state["px_video_cache"].pop(idx, None)
        _save_bg_disk(idx, raw_bg)
        _save_vid_disk(idx, None)
def _extract_first_frame_png(video_bytes: bytes) -> bytes | None:
    in_path = out_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fin:
            fin.write(video_bytes)
            in_path = fin.name
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fout:
            out_path = fout.name
        cmd = ["ffmpeg", "-y", "-i", in_path, "-frames:v", "1", "-f", "image2", out_path]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            with open(out_path, "rb") as f:
                return f.read()
        return None
    finally:
        for p in (in_path, out_path):
            if p and os.path.exists(p):
                os.remove(p)
def apply_uploaded_scene_media(idx: int, updated_row: dict, uploaded_file, target_size: tuple[int, int]):
    raw_bytes = uploaded_file.getvalue()
    fname = uploaded_file.name.lower()
    if fname.endswith((".mp4", ".mov", ".webm", ".mkv")):
        st.session_state["px_video_cache"][idx] = raw_bytes
        _save_vid_disk(idx, raw_bytes)
        frame_bytes = _extract_first_frame_png(raw_bytes)
        st.session_state["bg_raw_cache"][idx] = frame_bytes
        _save_bg_disk(idx, frame_bytes)
        st.session_state["visual_cache"][idx] = compose_motion_frame(updated_row, frame_bytes, target_size)
    else:
        buf = BytesIO()
        Image.open(BytesIO(raw_bytes)).convert("RGB").save(buf, format="PNG")
        img_bytes = buf.getvalue()
        st.session_state["bg_raw_cache"][idx] = img_bytes
        st.session_state["px_video_cache"].pop(idx, None)
        _save_bg_disk(idx, img_bytes)
        _save_vid_disk(idx, None)
        st.session_state["visual_cache"][idx] = compose_motion_frame(updated_row, img_bytes, target_size)       
def _bilinear_sample(img_f: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    h, w = img_f.shape[:2]
    sx = np.clip(sx, 0.0, w - 1.0)
    sy = np.clip(sy, 0.0, h - 1.0)
    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = (sx - x0)[..., None]
    wy = (sy - y0)[..., None]
    return (
        img_f[y0, x0] * (1.0 - wx) * (1.0 - wy)
        + img_f[y0, x1] * wx * (1.0 - wy)
        + img_f[y1, x0] * (1.0 - wx) * wy
        + img_f[y1, x1] * wx * wy
    )
def draw_motion_zone_preview(bg_bytes: bytes, x_rng: tuple[int, int], y_rng: tuple[int, int], is_landscape: bool = True) -> bytes:
    pw, ph = (640, 360) if is_landscape else (360, 640)
    im = Image.open(BytesIO(bg_bytes)).convert("RGBA").resize((pw, ph), Image.Resampling.LANCZOS)
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    x1, x2 = int(pw * x_rng[0] / 100), int(pw * x_rng[1] / 100)
    y1, y2 = int(ph * y_rng[0] / 100), int(ph * y_rng[1] / 100)
    if x2 > x1 + 4 and y2 > y1 + 4:
        d.ellipse([x1, y1, x2, y2], fill=(255, 65, 65, 95), outline=(255, 90, 90, 235), width=3)
    im.alpha_composite(overlay)
    buf = BytesIO()
    im.convert("RGB").save(buf, format="JPEG", quality=85)
    return buf.getvalue()
def generate_flash_micro_motion_mp4(
    bg_bytes: bytes,
    x_rng: tuple[int, int] = (36, 62),
    y_rng: tuple[int, int] = (35, 68),
    mode: str = "steam",
    strength: int = 6,
    camera_breathe: bool = True,
    dur: float = 4.0,
    size: tuple[int, int] = (1280, 720),
    fps: int = 24,
    mask_rgba: np.ndarray | None = None,
) -> bytes:
    w = (size[0] // 2) * 2
    h = (size[1] // 2) * 2
    base_img = Image.open(BytesIO(bg_bytes)).convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
    base_arr = np.array(base_img, dtype=np.uint8)
    if mask_rgba is not None and int(mask_rgba[:, :, 3].max()) > 10:
        blur_r = max(10, int(min(w, h) * 0.022))
        mask_bin = (mask_rgba[:, :, 3] > 10).astype(np.uint8) * 255
        mask_img = (
            Image.fromarray(mask_bin, mode="L")
            .resize((w, h), Image.Resampling.BILINEAR)
            .filter(ImageFilter.GaussianBlur(radius=blur_r))
        )
        bbox = mask_img.getbbox()
        if not bbox:
            raise ValueError("未检测到涂抹区域，请先在画面上涂抹。")
        x1, y1, x2, y2 = bbox
        if x2 - x1 < 16:
            cx = (x1 + x2) // 2
            x1, x2 = max(0, cx - 8), min(w, cx + 8)
        if y2 - y1 < 16:
            cy = (y1 + y2) // 2
            y1, y2 = max(0, cy - 8), min(h, cy + 8)
        rw, rh = x2 - x1, y2 - y1
        custom_mask = np.asarray(mask_img.crop((x1, y1, x2, y2)), dtype=np.float32) / 255.0
        m_max = float(custom_mask.max())
        if m_max > 0.05:
            custom_mask = np.clip(custom_mask / m_max, 0.0, 1.0)
    else:
        x1, x2 = max(0, int(w * x_rng[0] / 100)), min(w, int(w * x_rng[1] / 100))
        y1, y2 = max(0, int(h * y_rng[0] / 100)), min(h, int(h * y_rng[1] / 100))
        rw, rh = x2 - x1, y2 - y1
        if rw < 16 or rh < 16:
            raise ValueError("选区过小，请拉大左右或上下范围。")
        yy_tmp, xx_tmp = np.mgrid[0:rh, 0:rw].astype(np.float32)
        u_tmp = (xx_tmp - rw / 2.0) / max(1.0, rw / 2.0)
        v_tmp = (yy_tmp - rh / 2.0) / max(1.0, rh / 2.0)
        r2 = u_tmp * u_tmp + v_tmp * v_tmp
        custom_mask = np.exp(-2.6 * r2) * (np.clip(1.0 - r2, 0.0, 1.0) ** 1.5)
    roi_f = base_arr[y1:y2, x1:x2].astype(np.float32)
    yy, xx = np.mgrid[0:rh, 0:rw].astype(np.float32)
    s_norm = float(np.clip(strength, 1, 10)) / 10.0
    total_frames = max(24, int(dur * fps))
    gw, gh = 96, 96
    vg, ug = np.mgrid[0:gh, 0:gw].astype(np.float32)
    ug = ug / (gw - 1.0)
    vg = vg / (gh - 1.0)
    ax_f = float(np.clip(rw / max(1.0, rh), 0.6, 2.2))
    rng = np.random.default_rng(42)
    n_motes = 34
    ys_m, xs_m = np.nonzero(custom_mask > 0.25)
    if len(xs_m) > 0:
        pick = rng.integers(0, len(xs_m), size=n_motes)
        mote_x0 = xs_m[pick].astype(np.float32)
        mote_y0 = ys_m[pick].astype(np.float32)
    else:
        mote_x0 = rng.uniform(0.15 * rw, 0.85 * rw, n_motes)
        mote_y0 = rng.uniform(0.25 * rh, 0.88 * rh, n_motes)
    mote_p0 = rng.uniform(0.0, 1.0, n_motes)
    mote_rise = rng.uniform(min(0.14 * rh, 0.08 * h), min(0.28 * rh, 0.16 * h), n_motes)
    mote_sway = rng.uniform(4.0, 12.0, n_motes)
    mote_alpha = rng.uniform(0.45, 1.0, n_motes)
    mote_r = rng.choice([2, 3, 4, 6], size=n_motes, p=[0.35, 0.35, 0.20, 0.10])
    stamps = {}
    for r in [2, 3, 4, 6]:
        k = r * 2
        ky, kx = np.mgrid[-k : k + 1, -k : k + 1].astype(np.float32)
        stamps[r] = np.exp(-(kx * kx + ky * ky) / (2.0 * (r * 0.55) ** 2))
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp_out:
        out_path = tmp_out.name
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
        "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-threads", "2",
        out_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        frame_buf = base_arr.copy()
        ax, ay = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        steam_tint = np.array([248.0, 244.0, 236.0], dtype=np.float32) / 255.0
        glow_tint = np.array([255.0, 200.0, 118.0], dtype=np.float32) / 255.0
        dust_tint = np.array([255.0, 236.0, 188.0], dtype=np.float32) / 255.0
        freq_y = 2.0 * np.pi / max(60.0, rh * 0.65)
        for f_idx in range(total_frames):
            t_norm = f_idx / total_frames
            phase = 2.0 * np.pi * t_norm
            if mode == "steam":
                curl = (
                    0.10 * np.sin(2.0 * np.pi * (vg * 1.6 + t_norm) + 2.0 * np.pi * ug * (1.5 * ax_f))
                    + 0.05 * np.cos(2.0 * np.pi * (vg * 2.8 + 2.0 * t_norm) - 2.0 * np.pi * ug * (2.2 * ax_f))
                )
                u_w = ug + curl
                w1 = 0.5 + 0.5 * np.sin(2.0 * np.pi * (vg * 1.8 + t_norm) + 2.0 * np.pi * u_w * (2.0 * ax_f))
                w2 = 0.5 + 0.5 * np.cos(2.0 * np.pi * (vg * 3.0 + 2.0 * t_norm) - 2.0 * np.pi * u_w * (3.2 * ax_f) + 0.9)
                w3 = 0.5 + 0.5 * np.sin(2.0 * np.pi * (vg * 2.4 + t_norm) + 2.0 * np.pi * u_w * (4.2 * ax_f) + 2.1)
                vapor = 0.46 * w1 + 0.34 * w2 + 0.20 * w3
                vapor = np.clip((vapor - 0.22) / 0.78, 0.0, 1.0) ** 1.4
                v_u8 = (vapor * 255.0).astype(np.uint8)
                v_hi = np.asarray(
                    Image.fromarray(v_u8, mode="L").resize((rw, rh), Image.Resampling.BICUBIC),
                    dtype=np.float32,
                ) / 255.0
                alpha = np.clip(v_hi * custom_mask * (0.14 + 0.44 * s_norm), 0.0, 0.68)[..., None]
                warped = roi_f + (255.0 - roi_f) * steam_tint * alpha
            elif mode == "glow":
                flicker = 0.55 + 0.25 * np.sin(phase) + 0.13 * np.sin(2.0 * phase + 1.1) + 0.07 * np.cos(3.0 * phase + 0.4)
                g_alpha = np.clip(custom_mask * flicker * (0.18 + 0.50 * s_norm), 0.0, 0.82)[..., None]
                warped = roi_f + (255.0 - roi_f) * glow_tint * g_alpha
            elif mode == "dust":
                dust_layer = np.zeros((rh, rw), dtype=np.float32)
                for i in range(n_motes):
                    life = (t_norm + mote_p0[i]) % 1.0
                    fade = float(np.sin(np.pi * life) ** 1.3)
                    if fade < 0.02:
                        continue
                    px = mote_x0[i] + mote_sway[i] * np.sin(phase + mote_p0[i] * 6.28)
                    py = mote_y0[i] - mote_rise[i] * life
                    cx_i, cy_i = int(round(px)), int(round(py))
                    st_k = stamps[int(mote_r[i])]
                    k = st_k.shape[0] // 2
                    dy0, dy1 = max(0, cy_i - k), min(rh, cy_i + k + 1)
                    dx0, dx1 = max(0, cx_i - k), min(rw, cx_i + k + 1)
                    if dy1 > dy0 and dx1 > dx0:
                        sy0 = dy0 - (cy_i - k)
                        sx0 = dx0 - (cx_i - k)
                        dust_layer[dy0:dy1, dx0:dx1] += st_k[sy0 : sy0 + (dy1 - dy0), sx0 : sx0 + (dx1 - dx0)] * (fade * mote_alpha[i])
                d_alpha = np.clip(dust_layer * custom_mask * (0.28 + 0.65 * s_norm), 0.0, 0.88)[..., None]
                warped = roi_f + (255.0 - roi_f) * dust_tint * d_alpha
            else:
                px_amp = 1.2 + 3.3 * s_norm
                sx = xx - px_amp * custom_mask * np.sin(phase - yy * freq_y)
                sy = yy - (px_amp * 0.25) * custom_mask * np.cos(phase - xx * freq_y)
                warped = _bilinear_sample(roi_f, sx, sy)
            frame_buf[y1:y2, x1:x2] = np.clip(warped, 0, 255).astype(np.uint8)
            if camera_breathe:
                scale = 1.0 + 0.011 * (1.0 - np.cos(phase))
                inv_s = 1.0 / scale
                frame_pil = Image.fromarray(frame_buf, mode="RGB").transform(
                    (w, h), Image.Transform.AFFINE,
                    (inv_s, 0.0, ax * (1.0 - inv_s), 0.0, inv_s, ay * (1.0 - inv_s)),
                    resample=Image.Resampling.BICUBIC,
                )
                proc.stdin.write(frame_pil.tobytes())
            else:
                proc.stdin.write(frame_buf.tobytes())
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="ignore")
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(f"微动压制失败：{stderr_out[-600:]}")
        with open(out_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(out_path):
            os.remove(out_path)
# ==============================================================================
# 🎨 【Streamlit 样式与侧边栏】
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
        iframe { border-radius: 8px; border: 1px solid #e0e0e0; }
    </style>
""",
    unsafe_allow_html=True,
)
available_prompts = fetch_prompts_from_sheet()
char_list, char_summary = scan_available_characters()
detected_font = find_chinese_font_path()
MODELSCOPE_KEY = get_secret_multi(MODELSCOPE_API_KEY_SECRET_KEYS)
PEXELS_KEY = get_secret_multi(PIXABAY_API_KEY_SECRET_KEYS)
for _k in ("bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "frame_video_cache", "frame_video_mode_map", "scene_cache_meta"):
    _existing_cache = st.session_state.get(_k)
    if isinstance(_existing_cache, dict):
        _store[_k] = _existing_cache
    else:
        st.session_state[_k] = _store[_k]
with st.sidebar:
    st.header("📊 Google 表格数据")
    st.link_button("🔗 打开 Google 表格编辑", SHEET_EDIT_URL, width="stretch")
    with st.expander("📋 表格实时预览（可切换查看）", expanded=True):
        _sheet_preview_url = SHEET_EMBED_URL
        if st.session_state.get("_sheet_refresh_ts"):
            _sheet_preview_url += ("&" if "?" in _sheet_preview_url else "?") + f"_refresh={st.session_state['_sheet_refresh_ts']}"
        st.iframe(_sheet_preview_url, height=580)
# ==============================================================================
# 🖥️ 【主界面渲染区】
# ==============================================================================
st.title("🎬 Auto Video Studio")
st.divider()

st.subheader("1. 草稿拆解（生成三层 Motion 分镜）")
c_info1, c_info2 = st.columns(2)
with c_info1:
    if char_list:
        st.caption(f"🧍 已加载预设人物（{len(char_list)} 个动作）：`{char_summary}`")
    else:
        st.caption("🧍 提示：`assets/characters/` 为空，上传透明底 PNG 后自动启用立绘。")
with c_info2:
    if detected_font:
        st.caption(f"🔤 已加载中文字体：`{detected_font}`")
    else:
        st.warning("⚠️ 未检测到中文字体文件，请检查 `assets/Fonts` 目录。")
prompt_keys = list(available_prompts.keys()) if isinstance(available_prompts, dict) else []
default_prompt_idx = prompt_keys.index("Motion分镜") if "Motion分镜" in prompt_keys else 0
c_p1, c_p2 = st.columns([1.2, 1])
with c_p1:
    selected_prompt_name = st.selectbox("选择 Prompt 模板", prompt_keys, index=default_prompt_idx)
with c_p2:
    selected_model = st.selectbox(
        "选择解析模型",
        list(RECOMMENDED_MODELS.keys()),
        format_func=lambda k: RECOMMENDED_MODELS[k],
    )
with st.expander("📝 查看 / 临时微调当前 Prompt", expanded=False):
    current_prompt_text = st.text_area(
        "Prompt 内容",
        value=available_prompts.get(selected_prompt_name, "") if isinstance(available_prompts, dict) else "",
        height=180,
        label_visibility="collapsed",
    )
raw_story = st.text_area("输入草稿文案", height=160, placeholder="在此粘贴你要做成科普/解说视频的草稿文案...")
if st.button("🚀 解析并追加写入 motion-Script", type="primary", width="stretch"):
    if raw_story.strip():
        try:
            process_and_append_motion(raw_story, current_prompt_text, selected_model)
            st.success("✅ 拆解完成并已追加写入表格！请在下方第 2 步生成并确认各分镜视觉画面。")
            time.sleep(0.8)
            st.rerun()
        except Exception as e:
            st.error(f"解析失败：{e}")
    else:
        st.warning("请先输入草稿文案。")
st.divider()

h_c1, h_c2 = st.columns([4, 1])
with h_c1:
    st.subheader("2. 视觉画面生成与单镜确认（AI 插画 / Pexels 实拍视频 + 图表合成）")
with h_c2:
    if st.button("🔄 同步表格信息", width="stretch"):
        try:
            fresh_records = fetch_motion_records_uncached()
            fetch_motion_records.clear()
            _restore_scene_media_for_records(fresh_records, allow_storage_restore=False)
            st.session_state["script_data"] = fresh_records
            st.session_state["shared_script_df"] = pd.DataFrame(fresh_records)
            _store["script_data"] = fresh_records
            for idx, row in enumerate(fresh_records):
                st.session_state[f"edit_bg_{idx}"] = str(row.get("背景提示词", "dark_grid"))
                st.session_state[f"edit_ctype_{idx}"] = str(row.get("图表类型", "none"))
                st.session_state[f"edit_cdata_{idx}"] = str(row.get("图表数据", ""))
                st.session_state[f"edit_char_{idx}"] = str(row.get("出场人物", ""))
                st.session_state[f"edit_cpos_{idx}"] = str(row.get("人物位置", "none"))
                st.session_state[f"edit_title_{idx}"] = str(row.get("标题文字", ""))
                st.session_state[f"edit_segment_{idx}"] = str(row.get("片段", ""))
                st.session_state[f"edit_duration_{idx}"] = str(row.get("片段时长", ""))
                st.session_state[f"edit_voice_actor_{idx}"] = str(row.get("配音人物", ""))
                st.session_state[f"edit_voice_tone_{idx}"] = str(row.get("配音语气", ""))
                st.session_state[f"edit_voice_text_{idx}"] = str(row.get("配音文字", ""))
                st.session_state[f"edit_bg_audio_{idx}"] = str(row.get("背景音", ""))
            st.session_state["_sheet_refresh_ts"] = int(time.time() * 1000)
            st.session_state["_refresh_visual_after_sheet_sync"] = True
            st.rerun()
        except Exception as e:
            st.error(f"同步 Google 表格失败：{e}")
if MEDIA_CACHE_DRIVE_FOLDER_ID and DRIVE_BRIDGE_URL:
    st.caption("☁️ 素材持久化：通过个人 Gmail 授权的 Apps Script 写入 My Drive；只恢复当前表格有效序号对应的素材。")
    if st.button("测试 Google Drive 连接", key="test_drive_bridge", width="stretch"):
        try:
            _drive_health = _drive_bridge_request("ping")
            st.session_state.pop("_media_cache_error", None)
            st.success(
                f"Drive 连接成功：{_drive_health.get('folderName', '目标文件夹')} "
                f"（{_drive_health.get('folderId', MEDIA_CACHE_DRIVE_FOLDER_ID)}）"
            )
        except Exception as _drive_test_error:
            st.error(f"Drive 连接测试失败：{_drive_test_error}")
else:
    st.warning(
        "尚未配置 Google Drive Apps Script Web App；素材只保存在运行环境的本地 media_cache，"
        "Streamlit Cloud 重启/重新部署后可能丢失。"
    )
if st.session_state.get("_media_cache_error"):
    st.warning(f"素材缓存提示：{st.session_state['_media_cache_error']}")
k_c1, k_c2 = st.columns(2)
with k_c1:
    if MODELSCOPE_KEY:
        st.success("✅ ModelScope")
    else:
        st.warning("⚠️ 未检测到 `MODELSCOPE_API_KEY`")
with k_c2:
    if PEXELS_KEY:
        st.success("✅ 已连接 Pexels 检索引擎")
    else:
        st.warning("⚠️ 未检测到 `PEXELS_API_KEY`（使用 `px:` 检索时需配置）")
c_ms1, c_ms2 = st.columns([2, 1])
with c_ms1:
    chosen_ms_model = st.selectbox(
        "选择魔搭生图模型（非 px: 镜头使用）",
        list(MODELSCOPE_IMG_MODELS.keys()),
        format_func=lambda k: MODELSCOPE_IMG_MODELS[k],
    )
with c_ms2:
    aspect_choice = st.selectbox("画面比例", ["16:9 (横屏 1280x720)", "9:16 (竖屏 720x1280)"])
    is_landscape = "16:9" in aspect_choice
    target_size = (1280, 720) if is_landscape else (720, 1280)
    ms_size_str = "1280x720" if is_landscape else "720x1280"
    px_orient_str = "landscape" if is_landscape else "portrait"
try:
    motion_records = fetch_motion_records()
    _restore_scene_media_for_records(motion_records)
    st.session_state["script_data"] = motion_records
    st.session_state["shared_script_df"] = pd.DataFrame(motion_records)
    _store["script_data"] = motion_records
    if st.session_state.pop("_refresh_visual_after_sheet_sync", False):
        for _idx, _row in enumerate(motion_records):
            if _idx in st.session_state["visual_cache"]:
                st.session_state["visual_cache"][_idx] = compose_motion_frame(
                    _row, st.session_state["bg_raw_cache"].get(_idx), target_size
                )
    if motion_records:
        _seq_pairs = [
            (idx, row, normalize_scene_seq(row.get("序号", "")))
            for idx, row in enumerate(motion_records)
        ]
        _nonempty_seqs = [seq for _, _, seq in _seq_pairs if seq]
        if len(_nonempty_seqs) != len(set(_nonempty_seqs)):
            st.error("检测到重复的 Google 表格‘序号’。为避免素材覆盖错误，请先确保每个片段的序号唯一。")
            _duplicate_seq_error = True
        else:
            _duplicate_seq_error = False
        _display_pairs = sorted(
            [(idx, row) for idx, row, seq in _seq_pairs if seq],
            key=lambda pair: scene_seq_sort_key(pair[1].get("序号", "")),
        )
        _scene_seq_options = [seq for _, _, seq in sorted(
            _seq_pairs, key=lambda item: scene_seq_sort_key(item[2])
        ) if seq]

        # 计算画框视频跨片段继承链，方便界面实时提示
        _frame_inherit_source = {}
        _active_frame_origin_seq = None
        _active_frame_has_bytes = False
        for _disp_idx, _disp_row in _display_pairs:
            _disp_seq = normalize_scene_seq(_disp_row.get("序号", ""))
            _f_bytes = st.session_state.get("frame_video_cache", {}).get(_disp_idx)
            _f_mode = st.session_state.get("frame_video_mode_map", {}).get(_disp_idx)
            if _f_mode not in FRAME_MODE_LABELS:
                _f_mode = "self" if _f_bytes else "none"
            if _f_mode == "self":
                _active_frame_origin_seq = _disp_seq
                _active_frame_has_bytes = bool(_f_bytes)
                _frame_inherit_source[_disp_idx] = (_disp_seq, _active_frame_has_bytes)
            elif _f_mode == "continue":
                _frame_inherit_source[_disp_idx] = (_active_frame_origin_seq, _active_frame_has_bytes)
            else:
                _active_frame_origin_seq = None
                _active_frame_has_bytes = False
                _frame_inherit_source[_disp_idx] = (None, False)

        if st.button(f"🎨 一键生成全部 {len(motion_records)} 个镜头的素材与合成预览", type="primary", width="stretch"):
            progress = st.progress(0)
            status = st.empty()
            _generation_pairs = sorted(
                [(idx, row, seq) for idx, row, seq in _seq_pairs if seq],
                key=lambda item: scene_seq_sort_key(item[2]),
            )
            for gen_no, (idx, row, seq) in enumerate(_generation_pairs):
                media_idx = idx
                bg_prompt = st.session_state.get(f"edit_bg_{idx}", str(row.get("背景提示词", "dark_grid"))).strip()
                status.info(f"正在处理第 {gen_no + 1}/{len(motion_records)} 行（镜头序号 {seq}）...")
                try:
                    _source_kind = "px_video" if bg_prompt.lower().startswith(("px:", "px：")) else (
                        "dark_grid" if bg_prompt.lower() == "dark_grid" or not bg_prompt else "generated_image"
                    )
                    _record_scene_cache_meta(media_idx, row, bg_prompt, _source_kind)
                    offset = st.session_state.get("px_offset_map", {}).get(media_idx, 0)
                    generate_single_scene_bg(
                        media_idx, bg_prompt, chosen_ms_model, MODELSCOPE_KEY, PEXELS_KEY,
                        ms_size_str, px_orient_str, offset
                    )
                    _record_scene_cache_meta(media_idx, row, bg_prompt, _source_kind)
                    latest_row = dict(row)
                    latest_row["背景提示词"] = bg_prompt
                    latest_row["图表类型"] = st.session_state.get(f"edit_ctype_{idx}", row.get("图表类型", "none"))
                    latest_row["图表数据"] = st.session_state.get(f"edit_cdata_{idx}", row.get("图表数据", ""))
                    latest_row["出场人物"] = st.session_state.get(f"edit_char_{idx}", row.get("出场人物", ""))
                    latest_row["人物位置"] = st.session_state.get(f"edit_cpos_{idx}", row.get("人物位置", "none"))
                    latest_row["标题文字"] = st.session_state.get(f"edit_title_{idx}", row.get("标题文字", ""))
                    comp_bytes = compose_motion_frame(
                        latest_row, st.session_state["bg_raw_cache"].get(media_idx), target_size
                    )
                    st.session_state["visual_cache"][media_idx] = comp_bytes
                except Exception as e:
                    st.error(f"第 {seq} 镜处理失败：{e}")
                progress.progress((gen_no + 1) / max(1, len(_generation_pairs)))
            status.success("全部镜头素材与预览生成完毕！请逐镜检查，不满意可单独修改重做。")
        st.markdown("---")
        with st.expander("🧹 清理已不存在镜头的素材", expanded=False):
            st.caption("只清理当前 motion-Script 已不存在的序号对应的素材文件；当前有效序号的素材不会被删除。")
            if st.button("确认清理不存在镜头的素材", key="cleanup_orphan_scene_media", width="stretch"):
                try:
                    _cleanup_orphan_scene_media(motion_records)
                    st.success("已清理不存在镜头的旧素材；当前表格有效镜头的素材保持不变。")
                    st.rerun()
                except Exception as e:
                    st.error(f"清理失败：{e}")
        for idx, row in _display_pairs:
            seq = normalize_scene_seq(row.get("序号", ""))
            desc = str(row.get("片段", "")).strip()
            media_idx = idx
            raw_bg_bytes = st.session_state["bg_raw_cache"].get(media_idx)
            video_bytes = st.session_state["px_video_cache"].get(media_idx)
            preview_bytes = st.session_state["visual_cache"].get(media_idx)
            frame_video_bytes = st.session_state.get("frame_video_cache", {}).get(media_idx)
            cur_frame_mode = st.session_state.get("frame_video_mode_map", {}).get(media_idx)
            if cur_frame_mode not in FRAME_MODE_LABELS:
                cur_frame_mode = "self" if frame_video_bytes else "none"
            _meta_item = st.session_state.get("scene_cache_meta", {}).get(media_idx, {})
            _is_dark_grid = isinstance(_meta_item, dict) and _meta_item.get("source") == "dark_grid"
            has_media = bool(raw_bg_bytes or video_bytes or preview_bytes or _is_dark_grid)
            has_vid = bool(video_bytes)
            badge = "🎬 已加载视频" if has_vid else ("✅ 已加载图片/画面" if has_media else "⚪ 待生成素材")
            if cur_frame_mode == "self" and frame_video_bytes:
                badge += " ｜ 🖼️ 独立画框"
            elif cur_frame_mode == "continue":
                badge += " ｜ 🖼️ 延续画框"
            with st.expander(f"🎞️ 镜头 {seq} ｜ {desc} ｜ {badge}", expanded=True):
                col_prev, col_ctrl = st.columns([1.3, 1.7])
                with col_prev:
                    if has_media:
                        if preview_bytes is None:
                            preview_bytes = compose_motion_frame(row, raw_bg_bytes, target_size)
                            st.session_state["visual_cache"][media_idx] = preview_bytes
                        st.image(preview_bytes, use_container_width=True)
                        if has_vid:
                            with st.expander("▶️ 播放当前动态背景视频片段", expanded=False):
                                st.video(video_bytes)
                                if st.button("↩️ 还原为静态背景图", key=f"undo_vid_{idx}", width="stretch"):
                                    st.session_state["px_video_cache"].pop(media_idx, None)
                                    _save_vid_disk(media_idx, None)
                                    current_meta = st.session_state.get("scene_cache_meta", {}).get(media_idx, {})
                                    if isinstance(current_meta, dict):
                                        current_meta["source"] = "static_background"
                                        current_meta["updated_at"] = time.time()
                                    _save_scene_cache_meta_file()
                                    st.rerun()
                        if not _duplicate_seq_error and (raw_bg_bytes or video_bytes or frame_video_bytes):
                            _target_key = f"cache_target_seq_{idx}"
                            if st.session_state.get(_target_key) not in _scene_seq_options:
                                st.session_state[_target_key] = seq
                            _selected_cache_seq = st.selectbox(
                                "素材归属片段序号", _scene_seq_options, key=_target_key,
                            )
                            st.caption("调整后，目标镜头原有素材会被删除；当前素材接管目标序号，原镜头变为空素材。")
                            if st.button("确认调整素材片段序号", key=f"move_cache_seq_{idx}", width="stretch"):
                                if _selected_cache_seq != seq:
                                    try:
                                        _move_scene_media(
                                            media_idx, seq, _selected_cache_seq, motion_records, target_size
                                        )
                                        st.success(f"素材已从镜头 {seq} 移至镜头 {_selected_cache_seq}；目标原素材已删除。")
                                        st.rerun()
                                    except Exception as e:
                                        st.error(f"调整素材序号失败：{e}")
                        if st.button("🗑️ 清空本镜素材", key=f"clear_scene_media_{idx}", width="stretch"):
                            try:
                                _clear_scene_media(seq, media_idx)
                                st.success(f"已清空镜头 {seq} 的素材；其他镜头不受影响。")
                                st.rerun()
                            except Exception as e:
                                st.error(f"清空镜头 {seq} 素材失败：{e}")
                        if raw_bg_bytes:
                            if st.toggle("✨ 电影感局部微动工坊（自由涂抹 · 零扭曲）", value=False, key=f"open_motion_{idx}"):
                                mask_rgba = None
                                x_rng, y_rng = (36, 62), (35, 68)
                                if HAS_CANVAS:
                                    b_c1, b_c2 = st.columns([1.2, 1])
                                    with b_c1:
                                        tool_map = {"freedraw": "🖌️ 自由涂抹（画线/多处点涂）"}
                                        draw_tool = st.selectbox(
                                            "涂抹工具", list(tool_map.keys()),
                                            format_func=lambda k: tool_map[k], key=f"mtool_{idx}"
                                        )
                                    with b_c2:
                                        brush_w = st.slider("画笔粗细", 10, 80, 32, key=f"mbrush_{idx}")
                                    cw, ch = (400, 225) if is_landscape else (240, 426)
                                    canvas_bg = Image.open(BytesIO(raw_bg_bytes)).convert("RGB").resize(
                                        (cw, ch), Image.Resampling.LANCZOS
                                    )
                                    st.caption("涂抹生效区（右上角可撤销/清空）：")
                                    canvas_res = st_canvas(
                                        fill_color="rgba(255, 80, 80, 0.35)",
                                        stroke_width=brush_w,
                                        stroke_color="rgba(255, 80, 80, 0.55)",
                                        background_image=canvas_bg,
                                        return_image_data=True,
                                        update_streamlit=True,
                                        height=ch,
                                        width=cw,
                                        drawing_mode=draw_tool,
                                        key=f"mcanvas_{idx}",
                                    )
                                    if canvas_res is not None and canvas_res.image_data is not None:
                                        mask_rgba = canvas_res.image_data
                                else:
                                    st.info("未检测到画板组件，已自动回退为滑块选区。")
                                    m_c1, m_c2 = st.columns(2)
                                    with m_c1:
                                        x_rng = st.slider("左右范围 (%)", 0, 100, (36, 62), key=f"mx_{idx}")
                                    with m_c2:
                                        y_rng = st.slider("上下范围 (%)", 0, 100, (35, 68), key=f"my_{idx}")
                                    zone_jpg = draw_motion_zone_preview(raw_bg_bytes, x_rng, y_rng, is_landscape=is_landscape)
                                    st.image(zone_jpg, caption="红圈为特效生效区", use_container_width=True)
                                mode_map = {
                                    "steam": "🍵热气袅袅", "glow": "🏮烛火暖光",
                                    "dust": "✨金色浮尘", "gentle_wave": "🍃极柔微风",
                                }
                                m_c3, m_c4 = st.columns([1.45, 1])
                                with m_c3:
                                    m_mode = st.selectbox(
                                        "特效类型", list(mode_map.keys()),
                                        format_func=lambda k: mode_map[k], key=f"mmode_{idx}"
                                    )
                                with m_c4:
                                    m_str = st.slider("特效强度", 1, 10, 6, key=f"mstr_{idx}")
                                use_breathe = st.checkbox("🎥叠加极缓微推拉运镜", value=False, key=f"mbreathe_{idx}")
                                if st.button("⚡ 生成微动并自动回传背景", key=f"gen_anim_{idx}", type="primary", width="stretch"):
                                    if HAS_CANVAS and (mask_rgba is None or int(mask_rgba[:, :, 3].max()) <= 10):
                                        st.warning("请先用鼠标在上方图片里涂抹至少一处区域。")
                                    else:
                                        with st.spinner("正在渲染 4 秒无缝微动循环..."):
                                            try:
                                                mp4_bytes = generate_flash_micro_motion_mp4(
                                                    raw_bg_bytes, x_rng, y_rng, mode=m_mode,
                                                    strength=int(m_str), camera_breathe=use_breathe,
                                                    dur=4.0, size=target_size, mask_rgba=mask_rgba,
                                                )
                                                st.session_state["px_video_cache"][media_idx] = mp4_bytes
                                                _record_scene_cache_meta(media_idx, row, row.get("背景提示词", ""), "micro_motion_video")
                                                _save_vid_disk(media_idx, mp4_bytes)
                                                st.success("✅ 已自动回传！展开上方「播放当前动态背景」即可预览。")
                                                time.sleep(0.5)
                                                st.rerun()
                                            except Exception as e:
                                                st.error(f"微动生成失败：{e}")
                    else:
                        st.info("尚未生成此镜素材，点击右侧按钮生成预览。")
                    if not has_media:
                        if frame_video_bytes:
                            if st.button("🗑️ 清空本镜素材", key=f"clear_scene_media_fonly_{idx}", width="stretch"):
                                try:
                                    _clear_scene_media(seq, media_idx)
                                    st.success(f"已清空镜头 {seq} 的素材。")
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"清空镜头 {seq} 素材失败：{e}")
                        else:
                            st.button("🗑️ 清空本镜素材", key=f"clear_scene_media_empty_{idx}", disabled=True, width="stretch")

                    # 🖼️ 独立画框视频轨道（已移至左侧与背景图预览同侧）
                    with st.expander("🖼️ 画框视频轨道（背景上方 · 左侧显示）", expanded=bool(frame_video_bytes or cur_frame_mode != "none")):
                        mode_keys = list(FRAME_MODE_LABELS.keys())
                        mode_idx = mode_keys.index(cur_frame_mode) if cur_frame_mode in mode_keys else 0
                        chosen_frame_mode = st.selectbox(
                            "画框视频模式",
                            mode_keys,
                            index=mode_idx,
                            format_func=lambda k: FRAME_MODE_LABELS[k],
                            key=f"frame_mode_sel_{idx}",
                        )
                        if chosen_frame_mode != cur_frame_mode:
                            _set_scene_frame_mode(media_idx, row, chosen_frame_mode)
                            st.rerun()

                        if chosen_frame_mode == "self":
                            uploaded_frame_vid = st.file_uploader(
                                "上传画框视频（MP4/MOV/WEBM，建议 30MB 以内；不循环，播完停在最后一帧）",
                                type=["mp4", "mov", "webm", "mkv"],
                                key=f"frame_vid_upload_{idx}",
                            )
                            if uploaded_frame_vid is not None:
                                f_bytes = uploaded_frame_vid.getvalue()
                                f_sig = hashlib.sha256(f_bytes).hexdigest()
                                if st.session_state.get(f"_frame_upload_sig_{idx}") != f_sig:
                                    with st.spinner(f"正在保存镜头 {seq} 的画框视频并同步至 Drive..."):
                                        try:
                                            st.session_state.setdefault("frame_video_cache", {})[media_idx] = f_bytes
                                            _set_scene_frame_mode(media_idx, row, "self")
                                            _save_frame_vid_disk(media_idx, f_bytes)
                                            st.session_state[f"_frame_upload_sig_{idx}"] = f_sig
                                            st.rerun()
                                        except Exception as e:
                                            st.error(f"画框视频导入失败：{e}")
                            else:
                                st.session_state.pop(f"_frame_upload_sig_{idx}", None)

                            if frame_video_bytes:
                                st.video(frame_video_bytes)
                                if st.button("🗑️ 移除本镜画框视频", key=f"del_frame_vid_{idx}", width="stretch"):
                                    st.session_state.get("frame_video_cache", {}).pop(media_idx, None)
                                    st.session_state.pop(f"_frame_upload_sig_{idx}", None)
                                    _save_frame_vid_disk(media_idx, None)
                                    _set_scene_frame_mode(media_idx, row, "none")
                                    st.rerun()
                            else:
                                st.caption("请上传画框视频；后续连续镜头选择「延续上一镜画框视频」即可接力播放。")
                        elif chosen_frame_mode == "continue":
                            origin_seq, origin_ready = _frame_inherit_source.get(media_idx, (None, False))
                            if origin_seq and origin_ready:
                                st.success(f"🔗 已衔接镜头 {origin_seq} 的画框视频，将按合并时长连续播放（播完停在最后一帧）。")
                            elif origin_seq:
                                st.warning(f"⚠️ 当前指向镜头 {origin_seq}，但该镜头尚未上传画框视频。")
                            else:
                                st.warning("⚠️ 前序没有可延续的独立画框视频，渲染时本镜将按「无」处理。")
                        else:
                            st.caption("当前片段不显示画框视频（若前序有连续画框视频，到本镜会自动结束）。")

                with col_ctrl:
                    c_c, c_d = st.columns(2)
                    with c_c:
                        new_voice_actor = st.text_input("配音人物", value=str(row.get("配音人物", "")), key=f"edit_voice_actor_{idx}")
                    with c_d:
                        new_voice_tone = st.text_input("配音语气", value=str(row.get("配音语气", "")), key=f"edit_voice_tone_{idx}")

                    new_voice_text = st.text_area("配音文字", value=str(row.get("配音文字", "")), height=80, key=f"edit_voice_text_{idx}")

                    new_bg = st.text_area(
                        "背景提示词", value=str(row.get("背景提示词", "dark_grid")),
                        height=68, key=f"edit_bg_{idx}",
                    )
                    c_a, c_b = st.columns(2)
                    with c_a:
                        ctype_opts = ["none", "timeline", "card", "bar", "line", "bubble"]
                        cur_ct = str(row.get("图表类型", "none")).strip()
                        ct_idx = ctype_opts.index(cur_ct) if cur_ct in ctype_opts else 0
                        new_ct = st.selectbox("图表类型", ctype_opts, index=ct_idx, key=f"edit_ctype_{idx}")
                    with c_b:
                        new_cd = st.text_input("图表数据", value=str(row.get("图表数据", "")), key=f"edit_cdata_{idx}")

                    with st.expander("更多设置（人物/标题/片段信息）", expanded=False):
                        char_opts = [""] + char_list
                        cur_ch = str(row.get("出场人物", "")).strip()
                        ch_idx = char_opts.index(cur_ch) if cur_ch in char_opts else 0
                        new_ch = st.selectbox("出场人物", char_opts, index=ch_idx, key=f"edit_char_{idx}")
                        
                        pos_opts = ["none", "right", "left"]
                        cur_pos = str(row.get("人物位置", "none")).strip()
                        pos_idx = pos_opts.index(cur_pos) if cur_pos in pos_opts else 0
                        new_pos = st.selectbox("人物位置", pos_opts, index=pos_idx, key=f"edit_cpos_{idx}")
                        
                        new_title = st.text_input("标题文字（支持 | 分行和 [关键词] 高亮）", value=str(row.get("标题文字", "")), key=f"edit_title_{idx}")
                        new_segment = st.text_input("片段描述", value=str(row.get("片段", "")), key=f"edit_segment_{idx}")
                        new_duration = st.text_input("片段时长", value=str(row.get("片段时长", "")), key=f"edit_duration_{idx}")
                        new_bg_audio = st.text_input("背景音", value=str(row.get("背景音", "")), key=f"edit_bg_audio_{idx}")

                    btn_regen, btn_update_sheet = st.columns(2)
                    btn_label = "🔄 换一个背景" if new_bg.strip().lower().startswith(("px:", "px：")) else "🔄 AI 重绘背景"
                    with btn_regen:
                        regen_clicked = st.button(btn_label, key=f"regen_bg_{idx}", width="stretch")
                    with btn_update_sheet:
                        update_sheet_clicked = st.button("📝 更新表格信息", key=f"update_sheet_{idx}", width="stretch")
                    if update_sheet_clicked:
                        try:
                            cur_fields = {
                                "背景提示词": st.session_state.get(f"edit_bg_{idx}", new_bg),
                                "图表类型": st.session_state.get(f"edit_ctype_{idx}", new_ct),
                                "图表数据": st.session_state.get(f"edit_cdata_{idx}", new_cd),
                                "出场人物": st.session_state.get(f"edit_char_{idx}", new_ch),
                                "人物位置": st.session_state.get(f"edit_cpos_{idx}", new_pos),
                                "标题文字": st.session_state.get(f"edit_title_{idx}", new_title),
                                "片段": st.session_state.get(f"edit_segment_{idx}", new_segment),
                                "片段时长": st.session_state.get(f"edit_duration_{idx}", new_duration),
                                "配音人物": st.session_state.get(f"edit_voice_actor_{idx}", new_voice_actor),
                                "配音语气": st.session_state.get(f"edit_voice_tone_{idx}", new_voice_tone),
                                "配音文字": st.session_state.get(f"edit_voice_text_{idx}", new_voice_text),
                                "背景音": st.session_state.get(f"edit_bg_audio_{idx}", new_bg_audio),
                            }
                            with st.spinner(f"正在只更新 Google 表格中的镜头 {seq}..."):
                                updated_sheet_row = update_motion_row_by_seq(seq, cur_fields)
                                fresh_records = fetch_motion_records_uncached()
                                fetch_motion_records.clear()
                                _restore_scene_media_for_records(fresh_records, allow_storage_restore=False)
                                st.session_state["script_data"] = fresh_records
                                st.session_state["shared_script_df"] = pd.DataFrame(fresh_records)
                                _store["script_data"] = fresh_records
                                st.session_state["_sheet_refresh_ts"] = int(time.time() * 1000)
                                st.session_state["_refresh_visual_after_sheet_sync"] = True
                            st.success(f"✅ 已更新 Google 表格第 {updated_sheet_row} 行（镜头序号 {seq}）；图片/视频原始素材没有被修改。")
                            time.sleep(0.4)
                            st.rerun()
                        except Exception as e:
                            st.error(f"更新镜头 {seq} 的 Google 表格失败：{e}")
                    if regen_clicked:
                        with st.spinner(f"正在更新镜头 {seq} 的底层素材..."):
                            try:
                                cur_bg = st.session_state.get(f"edit_bg_{idx}", str(row.get("背景提示词", "dark_grid")))
                                cur_ct = st.session_state.get(f"edit_ctype_{idx}", str(row.get("图表类型", "none")))
                                cur_cdata = st.session_state.get(f"edit_cdata_{idx}", str(row.get("图表数据", "")))
                                cur_char = st.session_state.get(f"edit_char_{idx}", str(row.get("出场人物", "")))
                                cur_cpos = st.session_state.get(f"edit_cpos_{idx}", str(row.get("人物位置", "none")))
                                cur_title = st.session_state.get(f"edit_title_{idx}", str(row.get("标题文字", "")))
                                media_idx = idx
                                st.session_state.setdefault("px_offset_map", {})
                                next_offset = st.session_state["px_offset_map"].get(media_idx, 0) + 1
                                st.session_state["px_offset_map"][media_idx] = next_offset
                                _regen_source = (
                                    "regenerated_px_video" if cur_bg.lower().startswith(("px:", "px："))
                                    else ("dark_grid" if not cur_bg.strip() or cur_bg.strip().lower() == "dark_grid" else "regenerated_image")
                                )
                                _record_scene_cache_meta(media_idx, row, cur_bg, _regen_source)
                                generate_single_scene_bg(
                                    media_idx, cur_bg, chosen_ms_model, MODELSCOPE_KEY, PEXELS_KEY,
                                    ms_size_str, px_orient_str, next_offset
                                )
                                updated_row = {
                                    "背景提示词": cur_bg, "图表类型": cur_ct, "图表数据": cur_cdata,
                                    "出场人物": cur_char, "人物位置": cur_cpos, "标题文字": cur_title,
                                }
                                st.session_state["visual_cache"][media_idx] = compose_motion_frame(
                                    updated_row, st.session_state["bg_raw_cache"].get(media_idx), target_size
                                )
                                st.toast(f"✅ 镜头 {seq} 背景素材已更新")
                                st.rerun()
                            except Exception as e:
                                st.error(f"更新素材失败：{e}")
                    with st.expander("📤 手动上传", expanded=False):
                        uploaded_media = st.file_uploader(
                            "支持 PNG/JPG/WEBP 图片或 MP4/MOV/WEBM 视频（建议 30MB 以内）",
                            type=["png", "jpg", "jpeg", "webp", "mp4", "mov", "mkv"],
                            key=f"custom_upload_{idx}",
                        )
                        if uploaded_media is not None:
                            _uploaded_bytes_for_sig = uploaded_media.getvalue()
                            file_sig = hashlib.sha256(_uploaded_bytes_for_sig).hexdigest()
                            if st.session_state.get(f"_upload_sig_{idx}") != file_sig:
                                with st.spinner(f"正在导入镜头 {seq} 的自定义素材..."):
                                    try:
                                        updated_row = {
                                            "背景提示词": new_bg, "图表类型": new_ct, "图表数据": new_cd,
                                            "出场人物": new_ch, "人物位置": new_pos, "标题文字": new_title,
                                        }

                                        _upload_kind = "uploaded_video" if uploaded_media.name.lower().endswith((".mp4", ".mov", ".webm", ".mkv")) else "uploaded_image"
                                        _record_scene_cache_meta(idx, row, new_bg, _upload_kind)
                                        apply_uploaded_scene_media(idx, updated_row, uploaded_media, target_size)
                                        st.session_state[f"_upload_sig_{idx}"] = file_sig
                                        st.rerun()
                                    except Exception as e:
                                        st.error(f"导入失败：{e}")
                        else:
                            st.session_state.pop(f"_upload_sig_{idx}", None)
        _ready_scene_count = sum(
            1 for idx, row in enumerate(motion_records)
            if _has_cache_entry(idx)
        )
        if _ready_scene_count == len(motion_records):
            st.success("🎉 所有分镜画面与视频素材已全部缓存就绪！请前往左侧边栏 **`voice`** 页面生成配音。")
    else:
        st.info("`motion-Script` 表格当前为空，请在上方输入草稿文案并点击解析。")
except Exception as e:
    st.error(f"读取 `motion-Script` 表格失败：{e}")
