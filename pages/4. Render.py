from io import BytesIO
import json
import os
import re
import subprocess
import tempfile
import time
import wave
from google.oauth2.service_account import Credentials
import gspread
from PIL import Image, ImageDraw, ImageFont
import streamlit as st

st.set_page_config(page_title="全自动视频合成中心", page_icon="🎞️", layout="wide")
@st.cache_resource
def get_global_store() -> dict:
    return {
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


_store = get_global_store()
for _k, _v in _store.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v
# ==============================================================================
# ⚙️ 【全局配置区】
# ==============================================================================
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"
CHARACTER_DIR = os.path.join("assets", "characters")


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


def find_chinese_font_path() -> str | None:
    """递归扫描 assets/ 及根目录下的中文字体文件"""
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
# 🎨 【透明前景层绘制（供 Pixabay 动态视频叠加使用）】
# ==============================================================================
def render_transparent_fg_layer(row: dict, size=(1280, 720)) -> bytes:
    """生成透明底 PNG（仅包含中层图表 + 顶层人物立绘 + 标题大字），用于叠在动态视频上方"""
    w, h = size
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    char_pos = str(row.get("人物位置", "none")).strip().lower()
    chart_type = str(row.get("图表类型", "none")).strip().lower()
    chart_data = str(row.get("图表数据", "")).strip()

    font_md = get_chinese_font(int(h * 0.036))
    font_sm = get_chinese_font(int(h * 0.026))
    font_xs = get_chinese_font(int(h * 0.022))

    area_left = int(w * 0.34) if char_pos == "left" else int(w * 0.07)
    area_right = int(w * 0.66) if char_pos == "right" else int(w * 0.93)
    area_w = area_right - area_left

    if chart_type == "bubble" and chart_data:
        bx = int(w * 0.55) if char_pos != "right" else int(w * 0.12)
        by = int(h * 0.14)
        bw = max(260, len(chart_data) * int(h * 0.042) + 60)
        bh = int(h * 0.085)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=(217, 145, 38, 240))
        draw.text((bx + 30, by + int(bh * 0.24)), chart_data, fill=(255, 255, 255, 255), font=font_md)

    elif chart_type == "timeline" and chart_data:
        items = [seg.split(":", 1) for seg in chart_data.split("|") if ":" in seg]
        if items:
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
                    fill=(18, 25, 38, 210),
                    outline=(245, 166, 35, 180),
                    width=2,
                )
                draw.text((px - card_w // 2 + 12, cy + 48), desc.strip()[:10], fill=(241, 245, 249, 255), font=font_xs)

    elif chart_type == "card" and chart_data:
        cards = [seg.split(":", 1) for seg in chart_data.split("|") if ":" in seg]
        if cards:
            count = len(cards)
            gap = 24
            card_w = (area_w - gap * (count - 1)) // count
            card_top = int(h * 0.34)
            card_bottom = int(h * 0.80)
            for i, (c_title, c_body) in enumerate(cards):
                cx1 = area_left + i * (card_w + gap)
                cx2 = cx1 + card_w
                accent = (245, 166, 35, 235) if i == count - 1 else (56, 142, 245, 235)
                draw.rounded_rectangle([cx1, card_top, cx2, card_bottom], radius=16, fill=(15, 20, 30, 205), outline=accent, width=3)
                draw.rounded_rectangle([cx1, card_top, cx2, card_top + 68], radius=16, fill=accent)
                draw.text((cx1 + 20, card_top + 16), c_title.strip(), fill=(255, 255, 255, 255), font=font_sm)
                body_str = c_body.strip()
                line_len = max(6, (card_w - 40) // int(h * 0.028))
                wrapped = [body_str[j : j + line_len] for j in range(0, len(body_str), line_len)]
                ty = card_top + 100
                for w_line in wrapped[:5]:
                    draw.text((cx1 + 20, ty), w_line, fill=(235, 240, 248, 255), font=font_sm)
                    ty += int(h * 0.05)

    elif chart_type in ("bar", "line") and chart_data:
        pairs = []
        for seg in chart_data.split(","):
            if "=" in seg:
                k, v = seg.split("=", 1)
                num_match = re.search(r"[-+]?\d*\.?\d+", v)
                if num_match:
                    pairs.append((k.strip(), float(num_match.group()), v.strip()))
        if pairs:
            area_top = int(h * 0.34)
            area_bottom = int(h * 0.80)
            area_h = area_bottom - area_top
            draw.line([(area_left, area_bottom), (area_right, area_bottom)], fill=(180, 195, 215, 220), width=3)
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
                    draw.text((bx, area_bottom + 14), label, fill=(235, 240, 248, 255), font=font_sm)
            else:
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
                    draw.text((px - 35, area_bottom + 14), label, fill=(235, 240, 248, 255), font=font_sm)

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
            draw.text((tx, ty + int(h * 0.085)), parts[1].strip(), fill=(220, 230, 245), font=font_sub)

    out_buf = BytesIO()
    canvas.save(out_buf, format="PNG")
    return out_buf.getvalue()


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

        # 按中文标点切分为自然阅读短句
        raw_chunks = [c.strip() for c in re.split(r"[，。！？；：、,\.!\?;]+", text) if c.strip()]
        if not raw_chunks:
            raw_chunks = [text]

        # 过长单句按 16 字二次折行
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
# 🎬 【FFmpeg 视频与多轨音频合成引擎】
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
) -> bytes:
    w, h = size
    fps = 30

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []

        for i, sc in enumerate(scenes):
            dur = sc["duration"]
            status_box.info(f"🎬 正在渲染第 {i + 1}/{len(scenes)} 镜（时长 {dur:.2f}s）...")

            # 1. 准备本镜音轨（人声 + 可选音效混音）
            voice_path = os.path.join(tmpdir, f"voice_{i}.wav")
            with open(voice_path, "wb") as f:
                f.write(sc["voice_bytes"])

            mixed_audio_path = os.path.join(tmpdir, f"audio_{i}.wav")
            if sc.get("sfx_bytes") and sfx_volume > 0:
                sfx_path = os.path.join(tmpdir, f"sfx_{i}.audio")
                with open(sfx_path, "wb") as f:
                    f.write(sc["sfx_bytes"])
                # 将人声与音效混合，以人声时长为准截断/补齐
                run_ffmpeg([
                    "ffmpeg", "-y",
                    "-i", voice_path,
                    "-i", sfx_path,
                    "-filter_complex",
                    f"[0:a]aresample=44100,aformat=channel_layouts=stereo[v];"
                    f"[1:a]aresample=44100,aformat=channel_layouts=stereo,volume={sfx_volume}[s];"
                    f"[v][s]amix=inputs=2:duration=first:dropout_transition=2[out]",
                    "-map", "[out]",
                    "-t", f"{dur:.3f}",
                    mixed_audio_path,
                ])
            else:
                run_ffmpeg([
                    "ffmpeg", "-y",
                    "-i", voice_path,
                    "-ar", "44100", "-ac", "2",
                    "-t", f"{dur:.3f}",
                    mixed_audio_path,
                ])

            # 2. 渲染本镜视频画面（动态 Pixabay 视频 或 带缓动运镜的合成图）
            clip_out = os.path.join(tmpdir, f"clip_{i}.mp4")

            if sc.get("px_video_bytes"):
                raw_vid_path = os.path.join(tmpdir, f"px_{i}.mp4")
                fg_png_path = os.path.join(tmpdir, f"fg_{i}.png")
                with open(raw_vid_path, "wb") as f:
                    f.write(sc["px_video_bytes"])
                with open(fg_png_path, "wb") as f:
                    f.write(render_transparent_fg_layer(sc["row"], (w, h)))

                # 循环视频流 -> 裁剪缩放至目标尺寸 -> 压暗营造质感 -> 叠加透明前景层
                vf_str = (
                    f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},eq=brightness=-0.22:contrast=1.05,fps={fps}[bg];"
                    f"[bg][1:v]overlay=0:0,format=yuv420p[v]"
                )
                run_ffmpeg([
                    "ffmpeg", "-y",
                    "-stream_loop", "-1", "-i", raw_vid_path,
                    "-loop", "1", "-i", fg_png_path,
                    "-i", mixed_audio_path,
                    "-filter_complex", vf_str,
                    "-map", "[v]", "-map", "2:a",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{dur:.3f}",
                    clip_out,
                ])
            else:
                img_path = os.path.join(tmpdir, f"frame_{i}.jpg")
                with open(img_path, "wb") as f:
                    f.write(sc["visual_bytes"])

                if enable_ken_burns:
                    total_frames = max(1, int(dur * fps))
                    vf_str = (
                        f"scale={int(w * 1.15)}:{int(h * 1.15)},"
                        f"zoompan=z='min(zoom+0.0006,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s={w}x{h}:fps={fps},"
                        f"format=yuv420p"
                    )
                else:
                    vf_str = f"scale={w}:{h},fps={fps},format=yuv420p"

                run_ffmpeg([
                    "ffmpeg", "-y",
                    "-loop", "1", "-i", img_path,
                    "-i", mixed_audio_path,
                    "-vf", vf_str,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{dur:.3f}",
                    clip_out,
                ])

            clip_paths.append(clip_out)
            progress_bar.progress((i + 1) / (len(scenes) + 1))

        # 3. 拼接全片所有分镜
        status_box.info("🔗 正在无缝拼接全片分镜、叠加全局背景音乐与烧录硬字幕...")
        concat_txt = os.path.join(tmpdir, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for cp in clip_paths:
                f.write(f"file '{cp}'\n")

        merged_mp4 = os.path.join(tmpdir, "merged.mp4")
        run_ffmpeg([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-c", "copy",
            merged_mp4,
        ])

        total_dur = sum(s["duration"] for s in scenes)
        current_mp4 = merged_mp4

        # 4. 可选：混入全局背景音乐 BGM
        if bgm_bytes and bgm_volume > 0:
            bgm_path = os.path.join(tmpdir, "bgm.audio")
            with open(bgm_path, "wb") as f:
                f.write(bgm_bytes)
            bgm_mp4 = os.path.join(tmpdir, "with_bgm.mp4")
            fade_start = max(0.0, total_dur - 2.0)
            run_ffmpeg([
                "ffmpeg", "-y",
                "-i", current_mp4,
                "-stream_loop", "-1", "-i", bgm_path,
                "-filter_complex",
                f"[1:a]aresample=44100,volume={bgm_volume},afade=t=out:st={fade_start:.2f}:d=2.0[bgm];"
                f"[0:a][bgm]amix=inputs=2:duration=first[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total_dur:.3f}",
                bgm_mp4,
            ])
            current_mp4 = bgm_mp4

        # 5. 可选：烧录自动断句硬字幕
        final_mp4 = os.path.join(tmpdir, "final_output.mp4")
        if enable_subtitles:
            srt_path = os.path.join(tmpdir, "captions.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(build_srt_content(scenes))

            font_path = find_chinese_font_path()
            fonts_dir = os.path.dirname(font_path) if font_path else "assets"
            # 转义路径冒号与反斜杠适配 FFmpeg subtitles 滤镜
            esc_srt = srt_path.replace("\\", "/").replace(":", "\\:")
            esc_fdir = fonts_dir.replace("\\", "/").replace(":", "\\:")
            font_size = 18 if w >= h else 15
            style_str = (
                f"FontSize={font_size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                f"BackColour=&H66000000,BorderStyle=1,Outline=2,Shadow=1,MarginV=28"
            )
            run_ffmpeg([
                "ffmpeg", "-y",
                "-i", current_mp4,
                "-vf", f"subtitles='{esc_srt}':fontsdir='{esc_fdir}':force_style='{style_str}'",
                "-c:v", "libx264", "-preset", "fast", "-crf", "21",
                "-c:a", "copy",
                final_mp4,
            ])
        else:
            final_mp4 = current_mp4

        progress_bar.progress(1.0)
        with open(final_mp4, "rb") as f:
            return f.read()


# ==============================================================================
# 🖥️ 【UI 界面渲染】
# ==============================================================================
st.title("🎞️ 全自动视频合成中心（成片渲染）")
st.caption("自动整合第 1 页视觉画面/实拍视频、第 2 页精确配音、第 3 页环境音效与自动字幕，一键输出完整 MP4。")

# 读取当前脚本数据
records = st.session_state.get("script_data", [])
if not records:
    try:
        records = fetch_motion_records()
        st.session_state["script_data"] = records
    except Exception as e:
        st.error(f"未能加载分镜数据，请先在第一页解析草稿：{e}")

visual_cache = st.session_state.get("visual_cache", {})
px_video_cache = st.session_state.get("px_video_cache", {})
voice_cache = st.session_state.get("voice_cache", {})
sfx_final_cache = st.session_state.get("sfx_final_cache", {})

if not records:
    st.warning("当前暂无分镜数据，请先完成前面步骤。")
    st.stop()

# 1. 素材就绪状态总览
st.markdown("### 1. 全流程素材就绪检查")

ready_scenes = []
missing_visual = []
missing_voice = []

for idx, row in enumerate(records):
    seq = str(row.get("序号", idx + 1)).strip()
    has_vis = (idx in visual_cache) or (idx in px_video_cache)
    has_voi = idx in voice_cache

    if not has_vis:
        missing_visual.append(seq)
    if not has_voi:
        missing_voice.append(seq)

    # 确定单镜精确时长（优先取真实音频时长，其次取表格字段，默认 5s）
    if has_voi:
        dur = float(voice_cache[idx]["duration"])
        v_bytes = voice_cache[idx]["bytes"]
    else:
        try:
            dur = float(row.get("片段时长", 5.0))
        except (ValueError, TypeError):
            dur = 5.0
        dur = max(1.0, dur)
        v_bytes = create_silent_wav(dur)

    # 兜底黑底图（防止某镜漏生成直接报错）
    if idx in visual_cache:
        vis_bytes = visual_cache[idx]
    else:
        buf = BytesIO()
        Image.new("RGB", (1280, 720), (15, 20, 28)).save(buf, format="JPEG")
        vis_bytes = buf.getvalue()

    sfx_item = sfx_final_cache.get(idx)
    ready_scenes.append({
        "idx": idx,
        "seq": seq,
        "row": row,
        "duration": dur,
        "visual_bytes": vis_bytes,
        "px_video_bytes": px_video_cache.get(idx),
        "voice_bytes": v_bytes,
        "sfx_bytes": sfx_item["bytes"] if sfx_item else None,
        "voice_text": str(row.get("配音文字", "")).strip(),
    })

total_video_sec = sum(s["duration"] for s in ready_scenes)

m1, m2, m3, m4 = st.columns(4)
m1.metric("总分镜数", f"{len(ready_scenes)} 镜")
m2.metric("视觉画面就绪", f"{len(ready_scenes) - len(missing_visual)} / {len(ready_scenes)}")
m3.metric("精确配音就绪", f"{len(ready_scenes) - len(missing_voice)} / {len(ready_scenes)}")
m4.metric("成片预计总时长", f"{total_video_sec:.1f} 秒")

if missing_visual:
    st.warning(f"⚠️ 镜头 {', '.join(missing_visual)} 尚未在第一页生成画面预览（合成时将暂用黑底占位）。")
if missing_voice:
    st.warning(f"⚠️ 镜头 {', '.join(missing_voice)} 尚未在第二页生成配音（合成时将暂用静音填充）。")

# 2. 成片渲染参数配置
st.markdown("---")
st.markdown("### 2. 后期包装与混音参数")

c_set1, c_set2, c_set3 = st.columns(3)
with c_set1:
    res_choice = st.selectbox("输出分辨率比例", ["16:9 横屏 (1280x720)", "9:16 竖屏 (720x1280)"])
    out_size = (1280, 720) if "16:9" in res_choice else (720, 1280)
    enable_kb = st.checkbox("启用静态插画缓慢推进运镜 (Ken Burns)", value=True)
with c_set2:
    enable_sub = st.checkbox("自动切分并烧录中文字幕", value=True)
    sfx_vol = st.slider("环境音/动效音量", min_value=0.0, max_value=1.0, value=0.35, step=0.05)
with c_set3:
    bgm_file = st.file_uploader("可选：上传全局背景轻音乐 (MP3/WAV)", type=["mp3", "wav", "m4a"])
    bgm_vol = st.slider("背景音乐 (BGM) 音量", min_value=0.0, max_value=0.5, value=0.12, step=0.02)

# 3. 一键合成成片
st.markdown("---")
if st.button("🚀 一键合成最终 MP4 视频成片", type="primary", use_container_width=True):
    prog = st.progress(0)
    stat = st.empty()
    try:
        bgm_data = bgm_file.read() if bgm_file else None
        mp4_result = render_full_video(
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
        _store["final_rendered_mp4"] = mp4_result
        stat.success("🎉 完整视频成片渲染成功！可在下方直接预览播放或下载。")
    except Exception as e:
        st.error(f"合成失败：{e}")

# 4. 成片预览与下载
if _store.get("final_rendered_mp4"):
    st.markdown("### 3. 成片预览与导出")
    st.video(_store["final_rendered_mp4"])
    st.download_button(
        label="⬇️ 下载最终高清 MP4 视频成片",
        data=_store["final_rendered_mp4"],
        file_name=f"Auto_Motion_Video_{int(time.time())}.mp4",
        mime="video/mp4",
        type="primary",
        use_container_width=True,
    )
