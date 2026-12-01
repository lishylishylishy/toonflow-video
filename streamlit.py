from io import BytesIO
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFilter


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
        # 素材缓存的稳定镜头锚点：cache_idx -> {seq, bg_prompt, source, updated_at}
        "scene_cache_meta": {},
        "audio_cache": {},
        "voice_cache": {},
        "sfx_cache": {},
        "sfx_final_cache": {},
        "final_rendered_mp4": None,
    }


_store = get_global_store()
_store.setdefault("scene_cache_meta", {})  # 兼容旧版本 cache_resource 对象
# 跨页面以 session_state 为当前会话的共享缓存入口；各页面的 cache_resource
# 可能是不同对象，不能在页面切换时用某一页的空/旧 store 覆盖已有素材。
_SHARED_PAGE_CACHE_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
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

from io import BytesIO
import json
import hashlib
import os
import re
import subprocess
import tempfile
import time
import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
from PIL import Image, ImageDraw, ImageEnhance, ImageFont
import requests

# ==============================================================================
# ⚙️ 【全局配置区】
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
SHEET_EMBED_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/htmlview"

TAB_NAME_MOTION = "motion-Script"
TAB_NAME_PROMPT = "prompt"
CHARACTER_DIR = os.path.join("assets", "characters")

MOTION_HEADERS = [
    "序号",
    "片段",
    "片段时长",
    "背景提示词",
    "图表类型",
    "图表数据",
    "出场人物",
    "人物位置",
    "标题文字",
    "配音人物",
    "配音语气",
    "配音文字",
    "背景音",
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
    """递归扫描 assets/ 及根目录下的所有字体文件（无视文件夹大小写）"""
    for root_dir in ["assets", "."]:
        if not os.path.exists(root_dir):
            continue
        for dirpath, _, filenames in os.walk(root_dir):
            for fname in sorted(filenames):
                if fname.lower().endswith((".ttf", ".otf", ".ttc")):
                    return os.path.join(dirpath, fname)
    return None


def get_chinese_font(size: int):
    font_path = find_chinese_font_path()
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default(size=size)


def scan_available_characters() -> tuple[list[str], str]:
    """自动扫描 assets/characters/ 目录，返回可用角色-表情列表"""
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


def get_gspread_client():
    gcp_key_str = get_secret_multi(["GCP_SA_KEY", "gcp_sa_key"])
    if not gcp_key_str:
        raise RuntimeError("未配置 GCP_SA_KEY")
    creds_info = (
        json.loads(gcp_key_str)
        if isinstance(gcp_key_str, str)
        else dict(gcp_key_str)
    )
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    return gspread.authorize(creds)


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


@st.cache_data(ttl=10, show_spinner=False)
def fetch_motion_records(_force_refresh_token: int = 0):
    """
    _force_refresh_token 仅用于强制刷新缓存，无业务含义
    传入不同数值即可绕过缓存，重新读取 Google 表格
    """
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    try:
        ws = sh.worksheet(TAB_NAME_MOTION)
        return safe_get_sheet_records(ws)
    except Exception:
        return []


# ==============================================================================
# 🤖 【第一阶段：Gemini 解析草稿写入 Google 表格】
# ==============================================================================
def call_gemini_json(prompt_text, model_name):
    gemini_key = get_secret_multi(["GEMINI_API_KEY", "gemini_api_key", "GOOGLE_API_KEY"])
    if not gemini_key:
        raise RuntimeError("未配置 GEMINI_API_KEY")

    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {"response_mime_type": "application/json"},
    }
    candidate_models = [model_name] + [
        m for m in RECOMMENDED_MODELS.keys() if m != model_name
    ]
    res = None
    for current_model in candidate_models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{current_model}:generateContent?key={gemini_key}"
        for attempt in range(3):
            res = requests.post(
                url,
                headers={"Content-Type": "application/json"},
                json=payload,
                timeout=90,
            )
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
    clean_json = (
        text_content[start_idx : end_idx + 1]
        if start_idx != -1 and end_idx != -1
        else text_content
    )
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
        if not ws_motion.row_values(1):
            ws_motion.append_row(MOTION_HEADERS)
    except Exception:
        ws_motion = sh.add_worksheet(title=TAB_NAME_MOTION, rows="100", cols="20")
        ws_motion.append_row(MOTION_HEADERS)

    rows_to_add = [
        [str(item.get(col, "")) for col in MOTION_HEADERS] for item in motion_new
    ]
    ws_motion.append_rows(rows_to_add)
    fetch_motion_records.clear()


# ==============================================================================
# 🎥 【Pexels 视频检索 & 魔搭生图 & 三层画面合成引擎】
# ==============================================================================
def extract_first_frame_ffmpeg(video_bytes: bytes) -> bytes:
    """使用 FFmpeg 从 MP4 视频字节中抽取第 1 帧作为 JPG 预览图"""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp_vid:
        tmp_vid.write(video_bytes)
        vid_path = tmp_vid.name
    img_path = vid_path + ".jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", vid_path, "-vframes", "1", "-q:v", "2", img_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        with open(img_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(vid_path):
            os.remove(vid_path)
        if os.path.exists(img_path):
            os.remove(img_path)


def fetch_pexels_video(query: str, api_key: str, orientation: str = "landscape", pick_offset: int = 0) -> tuple[bytes, bytes]:
    """检索 Pixabay 视频（https://pixabay.com/api/videos/），返回 (mp4_bytes, first_frame_jpg_bytes)"""
    clean_query = re.sub(r"^px\s*[:：]\s*", "", query.strip(), flags=re.IGNORECASE)
    url = "https://pixabay.com/api/videos/"
    params = {
        "key": api_key,
        "q": clean_query,
        "video_type": "all",
        "safesearch": "true",
        "per_page": 10,
    }
    resp = requests.get(url, params=params, timeout=25)
    if resp.status_code != 200:
        raise RuntimeError(f"Pixabay 接口报错 ({resp.status_code}): {resp.text}")

    hits = resp.json().get("hits", [])
    if not hits:
        raise RuntimeError(f"Pixabay 未检索到关键词 '{clean_query}' 的相关视频，请换个英文词重试。")

    chosen_video = hits[pick_offset % len(hits)]
    videos_dict = chosen_video.get("videos", {})

    # 优先取 medium (720p/1080p) 或 large 高清 MP4 流，兼顾清晰度与下载速度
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
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-ModelScope-Async-Mode": "true",
    }
    payload = {
        "model": model_id,
        "prompt": prompt,
        "size": size_str,
    }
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
    poll_headers = {
        "Authorization": f"Bearer {api_key}",
        "X-ModelScope-Task-Type": "image_generation",
    }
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


def draw_chart_layer(canvas: Image.Image, chart_type: str, chart_data: str, char_pos: str):
    if not chart_type or chart_type == "none" or not chart_data.strip():
        return

    w, h = canvas.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_md = get_chinese_font(int(h * 0.036))
    font_sm = get_chinese_font(int(h * 0.026))
    font_xs = get_chinese_font(int(h * 0.022))

    area_left = int(w * 0.34) if char_pos == "left" else int(w * 0.07)
    area_right = int(w * 0.66) if char_pos == "right" else int(w * 0.93)
    area_w = area_right - area_left

    if chart_type == "bubble":
        text = chart_data.strip()
        bx = int(w * 0.55) if char_pos != "right" else int(w * 0.12)
        by = int(h * 0.14)
        bw = max(260, len(text) * int(h * 0.042) + 60)
        bh = int(h * 0.085)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=(217, 145, 38, 240))
        draw.text((bx + 30, by + int(bh * 0.24)), text, fill=(255, 255, 255, 255), font=font_md)
        canvas.alpha_composite(overlay)
        return

    if chart_type == "timeline":
        items = [seg.split(":", 1) for seg in chart_data.split("|") if ":" in seg]
        if not items:
            return
        cy = int(h * 0.56)
        draw.line([(area_left + 40, cy), (area_right - 40, cy)], fill=(56, 142, 245, 230), width=6)
        count = len(items)
        step = (area_w - 120) // max(1, count - 1) if count > 1 else 0
        for i, (t_node, desc) in enumerate(items):
            px = area_left + 60 + (i * step if count > 1 else (area_w - 120) // 2)
            draw.ellipse([px - 14, cy - 14, px + 14, cy + 14], fill=(245, 166, 35, 255), outline=(255, 255, 255, 255), width=3)
            draw.text((px - 55, cy - int(h * 0.08)), t_node.strip(), fill=(250, 204, 21, 255), font=font_sm)
            card_w = min(230, int(area_w / count) - 16)
            draw.rounded_rectangle(
                [px - card_w // 2, cy + 28, px + card_w // 2, cy + 105],
                radius=10,
                fill=(18, 25, 38, 205),
                outline=(245, 166, 35, 180),
                width=2,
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
            accent = (245, 166, 35, 235) if i == count - 1 else (56, 142, 245, 235)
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
            color = (245, 166, 35, 240) if i == count - 1 else (56, 142, 245, 240)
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
            line_col = (56, 142, 245, 255) if i == 0 else (245, 166, 35, 255)
            draw.line([(pts[i][0], pts[i][1]), (pts[i + 1][0], pts[i + 1][1])], fill=line_col, width=7)
        for i, (px, py, label, raw_v) in enumerate(pts):
            dot_col = (245, 166, 35, 255) if i > 0 else (56, 142, 245, 255)
            draw.ellipse([px - 9, py - 9, px + 9, py + 9], fill=dot_col)
            draw.text((px - 30, py - int(h * 0.048)), raw_v, fill=(255, 255, 255, 255), font=font_sm)
            draw.text((px - 35, area_bottom + 14), label, fill=(200, 210, 225, 255), font=font_sm)

    canvas.alpha_composite(overlay)


def compose_motion_frame(row: dict, bg_bytes: bytes | None, size=(1280, 720)) -> bytes:
    """将【底层背景（插画或Pexels首帧）+ 中层图表 + 顶层预设人物 + 标题大字】合成为预览图"""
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
                target_h = int(h * 0.88)
                ratio = target_h / char_img.height
                target_w = int(char_img.width * ratio)
                char_img = char_img.resize((target_w, target_h))
                cx = int(w * 0.04) if char_pos == "left" else (w - target_w - int(w * 0.04))
                cy = h - target_h
                canvas.alpha_composite(char_img, dest=(cx, cy))
                break

    title_raw = str(row.get("标题文字", "")).strip()
    if title_raw:
        draw = ImageDraw.Draw(canvas)
        font_lg = get_chinese_font(int(h * 0.068))
        font_sub = get_chinese_font(int(h * 0.035))
        parts = title_raw.split("|")
        tx = int(w * 0.08)
        ty = int(h * 0.08)

        cur_x = tx
        for token in re.split(r"(\[.*?\])", parts[0]):
            if not token:
                continue
            if token.startswith("[") and token.endswith("]"):
                clean_t = token[1:-1]
                col = (250, 204, 21)
            else:
                clean_t = token
                col = (255, 255, 255)
            draw.text((cur_x, ty), clean_t, fill=col, font=font_lg)
            bbox = draw.textbbox((cur_x, ty), clean_t, font=font_lg)
            cur_x = bbox[2] + 4

        if len(parts) > 1 and parts[1].strip():
            draw.text((tx, ty + int(h * 0.085)), parts[1].strip(), fill=(180, 195, 215), font=font_sub)

    out_buf = BytesIO()
    canvas.convert("RGB").save(out_buf, format="JPEG", quality=90)
    return out_buf.getvalue()


import os, re

MEDIA_CACHE_DIR = os.path.join(os.getcwd(), "media_cache")
os.makedirs(MEDIA_CACHE_DIR, exist_ok=True)

def _save_bg_disk(idx: int, data):
    path = os.path.join(MEDIA_CACHE_DIR, f"bg_{idx}.bin")
    if data:
        with open(path, "wb") as f:
            f.write(data)
    elif os.path.exists(path):
        os.remove(path)

def _save_vid_disk(idx: int, data):
    path = os.path.join(MEDIA_CACHE_DIR, f"vid_{idx}.mp4")
    if data:
        with open(path, "wb") as f:
            f.write(data)
    elif os.path.exists(path):
        os.remove(path)

def _load_disk_cache_once():
    import streamlit as st
    if st.session_state.get("_disk_cache_loaded"):
        return
    st.session_state.setdefault("bg_raw_cache", {})
    st.session_state.setdefault("px_video_cache", {})
    st.session_state.setdefault("scene_cache_meta", {})
    meta_path = os.path.join(MEDIA_CACHE_DIR, "scene_cache_meta.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as mf:
                saved_meta = json.load(mf)
            if isinstance(saved_meta, dict):
                st.session_state["scene_cache_meta"].update({int(k): v for k, v in saved_meta.items() if str(k).isdigit() and isinstance(v, dict)})
        except Exception:
            pass
    for fn in os.listdir(MEDIA_CACHE_DIR):
        m_bg = re.match(r"^bg_(\d+)\.bin$", fn)
        if m_bg:
            with open(os.path.join(MEDIA_CACHE_DIR, fn), "rb") as f:
                st.session_state["bg_raw_cache"].setdefault(int(m_bg.group(1)), f.read())
        m_vid = re.match(r"^vid_(\d+)\.mp4$", fn)
        if m_vid:
            with open(os.path.join(MEDIA_CACHE_DIR, fn), "rb") as f:
                st.session_state["px_video_cache"].setdefault(int(m_vid.group(1)), f.read())
    st.session_state["_disk_cache_loaded"] = True

_load_disk_cache_once()

def _record_scene_cache_meta(idx: int, row: dict, bg_prompt: str | None = None, source: str = "page1"):
    """记录第一页媒体缓存对应的 Google 表格镜头序号；不改变原有 bytes 缓存结构。"""
    raw_seq = str(row.get("序号", idx + 1)).strip() or str(idx + 1)
    try:
        if float(raw_seq).is_integer():
            raw_seq = str(int(float(raw_seq)))
    except (TypeError, ValueError):
        pass
    prompt = str(bg_prompt if bg_prompt is not None else row.get("背景提示词", "") or "").strip()
    meta = st.session_state.setdefault("scene_cache_meta", {})
    meta[int(idx)] = {
        "seq": raw_seq,
        "bg_prompt": prompt,
        "source": source,
        "updated_at": time.time(),
    }
    # 只持久化小型索引元数据，不复制图片/视频字节；媒体本身仍沿用原来的缓存和磁盘逻辑。
    meta_path = os.path.join(MEDIA_CACHE_DIR, "scene_cache_meta.json")
    temp_path = meta_path + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as mf:
            json.dump(meta, mf, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_path, meta_path)
    except OSError:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass


def generate_single_scene_bg(idx: int, bg_prompt: str, ms_model: str, ms_key: str, px_key: str, ms_size: str, px_orient: str, pick_offset: int = 0):
    """根据前缀自动路由：dark_grid / px:视频检索 / 魔搭AI生图"""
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

# ⬆️ 手动上传图片视频

def _extract_first_frame_png(video_bytes: bytes) -> bytes | None:
    """用 ffmpeg 截取上传视频的第 1 帧作为静态预览底图"""
    in_path = out_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fin:
            fin.write(video_bytes)
            in_path = fin.name
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fout:
            out_path = fout.name
        cmd = [
            "ffmpeg", "-y", "-i", in_path,
            "-frames:v", "1", "-f", "image2", out_path
        ]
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
    """将本地上传的图片或视频写入缓存和磁盘，并立即生成合成预览"""
    raw_bytes = uploaded_file.getvalue()
    fname = uploaded_file.name.lower()

    if fname.endswith((".mp4", ".mov", ".webm", ".mkv")):
        # 上传视频：存入视频缓存，抽第 1 帧做背景预览图（供叠加文字/图表和微动工坊用）
        st.session_state["px_video_cache"][idx] = raw_bytes
        _save_vid_disk(idx, raw_bytes)
        frame_bytes = _extract_first_frame_png(raw_bytes)
        st.session_state["bg_raw_cache"][idx] = frame_bytes
        _save_bg_disk(idx, frame_bytes)
        st.session_state["visual_cache"][idx] = compose_motion_frame(updated_row, frame_bytes, target_size)
    else:
        # 上传图片：统一转为标准 PNG 避免透明通道/CMYK 兼容问题，并清空该镜旧视频
        buf = BytesIO()
        Image.open(BytesIO(raw_bytes)).convert("RGB").save(buf, format="PNG")
        img_bytes = buf.getvalue()
        st.session_state["bg_raw_cache"][idx] = img_bytes
        st.session_state["px_video_cache"].pop(idx, None)
        _save_bg_disk(idx, img_bytes)
        _save_vid_disk(idx, None)
        st.session_state["visual_cache"][idx] = compose_motion_frame(updated_row, img_bytes, target_size)       
# 图片动画===================================================================
def _bilinear_sample(img_f: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    """纯 NumPy 双线性插值采样（抗锯齿、零额外依赖）"""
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
    """在背景缩略图上实时绘制半透明红色选区，方便精准定位手部/飘带/茶烟"""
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
    """零依赖防扭曲微动引擎：支持自由涂抹多选区/线条/圆圈，自动高斯羽化无硬边"""
    w = (size[0] // 2) * 2
    h = (size[1] // 2) * 2
    base_img = Image.open(BytesIO(bg_bytes)).convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
    base_arr = np.array(base_img, dtype=np.uint8)

    if mask_rgba is not None and int(mask_rgba[:, :, 3].max()) > 10:
        # 将任意涂抹转为平滑羽化遮罩，并自动裁剪到最小外接框以保持高速渲染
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
        # 兼容兜底：未传涂抹数据时沿用传统滑块椭圆选区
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

    # 全域均匀上升茶烟低分网格（支持分散多处同时出烟，不受中心偏置限制）
    gw, gh = 96, 96
    vg, ug = np.mgrid[0:gh, 0:gw].astype(np.float32)
    ug = ug / (gw - 1.0)
    vg = vg / (gh - 1.0)
    ax_f = float(np.clip(rw / max(1.0, rh), 0.6, 2.2))

    # 浮尘粒子仅在涂抹有效区内生成（多处分散点涂时粒子精准聚集在涂抹处）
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
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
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
                v_hi = (
                    np.asarray(
                        Image.fromarray(v_u8, mode="L").resize((rw, rh), Image.Resampling.BICUBIC),
                        dtype=np.float32,
                    )
                    / 255.0
                )
                alpha = np.clip(v_hi * custom_mask * (0.14 + 0.44 * s_norm), 0.0, 0.68)[..., None]
                warped = roi_f + (255.0 - roi_f) * steam_tint * alpha

            elif mode == "glow":
                flicker = (
                    0.55
                    + 0.25 * np.sin(phase)
                    + 0.13 * np.sin(2.0 * phase + 1.1)
                    + 0.07 * np.cos(3.0 * phase + 0.4)
                )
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
                        dust_layer[dy0:dy1, dx0:dx1] += (
                            st_k[sy0 : sy0 + (dy1 - dy0), sx0 : sx0 + (dx1 - dx0)]
                            * (fade * mote_alpha[i])
                        )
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
                    (w, h),
                    Image.Transform.AFFINE,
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
MODELSCOPE_KEY = get_secret_multi(["MODELSCOPE_API_KEY", "MODELSCOPE_TOKEN", "modelscope_api_key", "MODELSCOPE_KEY"])
PEXELS_KEY = get_secret_multi(["PIXABAY_API_KEY", "PIXABAY_KEY", "PEXELS_API_KEY", "PX_API_KEY"])

for _k in ("bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "scene_cache_meta"):
    _existing_cache = st.session_state.get(_k)
    if isinstance(_existing_cache, dict):
        _store[_k] = _existing_cache
    else:
        st.session_state[_k] = _store[_k]

with st.sidebar:
    st.header("📊 Google 表格数据")
    st.link_button("🔗 打开 Google 表格编辑", SHEET_EDIT_URL, use_container_width=True)
    with st.expander("📋 表格实时预览（可切换查看）", expanded=True):
        st.components.v1.iframe(SHEET_EMBED_URL, height=580, scrolling=True)

# ==============================================================================
# 🖥️ 【主界面渲染区】
# ==============================================================================
st.title("🎬 Auto Video Studio")
st.divider()

# ------------------------------------------------------------------------------
# 第一部分：草稿解析 -> 写入 motion-Script
# ------------------------------------------------------------------------------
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

if st.button("🚀 解析并追加写入 motion-Script", type="primary", use_container_width=True):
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

# ------------------------------------------------------------------------------
# 第二部分：视觉画面生成与单镜预览（魔搭生图 + Pexels视频 + 图表立绘合成）
# ------------------------------------------------------------------------------
h_c1, h_c2 = st.columns([4, 1])
with h_c1:
    st.subheader("2. 视觉画面生成与单镜确认（AI 插画 / Pexels 实拍视频 + 图表合成）")
with h_c2:
    if st.button("🔄 同步表格信息", use_container_width=True):
        # 1. 强制刷新：用时间戳生成新缓存键，100% 重新读取表格，不走旧缓存
        refresh_token = int(time.time() * 1000)
        fresh_records = fetch_motion_records(refresh_token)

        # 2. 更新会话与跨页面共享的分镜数据
        st.session_state["script_data"] = fresh_records
        st.session_state["shared_script_df"] = pd.DataFrame(fresh_records)
        _store["script_data"] = fresh_records

        # 3. 主动覆盖所有编辑框为最新表格值（不删除、不触碰任何素材缓存）
        for idx, row in enumerate(fresh_records):
            st.session_state[f"edit_bg_{idx}"]    = str(row.get("背景提示词", "dark_grid"))
            st.session_state[f"edit_ctype_{idx}"] = str(row.get("图表类型", "none"))
            st.session_state[f"edit_cdata_{idx}"] = str(row.get("图表数据", ""))
            st.session_state[f"edit_char_{idx}"]  = str(row.get("出场人物", ""))
            st.session_state[f"edit_cpos_{idx}"]  = str(row.get("人物位置", "none"))
            st.session_state[f"edit_title_{idx}"] = str(row.get("标题文字", ""))

        # 4. 标记：用最新文字/图表重新合成预览图（底图、视频素材完全保留）
        st.session_state["_refresh_visual_after_sheet_sync"] = True

        # 5. 重渲染页面生效
        st.rerun()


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
    st.session_state["script_data"] = motion_records
    st.session_state["shared_script_df"] = pd.DataFrame(motion_records)
    _store["script_data"] = motion_records

    # 同步表格后，使用最新文字内容重新合成已有预览
    # 只更新 visual_cache，不删除或修改原始图片、视频素材
    if st.session_state.pop("_refresh_visual_after_sheet_sync", False):
        for idx, row in enumerate(motion_records):
            if idx in st.session_state["visual_cache"]:
                st.session_state["visual_cache"][idx] = compose_motion_frame(
                    row,
                    st.session_state["bg_raw_cache"].get(idx),
                    target_size,
                )

    if motion_records:
        # 兼容升级前已存在的媒体缓存：按第一页原本使用的 0-based 行索引补建序号锚点。
        # 若历史表格顺序曾变化，Render 会显示“旧缓存行号映射”，需要逐镜看缩略图/指纹确认。
        _meta_now = st.session_state.setdefault("scene_cache_meta", {})
        for _idx, _row in enumerate(motion_records):
            if _idx not in _meta_now and (
                st.session_state["bg_raw_cache"].get(_idx)
                or st.session_state["px_video_cache"].get(_idx)
            ):
                _record_scene_cache_meta(
                    _idx,
                    _row,
                    _row.get("背景提示词", ""),
                    "legacy_cache_current_row_order",
                )

        if st.button(f"🎨 一键生成全部 {len(motion_records)} 个镜头的素材与合成预览", type="primary", use_container_width=True):
            progress = st.progress(0)
            status = st.empty()
            for idx, row in enumerate(motion_records):
                seq = row.get("序号", idx + 1)
                bg_prompt = st.session_state.get(f"edit_bg_{idx}", str(row.get("背景提示词", "dark_grid"))).strip()
                status.info(f"正在处理第 {idx + 1}/{len(motion_records)} 镜（序号 {seq}）...")

                try:
                    offset = st.session_state["px_offset_map"].get(idx, 0)
                    generate_single_scene_bg(
                        idx, bg_prompt, chosen_ms_model, MODELSCOPE_KEY, PEXELS_KEY, ms_size_str, px_orient_str, offset
                    )
                    _source_kind = "px_video" if bg_prompt.lower().startswith(("px:", "px：")) else ("dark_grid" if bg_prompt.lower() == "dark_grid" or not bg_prompt else "generated_image")
                    _record_scene_cache_meta(idx, row, bg_prompt, _source_kind)

                    latest_row = dict(row)
                    latest_row["背景提示词"] = bg_prompt
                    latest_row["图表类型"] = st.session_state.get(f"edit_ctype_{idx}", row.get("图表类型", "none"))
                    latest_row["图表数据"] = st.session_state.get(f"edit_cdata_{idx}", row.get("图表数据", ""))
                    latest_row["出场人物"] = st.session_state.get(f"edit_char_{idx}", row.get("出场人物", ""))
                    latest_row["人物位置"] = st.session_state.get(f"edit_cpos_{idx}", row.get("人物位置", "none"))
                    latest_row["标题文字"] = st.session_state.get(f"edit_title_{idx}", row.get("标题文字", ""))

                    comp_bytes = compose_motion_frame(latest_row, st.session_state["bg_raw_cache"].get(idx), target_size)
                    st.session_state["visual_cache"][idx] = comp_bytes
                except Exception as e:
                    st.error(f"第 {seq} 镜处理失败：{e}")

                progress.progress((idx + 1) / len(motion_records))
            status.success("全部镜头素材与预览生成完毕！请逐镜检查，不满意可单独修改重做。")

        st.markdown("---")
        for idx, row in enumerate(motion_records):
            seq = str(row.get("序号", idx + 1)).strip()
            desc = str(row.get("片段", "")).strip()
            has_img = idx in st.session_state["visual_cache"]
            has_vid = idx in st.session_state["px_video_cache"]
            badge = "🎬 已加载素材" if has_vid else ("✅ 已生成画面预览" if has_img else "⚪ 待生成素材")

            with st.expander(f"🎞️ 镜头 {seq} ｜ {desc} ｜ {badge}", expanded=True):
                col_prev, col_ctrl = st.columns([1.3, 1.7])

                with col_prev:
                    if has_img:
                        st.image(st.session_state["visual_cache"][idx], use_container_width=True)
                        if has_vid:
                            with st.expander("▶️ 播放当前动态背景视频片段", expanded=False):
                                st.video(st.session_state["px_video_cache"][idx])
                                if st.button("↩️ 还原为静态背景图", key=f"undo_vid_{idx}", use_container_width=True):
                                    st.session_state["px_video_cache"].pop(idx, None)
                                    st.rerun()

                        raw_bg_bytes = st.session_state["bg_raw_cache"].get(idx)
                        if raw_bg_bytes:
                            if st.toggle("✨ 电影感局部微动工坊（自由涂抹 · 零扭曲）", value=False, key=f"open_motion_{idx}"):
                                mask_rgba = None
                                x_rng, y_rng = (36, 62), (35, 68)

                                if HAS_CANVAS:
                                    b_c1, b_c2 = st.columns([1.2, 1])
                                    with b_c1:
                                        tool_map = {
                                            "freedraw": "🖌️ 自由涂抹（画线/多处点涂）",
                                        }
                                        draw_tool = st.selectbox(
                                            "涂抹工具",
                                            list(tool_map.keys()),
                                            format_func=lambda k: tool_map[k],
                                            key=f"mtool_{idx}",
                                        )
                                    with b_c2:
                                        brush_w = st.slider("画笔粗细", 10, 80, 32, key=f"mbrush_{idx}")

                                    cw, ch = (400, 225) if is_landscape else (240, 426)
                                    canvas_bg = Image.open(BytesIO(raw_bg_bytes)).convert("RGB").resize((cw, ch), Image.Resampling.LANCZOS)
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
                                    st.info("未检测到画板组件，已自动回退为滑块选区（安装 `pip install streamlit-drawable-canvas-fix` 开启自由涂抹）。")
                                    m_c1, m_c2 = st.columns(2)
                                    with m_c1:
                                        x_rng = st.slider("左右范围 (%)", 0, 100, (36, 62), key=f"mx_{idx}")
                                    with m_c2:
                                        y_rng = st.slider("上下范围 (%)", 0, 100, (35, 68), key=f"my_{idx}")
                                    zone_jpg = draw_motion_zone_preview(raw_bg_bytes, x_rng, y_rng, is_landscape=is_landscape)
                                    st.image(zone_jpg, caption="红圈为特效生效区", use_container_width=True)

                                mode_map = {
                                    "steam": "🍵热气袅袅",
                                    "glow": "🏮烛火暖光",
                                    "dust": "✨金色浮尘",
                                    "gentle_wave": "🍃极柔微风",
                                }
                                m_c3, m_c4 = st.columns([1.45, 1])
                                with m_c3:
                                    m_mode = st.selectbox(
                                        "特效类型",
                                        list(mode_map.keys()),
                                        format_func=lambda k: mode_map[k],
                                        key=f"mmode_{idx}",
                                    )
                                with m_c4:
                                    m_str = st.slider("特效强度", 1, 10, 6, key=f"mstr_{idx}")

                                use_breathe = st.checkbox(
                                    "🎥叠加极缓微推拉运镜",
                                    value=False,
                                    key=f"mbreathe_{idx}",
                                )

                                if st.button("⚡ 生成微动并自动回传背景", key=f"gen_anim_{idx}", type="primary", use_container_width=True):
                                    if HAS_CANVAS and (mask_rgba is None or int(mask_rgba[:, :, 3].max()) <= 10):
                                        st.warning("请先用鼠标在上方图片里涂抹至少一处区域。")
                                    else:
                                        with st.spinner("正在渲染 4 秒无缝微动循环..."):
                                            try:
                                                mp4_bytes = generate_flash_micro_motion_mp4(
                                                    raw_bg_bytes,
                                                    x_rng,
                                                    y_rng,
                                                    mode=m_mode,
                                                    strength=int(m_str),
                                                    camera_breathe=use_breathe,
                                                    dur=4.0,
                                                    size=target_size,
                                                    mask_rgba=mask_rgba,
                                                )
                                                st.session_state["px_video_cache"][idx] = mp4_bytes
                                                _record_scene_cache_meta(idx, row, row.get("背景提示词", ""), "micro_motion_video")
                                                st.success("✅ 已自动回传！展开上方「播放当前动态背景」即可预览。")
                                                time.sleep(0.5)
                                                st.rerun()
                                            except Exception as e:
                                                st.error(f"微动生成失败：{e}")
                    else:
                        st.info("尚未生成此镜素材，点击右侧按钮生成预览。")

                with col_ctrl:
                    new_bg = st.text_area(
                        "背景提示词（支持 dark_grid / px:英文关键词 / 中文插画描述）",
                        value=str(row.get("背景提示词", "dark_grid")),
                        height=68,
                        key=f"edit_bg_{idx}",
                    )
                    c_a, c_b = st.columns(2)
                    with c_a:
                        ctype_opts = ["none", "timeline", "card", "bar", "line", "bubble"]
                        cur_ct = str(row.get("图表类型", "none")).strip()
                        ct_idx = ctype_opts.index(cur_ct) if cur_ct in ctype_opts else 0
                        new_ct = st.selectbox("图表类型", ctype_opts, index=ct_idx, key=f"edit_ctype_{idx}")
                    with c_b:
                        new_cd = st.text_input("图表数据 / 气泡文字", value=str(row.get("图表数据", "")), key=f"edit_cdata_{idx}")

                    c_c, c_d = st.columns(2)
                    with c_c:
                        char_opts = [""] + char_list
                        cur_ch = str(row.get("出场人物", "")).strip()
                        ch_idx = char_opts.index(cur_ch) if cur_ch in char_opts else 0
                        new_ch = st.selectbox("出场人物", char_opts, index=ch_idx, key=f"edit_char_{idx}")
                    with c_d:
                        pos_opts = ["none", "right", "left"]
                        cur_pos = str(row.get("人物位置", "none")).strip()
                        pos_idx = pos_opts.index(cur_pos) if cur_pos in pos_opts else 0
                        new_pos = st.selectbox("人物位置", pos_opts, index=pos_idx, key=f"edit_cpos_{idx}")

                    new_title = st.text_input("屏幕标题文字（支持 | 分行和 [关键词] 高亮）", value=str(row.get("标题文字", "")), key=f"edit_title_{idx}")
                    st.caption(f"🎙️ 对应旁白：{row.get('配音文字', '')}")

                    b_regen_all, b_recomp = st.columns(2)
                    with b_regen_all:
                        btn_label = "🔄 重搜/换一个背景视频" if new_bg.strip().lower().startswith(("px:", "px：")) else "🔄 重绘 AI 背景并合成"
                        if st.button(btn_label, key=f"regen_bg_{idx}", use_container_width=True):
                            with st.spinner(f"正在更新镜头 {seq} 的底层素材..."):
                                try:
                # 强制从 session_state 读取最新编辑值，彻底避开组件渲染顺序问题
                                    cur_bg    = st.session_state.get(f"edit_bg_{idx}",    str(row.get("背景提示词", "dark_grid")))
                                    cur_ct    = st.session_state.get(f"edit_ctype_{idx}", str(row.get("图表类型", "none")))
                                    cur_cdata = st.session_state.get(f"edit_cdata_{idx}", str(row.get("图表数据", "")))
                                    cur_char  = st.session_state.get(f"edit_char_{idx}",  str(row.get("出场人物", "")))
                                    cur_cpos  = st.session_state.get(f"edit_cpos_{idx}",  str(row.get("人物位置", "none")))
                                    cur_title = st.session_state.get(f"edit_title_{idx}", str(row.get("标题文字", "")))

                # 加固偏移量计数，确保每次换一个都稳定递增
                                    st.session_state.setdefault("px_offset_map", {})
                                    next_offset = st.session_state["px_offset_map"].get(idx, 0) + 1
                                    st.session_state["px_offset_map"][idx] = next_offset

                # 重新生成底层素材
                                    generate_single_scene_bg(
                                        idx, cur_bg, chosen_ms_model, MODELSCOPE_KEY, PEXELS_KEY, ms_size_str, px_orient_str, next_offset
                                    )
                                    _record_scene_cache_meta(
                                        idx, row, cur_bg,
                                        "regenerated_px_video" if cur_bg.lower().startswith(("px:", "px：")) else "regenerated_image"
                                    )

                # 用最新素材+最新文字重新合成预览，强制写入缓存
                                    updated_row = {
                                        "背景提示词": cur_bg,
                                        "图表类型": cur_ct,
                                        "图表数据": cur_cdata,
                                        "出场人物": cur_char,
                                        "人物位置": cur_cpos,
                                        "标题文字": cur_title,
                                    }
                                    st.session_state["visual_cache"][idx] = compose_motion_frame(
                                        updated_row, st.session_state["bg_raw_cache"].get(idx), target_size
                                    )

                                    st.toast(f"✅ 镜头 {seq} 背景素材已更新")
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"更新素材失败：{e}")

                    with b_recomp:
                        if st.button("⚡ 仅刷新文字/图表排版", key=f"recomp_{idx}", use_container_width=True):
        # 同样强制读 session_state 最新值
                            cur_bg    = st.session_state.get(f"edit_bg_{idx}",    str(row.get("背景提示词", "dark_grid")))
                            cur_ct    = st.session_state.get(f"edit_ctype_{idx}", str(row.get("图表类型", "none")))
                            cur_cdata = st.session_state.get(f"edit_cdata_{idx}", str(row.get("图表数据", "")))
                            cur_char  = st.session_state.get(f"edit_char_{idx}",  str(row.get("出场人物", "")))
                            cur_cpos  = st.session_state.get(f"edit_cpos_{idx}",  str(row.get("人物位置", "none")))
                            cur_title = st.session_state.get(f"edit_title_{idx}", str(row.get("标题文字", "")))

                            updated_row = {
                                "背景提示词": cur_bg,
                                "图表类型": cur_ct,
                                "图表数据": cur_cdata,
                                "出场人物": cur_char,
                                "人物位置": cur_cpos,
                                "标题文字": cur_title,
                            }
                            st.session_state["visual_cache"][idx] = compose_motion_frame(
                                updated_row, st.session_state["bg_raw_cache"].get(idx), target_size
                            )
                            st.toast(f"✅ 镜头 {seq} 排版已刷新")
                            st.rerun()

                    with st.expander("📤 手动上传本地图片 / 视频替换本镜背景", expanded=False):
                        uploaded_media = st.file_uploader(
                            "支持 PNG/JPG/WEBP 图片或 MP4/MOV/WEBM 视频（建议 30MB 以内）",
                            type=["png", "jpg", "jpeg", "webp", "mp4", "mov", "webm", "mkv"],
                            key=f"custom_upload_{idx}",
                        )
                        if uploaded_media is not None:
                            _uploaded_bytes_for_sig = uploaded_media.getvalue()
                            file_sig = hashlib.sha256(_uploaded_bytes_for_sig).hexdigest()
                            if st.session_state.get(f"_upload_sig_{idx}") != file_sig:
                                with st.spinner(f"正在导入镜头 {seq} 的自定义素材..."):
                                    try:
                                        updated_row = {
                                            "背景提示词": new_bg,
                                            "图表类型": new_ct,
                                            "图表数据": new_cd,
                                            "出场人物": new_ch,
                                            "人物位置": new_pos,
                                            "标题文字": new_title,
                                        }
                                        apply_uploaded_scene_media(idx, updated_row, uploaded_media, target_size)
                                        _upload_kind = "uploaded_video" if uploaded_media.name.lower().endswith((".mp4", ".mov", ".webm", ".mkv")) else "uploaded_image"
                                        _record_scene_cache_meta(idx, row, new_bg, _upload_kind)
                                        st.session_state[f"_upload_sig_{idx}"] = file_sig
                                        st.rerun()
                                    except Exception as e:
                                        st.error(f"导入失败：{e}")
                        else:
                            st.session_state.pop(f"_upload_sig_{idx}", None)
        if len(st.session_state["visual_cache"]) == len(motion_records):
            st.success("🎉 所有分镜画面与视频素材已全部缓存就绪！请前往左侧边栏 **`voice`** 页面生成配音。")
    else:
        st.info("`motion-Script` 表格当前为空，请在上方输入草稿文案并点击解析。")
except Exception as e:
    st.error(f"读取 `motion-Script` 表格失败：{e}")
