import streamlit as st

st.set_page_config(
    page_title="Auto Video Studio",
    page_icon="🎬",
    layout="wide",
    initial_sidebar_state="expanded",
)

from io import BytesIO
import json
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
            if fname.lower().endswith((".png", ".webp")):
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


@st.cache_data(ttl=10)
def fetch_motion_records():
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    try:
        ws = sh.worksheet(TAB_NAME_MOTION)
        return safe_get_sheet_records(ws)
    except Exception:
        return []


def clear_motion_sheet():
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    try:
        ws = sh.worksheet(TAB_NAME_MOTION)
        ws.clear()
        ws.append_row(MOTION_HEADERS)
    except Exception:
        ws = sh.add_worksheet(title=TAB_NAME_MOTION, rows="100", cols="20")
        ws.append_row(MOTION_HEADERS)
    fetch_motion_records.clear()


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
    """检索 Pexels 视频，返回 (mp4_bytes, first_frame_jpg_bytes)"""
    clean_query = re.sub(r"^px\s*[:：]\s*", "", query.strip(), flags=re.IGNORECASE)
    url = "https://api.pexels.com/videos/search"
    headers = {"Authorization": api_key}
    params = {
        "query": clean_query,
        "orientation": orientation,
        "size": "medium",
        "per_page": 8,
    }
    resp = requests.get(url, headers=headers, params=params, timeout=25)
    if resp.status_code != 200:
        raise RuntimeError(f"Pexels 接口报错 ({resp.status_code}): {resp.text}")

    videos = resp.json().get("videos", [])
    if not videos:
        raise RuntimeError(f"Pexels 未检索到关键词 '{clean_query}' 的相关视频，请换个英文词重试。")

    chosen_video = videos[pick_offset % len(videos)]
    video_files = chosen_video.get("video_files", [])
    mp4_files = [vf for vf in video_files if vf.get("file_type") == "video/mp4" and vf.get("link")]
    if not mp4_files:
        raise RuntimeError("所选 Pexels 条目无可用 MP4 链接")

    # 优先挑选宽度在 720~1280 之间的高清流，兼顾清晰度与云端下载速度
    mp4_files.sort(key=lambda x: abs((x.get("width") or 1280) - 1280))
    download_url = mp4_files[0]["link"]

    vid_resp = requests.get(download_url, timeout=45)
    if vid_resp.status_code != 200:
        raise RuntimeError("Pexels 视频文件下载失败")

    mp4_bytes = vid_resp.content
    try:
        frame_bytes = extract_first_frame_ffmpeg(mp4_bytes)
    except Exception:
        # 若抽帧异常，兜底下载 Pexels 自带的视频封面图
        thumb_url = chosen_video.get("image", "")
        frame_bytes = requests.get(thumb_url, timeout=20).content if thumb_url else b""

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
        for ext in (".png", ".webp"):
            c_file = os.path.join(CHARACTER_DIR, c_name.strip(), f"{c_expr.strip()}{ext}")
            if os.path.exists(c_file):
                char_img = Image.open(c_file).convert("RGBA")
                target_h = int(h * 0.72)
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
        font_lg = get_chinese_font(int(h * 0.062))
        font_sub = get_chinese_font(int(h * 0.034))
        parts = title_raw.split("|")
        tx = int(w * 0.34) if char_pos == "left" else int(w * 0.07)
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


def generate_single_scene_bg(idx: int, bg_prompt: str, ms_model: str, ms_key: str, px_key: str, ms_size: str, px_orient: str, pick_offset: int = 0):
    """根据前缀自动路由：dark_grid / px:视频检索 / 魔搭AI生图"""
    clean_p = bg_prompt.strip()
    if not clean_p or clean_p == "dark_grid":
        st.session_state["bg_raw_cache"][idx] = None
        st.session_state["px_video_cache"].pop(idx, None)
        return

    if clean_p.lower().startswith(("px:", "px：")):
        if not px_key:
            raise RuntimeError("未检测到 Pexels API Key（请在 Secrets 中配置 PEXELS_API_KEY）")
        mp4_bytes, frame_bytes = fetch_pexels_video(clean_p, px_key, orientation=px_orient, pick_offset=pick_offset)
        st.session_state["px_video_cache"][idx] = mp4_bytes
        st.session_state["bg_raw_cache"][idx] = frame_bytes if frame_bytes else None
    else:
        if not ms_key:
            raise RuntimeError("未检测到魔搭 API Key（请在 Secrets 中配置 MODELSCOPE_API_KEY）")
        raw_bg = call_modelscope_image(clean_p, ms_model, ms_key, ms_size)
        st.session_state["bg_raw_cache"][idx] = raw_bg
        st.session_state["px_video_cache"].pop(idx, None)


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
PEXELS_KEY = get_secret_multi(["PEXELS_API_KEY", "PEXELS_KEY", "pexels_api_key", "PX_API_KEY"])

if "bg_raw_cache" not in st.session_state:
    st.session_state["bg_raw_cache"] = {}
if "px_video_cache" not in st.session_state:
    st.session_state["px_video_cache"] = {}
if "px_offset_map" not in st.session_state:
    st.session_state["px_offset_map"] = {}
if "visual_cache" not in st.session_state:
    st.session_state["visual_cache"] = {}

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

col_run, col_clear = st.columns([3, 1])
with col_run:
    if st.button("🚀 解析并写入 motion-Script", type="primary", use_container_width=True):
        if raw_story.strip():
            try:
                process_and_append_motion(raw_story, current_prompt_text, selected_model)
                st.session_state["bg_raw_cache"] = {}
                st.session_state["px_video_cache"] = {}
                st.session_state["px_offset_map"] = {}
                st.session_state["visual_cache"] = {}
                st.success("✅ 拆解完成！请在下方第 2 步生成并确认各分镜视觉画面。")
                time.sleep(0.8)
                st.rerun()
            except Exception as e:
                st.error(f"解析失败：{e}")
        else:
            st.warning("请先输入草稿文案。")

with col_clear:
    if st.button("🗑️ 清空并重置表头", use_container_width=True):
        try:
            clear_motion_sheet()
            st.session_state["bg_raw_cache"] = {}
            st.session_state["px_video_cache"] = {}
            st.session_state["px_offset_map"] = {}
            st.session_state["visual_cache"] = {}
            st.toast("已清空并重置 motion-Script 表头")
            time.sleep(0.5)
            st.rerun()
        except Exception as e:
            st.error(f"清空失败：{e}")

st.divider()

# ------------------------------------------------------------------------------
# 第二部分：视觉画面生成与单镜预览（魔搭生图 + Pexels视频 + 图表立绘合成）
# ------------------------------------------------------------------------------
h_c1, h_c2 = st.columns([4, 1])
with h_c1:
    st.subheader("2. 视觉画面生成与单镜确认（AI 插画 / Pexels 实拍视频 + 图表合成）")
with h_c2:
    if st.button("🔄 同步最新表格", use_container_width=True):
        fetch_motion_records.clear()
        st.rerun()

k_c1, k_c2 = st.columns(2)
with k_c1:
    if MODELSCOPE_KEY:
        st.success("✅ 已连接魔搭（ModelScope）生图引擎")
    else:
        st.warning("⚠️ 未检测到 `MODELSCOPE_API_KEY`")
with k_c2:
    if PEXELS_KEY:
        st.success("✅ 已连接 Pexels（`px:`）实拍视频引擎")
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
    if motion_records:
        st.session_state["script_data"] = motion_records
        st.session_state["shared_script_df"] = pd.DataFrame(motion_records)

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
            badge = "🎬 已加载Pexels视频" if has_vid else ("✅ 已生成画面预览" if has_img else "⚪ 待生成素材")

            with st.expander(f"🎞️ 镜头 {seq} ｜ {desc} ｜ {badge}", expanded=True):
                col_prev, col_ctrl = st.columns([1.3, 1.7])

                with col_prev:
                    if has_img:
                        st.image(st.session_state["visual_cache"][idx], use_container_width=True)
                        if has_vid:
                            with st.expander("▶️ 播放原始 Pexels 背景视频片段", expanded=False):
                                st.video(st.session_state["px_video_cache"][idx])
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
                                    next_offset = st.session_state["px_offset_map"].get(idx, 0) + 1
                                    st.session_state["px_offset_map"][idx] = next_offset
                                    generate_single_scene_bg(
                                        idx, new_bg, chosen_ms_model, MODELSCOPE_KEY, PEXELS_KEY, ms_size_str, px_orient_str, next_offset
                                    )

                                    updated_row = {
                                        "背景提示词": new_bg,
                                        "图表类型": new_ct,
                                        "图表数据": new_cd,
                                        "出场人物": new_ch,
                                        "人物位置": new_pos,
                                        "标题文字": new_title,
                                    }
                                    st.session_state["visual_cache"][idx] = compose_motion_frame(
                                        updated_row, st.session_state["bg_raw_cache"].get(idx), target_size
                                    )
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"更新素材失败：{e}")

                    with b_recomp:
                        if st.button("⚡ 仅刷新文字/图表排版", key=f"recomp_{idx}", use_container_width=True):
                            updated_row = {
                                "背景提示词": new_bg,
                                "图表类型": new_ct,
                                "图表数据": new_cd,
                                "出场人物": new_ch,
                                "人物位置": new_pos,
                                "标题文字": new_title,
                            }
                            st.session_state["visual_cache"][idx] = compose_motion_frame(
                                updated_row, st.session_state["bg_raw_cache"].get(idx), target_size
                            )
                            st.rerun()

        if len(st.session_state["visual_cache"]) == len(motion_records):
            st.success("🎉 所有分镜画面与视频素材已全部缓存就绪！请前往左侧边栏 **`voice`** 页面生成配音。")
    else:
        st.info("`motion-Script` 表格当前为空，请在上方输入草稿文案并点击解析。")
except Exception as e:
    st.error(f"读取 `motion-Script` 表格失败：{e}")
