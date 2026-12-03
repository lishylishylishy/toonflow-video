import base64
from io import BytesIO
import json
import os
import re
import time
import wave
import zipfile
import struct
import subprocess
import tempfile
from google.oauth2.service_account import Credentials
import gspread
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Gemini AI 配音控制台", page_icon="🎙️", layout="wide")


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
    
_store = get_global_store()
_store.setdefault("scene_cache_meta", {})
_STORE_SHARED_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "scene_cache_meta", "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)
# session_state 在 Streamlit 多页面之间共享；本页 cache_resource 不一定与其他页面是同一对象。
# 因此优先接管当前会话已有字典，再让本页 store 指向同一对象，防止同步表格时把其他页缓存清空。
for _key in _STORE_SHARED_KEYS:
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

# ==============================================================================
# ⚙️ 【全局配置区】
# ==============================================================================
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
DEFAULT_TAB_NAME = "motion-Script"

# 1. 模型列表
TTS_MODELS = {
    "Speechify Simba 3.5（高自然度｜免费额度高）": "simba-3.5",
    "Gemini 3.8 Flash TTS（旗舰演技｜10次/天）": "gemini-3.8-flash-tts",
    "Gemini 3.8 Flash-Lite TTS（高速轻量｜10次/天）": "gemini-3.8-flash-lite-tts",
    "Gemini 3.1 Flash TTS（经典备用｜10次/天）": "gemini-3.1-flash-tts-preview",
}

# 2. Speechify 专用音色（修复了重名覆盖问题）
SPEECHIFY_VOICES = {
    "女·粤语｜Ka-Yan": "ka-yan",
    "男·粤语｜chun-kit": "chun-kit",
    "mean女·国语｜nanxu": "nanxu",
    "女·国语正经｜tinglan": "tinglan",
    "男·国语｜yanchuan": "yanchuan",
    "男·英音｜alec": "alec",
    "男·美音磁性｜oliver": "oliver",
    "女孩·美音｜beth": "beth",
}

# 3. Gemini 专用音色
GEMINI_VOICES = {
    # 男声
    "Umbriel（男·随和松弛 / 幽默损友）": "Umbriel",
    "Fenrir（男·低沉霸总 / 质感男主）": "Fenrir",
    "Charon（男·沉稳厚重 / 悬疑旁白）": "Charon",
    "Puck（男·年轻爽朗 / 少年男主）": "Puck",
    "Orus（男·冷峻果断 / 反派精英）": "Orus",
    "Enceladus（男·低哑气声 / 隐忍深情）": "Enceladus",
    "Iapetus（男·清朗干净 / 阳光青年）": "Iapetus",
    "Algieba（男·醇厚顺滑 / 温柔绅士）": "Algieba",
    "Algenib（男·粗犷沙哑 / 老年长辈·反派）": "Algenib",
    "Rasalgethi（男·专业播音 / 剧情解说）": "Rasalgethi",
    "Alnilam（男·自信刚毅 / 战神硬汉）": "Alnilam",
    "Schedar（男·平稳内敛 / 成熟男配）": "Schedar",
    "Pulcherrima（男·张扬高调 / 纨绔少爷）": "Pulcherrima",
    "Achird（男·亲切温和 / 暖男学长）": "Achird",
    "Zubenelgenubi（男·慵懒随性 / 痞帅男主）": "Zubenelgenubi",
    "Sadachbia（男·生动跳脱 / 搞笑担当）": "Sadachbia",
    "Sadaltager（男·博学老成 / 师尊长老）": "Sadaltager",
    # 女声
    "Kore（女·坚定）": "Kore",
    "Aoede（女·知性）": "Aoede",
    "Leda（女·闺蜜）": "Leda",
    "Zephyr（女·自然）": "Zephyr",
    "Gacrux（女·成熟）": "Gacrux",
    "Vindemiatrix（女·白月光）": "Vindemiatrix",
    "Achernar（女·温婉）": "Achernar",
    "Despina（女·豪门）": "Despina",
    "Erinome（女·干练）": "Erinome",
    "Callirrhoe（女·邻家）": "Callirrhoe",
    "Autonoe（女·少女）": "Autonoe",
    "Laomedeia（女·刁蛮）": "Laomedeia",
    "Sulafat（女·贤惠）": "Sulafat",
}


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


def safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", str(name).strip())


def _cell_a1(row: int, col: int) -> str:
    letters = ""
    while col > 0:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


def _wav_duration_from_actual_bytes(wav_bytes: bytes) -> float:
    """按 WAV 文件实际字节数计算时长，不盲信可能为 0xFFFFFFFF 的 data 块长度。"""
    if len(wav_bytes) < 44 or wav_bytes[:4] not in (b"RIFF", b"RIFX") or wav_bytes[8:12] != b"WAVE":
        return 0.0

    endian = "<" if wav_bytes[:4] == b"RIFF" else ">"
    offset = 12
    sample_rate = 0
    block_align = 0
    data_bytes = 0

    while offset + 8 <= len(wav_bytes):
        chunk_id = wav_bytes[offset:offset + 4]
        try:
            declared_size = struct.unpack(endian + "I", wav_bytes[offset + 4:offset + 8])[0]
        except struct.error:
            break
        chunk_start = offset + 8
        available = max(0, len(wav_bytes) - chunk_start)
        actual_size = min(declared_size, available)

        if chunk_id == b"fmt " and actual_size >= 16:
            try:
                fmt = struct.unpack(endian + "HHIIHH", wav_bytes[chunk_start:chunk_start + 16])
                _audio_format, channels, sample_rate, _byte_rate, block_align, _bits = fmt
            except struct.error:
                return 0.0
        elif chunk_id == b"data":
            # 流式 WAV 常把 data 长度写成 0xFFFFFFFF；此时按文件真实剩余字节数计算。
            data_bytes += available if declared_size == 0xFFFFFFFF else actual_size
            if declared_size > available:
                break

        # RIFF 子块按偶数字节对齐；遇到超出文件的占位长度时停止扫描。
        if declared_size > available:
            break
        offset = chunk_start + declared_size + (declared_size & 1)

    if sample_rate > 0 and block_align > 0 and data_bytes > 0:
        frames = data_bytes // block_align
        duration = frames / float(sample_rate)
        if 0 < duration < 24 * 60 * 60:
            return duration
    return 0.0


def _probe_media_duration(media_bytes: bytes, suffix: str = ".media") -> float:
    """用 ffprobe 读取媒体容器的真实时长；仅在 WAV 头解析不可用时作为兜底。"""
    if not media_bytes:
        return 0.0
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(media_bytes)
            path = tmp.name
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=25,
            check=False,
        )
        if result.returncode == 0:
            value = float(result.stdout.strip())
            if value > 0 and value < 24 * 60 * 60:
                return value
    except Exception:
        pass
    finally:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
    return 0.0


def get_wav_duration(wav_bytes: bytes) -> float:
    """读取 WAV 实际时长，避免把 WAV 头中的未知长度占位值算成超大时长。"""
    if not wav_bytes:
        return 0.0
    duration = _wav_duration_from_actual_bytes(wav_bytes)
    if duration > 0:
        return duration
    # 对非标准 WAV/其他可识别音频容器使用 ffprobe；最后才回退标准 wave 模块。
    duration = _probe_media_duration(wav_bytes, ".wav")
    if duration > 0:
        return duration
    try:
        with wave.open(BytesIO(wav_bytes), "rb") as wf:
            frame_rate = float(wf.getframerate())
            frame_count = wf.getnframes()
            if frame_rate > 0 and frame_count >= 0:
                duration = frame_count / frame_rate
                if 0 < duration < 24 * 60 * 60:
                    return duration
    except Exception:
        pass
    return 0.0


def _animated_image_duration(image_bytes: bytes) -> float:
    """读取 GIF/动态 WebP 等动画图片所有帧的总时长；静态图片返回 0。"""
    if not image_bytes:
        return 0.0
    try:
        from PIL import Image as PILImage
        with PILImage.open(BytesIO(image_bytes)) as im:
            frame_count = int(getattr(im, "n_frames", 1))
            if frame_count <= 1:
                return 0.0
            total_ms = 0.0
            for frame_idx in range(frame_count):
                im.seek(frame_idx)
                frame_ms = im.info.get("duration", 0) or 0
                total_ms += max(0.0, float(frame_ms))
            duration = total_ms / 1000.0
            return duration if 0 < duration < 24 * 60 * 60 else 0.0
    except Exception:
        return 0.0


def get_video_duration(video_bytes: bytes) -> float:
    """读取本页共享 px_video_cache 中视频素材的真实时长。"""
    return _probe_media_duration(video_bytes, ".mp4")


def get_silent_scene_media_duration(row: dict, raw_idx: int) -> float:
    """无配音镜头优先取视频时长，其次取 GIF/动态 WebP 素材时长；静态图片不估算。"""
    # 1. 第一页共享的动态视频缓存（Pexels/Pixabay、手动上传、微动工坊）。
    video_bytes = st.session_state.get("px_video_cache", {}).get(raw_idx)
    if isinstance(video_bytes, (bytes, bytearray)) and video_bytes:
        duration = get_video_duration(bytes(video_bytes))
        if duration > 0:
            return duration

    # 2. 背景缓存如果本身是 GIF/动态 WebP，按所有帧的持续时间计算。
    bg_bytes = st.session_state.get("bg_raw_cache", {}).get(raw_idx)
    if isinstance(bg_bytes, (bytes, bytearray)) and bg_bytes:
        duration = _animated_image_duration(bytes(bg_bytes))
        if duration > 0:
            return duration

    # 3. 第一页人物素材支持 GIF；若本镜无旁白且人物资源是动画，则使用动画总时长。
    char_spec = str(row.get("出场人物", "") or "").strip()
    if "-" in char_spec:
        char_name, expression = char_spec.split("-", 1)
        gif_path = os.path.join("assets", "characters", char_name.strip(), f"{expression.strip()}.gif")
        if os.path.isfile(gif_path):
            try:
                with open(gif_path, "rb") as f:
                    duration = _animated_image_duration(f.read())
                if duration > 0:
                    return duration
            except OSError:
                pass

    return 0.0


def ensure_wav_bytes(audio_bytes: bytes) -> bytes:
    if audio_bytes[:4] == b"RIFF":
        return audio_bytes
    wav_buffer = BytesIO()
    with wave.open(wav_buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(audio_bytes)
    return wav_buffer.getvalue()


def get_gspread_client():
    gcp_key = get_config(["GCP_SA_KEY", "gcp_sa_key"])
    if not gcp_key:
        raise RuntimeError("未配置 GCP_SA_KEY")
    creds_info = json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    return gspread.authorize(creds)


def fetch_script_data(tab_name: str, return_diagnostics: bool = False):
    # 保留原有配置优先级，但把实际命中的表格和工作表信息返回给页面核对。
    sheet_url = get_config(["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL)
    spreadsheet = get_gspread_client().open_by_url(sheet_url)
    ws = spreadsheet.worksheet(tab_name)
    all_values = ws.get_all_values()

    if not all_values or len(all_values) < 2:
        records = []
        headers = [h.strip() for h in all_values[0]] if all_values else []
    else:
        headers = [h.strip() for h in all_values[0]]
        records = []
        for row in all_values[1:]:
            if not any(str(cell).strip() for cell in row):
                continue
            item = {}
            for idx, h in enumerate(headers):
                if h and h not in item:
                    item[h] = row[idx] if idx < len(row) else ""
            records.append(item)

    if not return_diagnostics:
        return records

    seq_col = headers.index("序号") if "序号" in headers else None
    voice_col = headers.index("配音文字") if "配音文字" in headers else None
    samples = []
    if all_values and len(all_values) > 1:
        for row in all_values[1:]:
            if not any(str(cell).strip() for cell in row):
                continue
            seq_value = row[seq_col] if seq_col is not None and seq_col < len(row) else ""
            voice_value = row[voice_col] if voice_col is not None and voice_col < len(row) else ""
            samples.append({
                "序号": str(seq_value).strip(),
                "配音文字": str(voice_value).strip(),
            })
            if len(samples) >= 5:
                break

    diagnostics = {
        "spreadsheet_title": getattr(spreadsheet, "title", ""),
        "spreadsheet_id": getattr(spreadsheet, "id", ""),
        "worksheet_title": getattr(ws, "title", tab_name),
        "worksheet_id": getattr(ws, "id", ""),
        "raw_row_count": max(0, len(all_values) - 1),
        "record_count": len(records),
        "headers": headers,
        "samples": samples,
        "resolved_sheet_url": sheet_url,
    }
    return records, diagnostics


def build_group_segment_markers(group_items: list[dict], wav_bytes: bytes) -> list[dict]:
    """为一条合并 WAV 建立镜头序号与音频起止时间的映射。

    注意：Gemini 返回的是整组音频，没有逐句真实时间戳；这里沿用本页现有的
    字符数比例分配方式生成估算边界。最后一段自动补齐到 WAV 的真实结尾，避免累计舍入误差。
    """
    real_sec = get_wav_duration(wav_bytes)
    if real_sec <= 0 or not group_items:
        return []

    weights = [max(1, len(str(it.get("text", "")).strip())) for it in group_items]
    total_w = sum(weights) or 1
    markers = []
    cursor = 0.0
    cumulative_w = 0

    for pos, (item, weight) in enumerate(zip(group_items, weights)):
        cumulative_w += weight
        start_sec = cursor
        end_sec = real_sec if pos == len(group_items) - 1 else real_sec * cumulative_w / total_w
        end_sec = max(start_sec, min(real_sec, end_sec))
        seq = str(item.get("seq", "")).strip()
        try:
            if seq and float(seq).is_integer():
                seq = str(int(float(seq)))
        except (TypeError, ValueError):
            pass

        markers.append({
            "seq": seq,
            "raw_idx": int(item.get("raw_idx", -1)),
            "start": round(start_sec, 3),
            "end": round(end_sec, 3),
            "duration": round(end_sec - start_sec, 3),
        })
        cursor = end_sec

    return markers


def update_segment_durations(group_items: list[dict], wav_bytes: bytes, tab_name: str) -> list[dict]:
    """测量整组 WAV 时长，按现有字符比例估算每镜时长，并返回 Render 可用的起止标记。"""
    real_sec = get_wav_duration(wav_bytes)
    markers = build_group_segment_markers(group_items, wav_bytes)
    if real_sec <= 0 or not markers or "script_data" not in st.session_state:
        return []

    durations = [round(float(marker["duration"]), 2) for marker in markers]

    if len(group_items) == 1:
        # 单镜配音同时保存独立 voice_cache，Render 优先直接读取，无需切片。
        raw_idx = group_items[0]["raw_idx"]
        st.session_state["voice_cache"][raw_idx] = {
            "bytes": wav_bytes,
            "duration": real_sec,
            "filename": safe_filename(f"片段{group_items[0]['seq']}_{group_items[0]['char']}.wav"),
        }

    for item, dur in zip(group_items, durations):
        st.session_state.script_data[item["raw_idx"]]["片段时长"] = dur

    st.session_state["shared_script_df"] = pd.DataFrame(st.session_state.script_data)

    try:
        sheet_url = get_config(["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL)
        ws = get_gspread_client().open_by_url(sheet_url).worksheet(tab_name)
        headers = [h.strip() for h in ws.row_values(1)]
        if "片段时长" in headers:
            dur_col = headers.index("片段时长") + 1
            updates = [
                {
                    "range": _cell_a1(item["raw_idx"] + 2, dur_col),
                    "values": [[dur]],
                }
                for item, dur in zip(group_items, durations)
            ]
            ws.batch_update(updates)
    except Exception as e:
        st.warning(f"音频已生成，但同步写入 Google 表格「片段时长」失败：{e}")

    return markers

def fill_silent_durations(tab_name: str) -> int:
    """无配音片段：只读取视频/GIF 等有时长素材的真实时长；静态图片不估算、不覆盖。"""
    updates = []
    skipped = 0
    for idx, row in enumerate(st.session_state.get("script_data", [])):
        if not str(row.get("配音文字", "")).strip():
            # 本镜当前明确不配音：清除可能遗留的旧逐镜配音缓存，避免 Render 误播旧声音。
            st.session_state.get("voice_cache", {}).pop(idx, None)
            dur = get_silent_scene_media_duration(row, idx)
            if dur <= 0:
                # 静态图片、dark_grid 或没有找到时长素材：保留原表格值，不再按标题字数猜测。
                skipped += 1
                continue
            dur = round(dur, 2)
            row["片段时长"] = dur
            updates.append((idx, dur))
    if updates:
        _store["script_data"] = st.session_state.script_data
        st.session_state["shared_script_df"] = pd.DataFrame(st.session_state.script_data)
        try:
            ws = get_gspread_client().open_by_url(get_config(["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL)).worksheet(tab_name)
            headers = [h.strip() for h in ws.row_values(1)]
            if "片段时长" in headers:
                col = headers.index("片段时长") + 1
                ws.batch_update([{"range": _cell_a1(i + 2, col), "values": [[d]]} for i, d in updates])
        except Exception as e:
            st.warning(f"无配音时长写入表格失败：{e}")
    st.session_state["_silent_duration_skipped_count"] = skipped
    return len(updates)
def group_segments(segments: list[dict], split_every_line: bool) -> list[dict]:
    """生成配音组。

    合并模式只合并【原始表格行连续】且配音人物相同的片段。
    空配音行在 dubbing_lines 中会被过滤，但 raw_idx 会保留原始行号；
    因此 raw_idx 出现跳号时必须断组。例如 1-6 与 8-9 应为两组。
    """
    groups = []
    for seg in segments:
        can_merge = False
        if not split_every_line and groups:
            previous = groups[-1]["items"][-1]
            try:
                adjacent_rows = int(seg.get("raw_idx", -999999)) == int(previous.get("raw_idx", -999999)) + 1
            except (TypeError, ValueError):
                adjacent_rows = False
            can_merge = adjacent_rows and groups[-1]["char"] == seg["char"]

        if can_merge:
            groups[-1]["items"].append(seg)
            groups[-1]["end_seq"] = seg["seq"]
            groups[-1].setdefault("scene_seqs", []).append(str(seg["seq"]).strip())
        else:
            groups.append({
                "char": seg["char"],
                "start_seq": seg["seq"],
                "end_seq": seg["seq"],
                "scene_seqs": [str(seg["seq"]).strip()],
                "items": [seg],
            })

    for g_idx, grp in enumerate(groups):
        if grp["start_seq"] == grp["end_seq"]:
            title = f"片段{grp['start_seq']}（{grp['char']}）"
        else:
            title = f"片段{grp['start_seq']}-{grp['end_seq']}（{grp['char']}）"
        grp["group_idx"] = g_idx
        grp["title"] = title
        grp["filename"] = f"{safe_filename(title)}.wav"
    return groups


def _remove_legacy_audio_markers_for_scenes(audio_cache: dict, scene_seqs: list[str], keep_key=None):
    """某组重新生成后，从旧整组音频的标记中移除已被新音频接管的镜头。

    不复制或改写 WAV 字节，只调整元数据，避免 Render 同一镜头匹配到旧、新两条音频。
    """
    target = {str(x).strip() for x in scene_seqs}
    if not target or not isinstance(audio_cache, dict):
        return
    for key, item in list(audio_cache.items()):
        if key == keep_key or not str(key).startswith("__legacy_marked_") or not isinstance(item, dict):
            continue
        markers = item.get("segments")
        if not isinstance(markers, list):
            continue
        remain = [m for m in markers if str(m.get("seq", "")).strip() not in target]
        if len(remain) == len(markers):
            continue
        if remain:
            updated = dict(item)
            updated["segments"] = remain
            updated["scene_seqs"] = [str(m.get("seq", "")).strip() for m in remain]
            audio_cache[key] = updated
        else:
            audio_cache.pop(key, None)


def _legacy_audio_covers_group(audio_cache: dict, group: dict):
    """查找仍保留的旧合并音频，判断它是否含有当前组的全部镜头标记。"""
    wanted = {str(x).strip() for x in group.get("scene_seqs", [])}
    if not wanted or not isinstance(audio_cache, dict):
        return None
    for key, item in audio_cache.items():
        if not str(key).startswith("__legacy_marked_") or not isinstance(item, dict):
            continue
        markers = item.get("segments")
        if not isinstance(markers, list):
            continue
        have = {str(m.get("seq", "")).strip() for m in markers if isinstance(m, dict)}
        if wanted.issubset(have):
            return item
    return None

def generate_single_speaker_group(
    group_items: list[dict], voice_id: str, model_id: str, api_key: str
):
    """发送单音色 API 请求（自动分流 Speechify / Gemini），保留原有返回格式"""
    # 1. 如果是 Speechify 模型或音色，直接走 Speechify 接口并返回 WAV 字节流
    if model_id.startswith("simba-") or voice_id in SPEECHIFY_VOICES.values():
        if not api_key:
            return "未检测到 Speechify_API_KEY，请先在 Secrets 中配置。", False

        merged_text = "\n".join(
            str(item.get("text", "")).strip()
            for item in group_items
            if str(item.get("text", "")).strip()
        )
        if not merged_text:
            return "待配音文本为空。", False

        url = "https://api.sws.speechify.com/v1/audio/speech"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "input": merged_text,
            "voice_id": voice_id,
            "model": model_id if model_id.startswith("simba-") else "simba-3.5",
            "audio_format": "wav",
            "options": {"text_normalization": False},
        }

        for attempt in range(3):
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=90)
                if resp.status_code == 200:
                    audio_b64 = resp.json().get("audio_data")
                    if audio_b64:
                        return ensure_wav_bytes(base64.b64decode(audio_b64)), True
                    return "Speechify 未返回有效 audio_data。", False

                if resp.status_code in (429, 503) and attempt < 2:
                    time.sleep(5)
                    continue

                return f"Speechify HTTP {resp.status_code}: {resp.text}", False
            except Exception as e:
                if attempt < 2:
                    time.sleep(3)
                    continue
                return str(e), False

        return "Speechify 请求重试后仍失败", False

    # 2. 否则走你原有的 Gemini 逻辑（完全不变）
    base_style = "中国大陆普通话，自然口语化，富有表现力"
    is_38 = "3.8" in model_id

    if is_38:
        parts = [
            {
                "text": item["text"],
                "speechMetadata": {
                    "style": (
                        f"{base_style}，{item['tone']}"
                        if item["tone"]
                        else base_style
                    )
                },
            }
            for item in group_items
        ]
    else:
        merged_lines = [
            (
                f"STYLE: {base_style}，{item['tone']}\n{item['text']}"
                if item["tone"]
                else item["text"]
            )
            for item in group_items
        ]
        parts = [{"text": "\n\n".join(merged_lines)}]

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice_id}
                }
            },
        },
    }

    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=90)
            if resp.status_code == 200:
                resp_parts = (
                    resp.json()
                    .get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                for part in resp_parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        return ensure_wav_bytes(base64.b64decode(inline["data"])), True
                return "模型未返回有效音频流。", False

            if resp.status_code in (429, 503) and attempt < 2:
                time.sleep(21)
                continue

            return f"HTTP {resp.status_code}: {resp.text}", False
        except Exception as e:
            if attempt < 2:
                time.sleep(3)
                continue
            return str(e), False

    return "请求重试后仍失败", False


def build_zip_from_cache(audio_cache: dict, groups: list[dict]) -> bytes:
    """纯本地打包当前所有已缓存的分组 WAV 文件（不发送任何 API 请求）"""
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for grp in groups:
            cached = audio_cache.get(grp["group_idx"])
            if cached:
                zf.writestr(grp["filename"], cached["bytes"])
    zip_buffer.seek(0)
    return zip_buffer.getvalue()


# ==============================================================================
# 🖥️ 【UI 界面渲染】
# ==============================================================================
st.title("🎙️ Gemini AI 配音控制台")

GEMINI_API_KEY = get_config([
    "GEMINI_API_KEY",
    "gemini_api_key",
    "GOOGLE_API_KEY",
    "google_api_key",
    "api_key",
])
SPEECHIFY_API_KEY = get_config([
    "Speechify_API_KEY",
    "SPEECHIFY_API_KEY",
    "speechify_api_key",
])
if not GEMINI_API_KEY and not SPEECHIFY_API_KEY:
    st.warning("未检测到主页面或 Secrets 中的 Gemini 或 Speechify API Key，请先配置。")
elif not SPEECHIFY_API_KEY:
    st.caption("提示：未检测到 Speechify_API_KEY，Speechify 音色/模型暂不可用。")
elif not GEMINI_API_KEY:
    st.caption("提示：未检测到 GEMINI_API_KEY，Gemini 模型暂不可用。")
# audio_cache / voice_cache 已在上面的共享缓存同步中建立同一字典引用。
st.session_state.setdefault("audio_cache", _store["audio_cache"])
st.session_state.setdefault("voice_cache", _store["voice_cache"])
if not st.session_state.get("script_data") and _store.get("script_data"):
    st.session_state["script_data"] = _store["script_data"]
if "char_voice_binding" not in st.session_state:
    st.session_state["char_voice_binding"] = {}


def _norm_seq(val, fallback: int) -> str:
    raw = str(val).strip()
    if not raw:
        return str(fallback)
    try:
        if float(raw).is_integer():
            return str(int(float(raw)))
    except ValueError:
        pass
    return raw


col_m, col_t, col_b = st.columns([2, 1.3, 1.2])
with col_m:
    selected_model_label = st.selectbox(
        "🤖 选择配音模型", options=list(TTS_MODELS.keys())
    )
    SELECTED_MODEL_ID = TTS_MODELS[selected_model_label]
with col_t:
    target_tab = st.selectbox(
        "📑 目标工作表",
        options=["motion-Script"],
        index=0,
    )
with col_b:
    st.write("")
    st.write("")
    if st.button("📥 从表格读取最新脚本", help="同步 Google 表格最新增删改，并按【序号】自动重排已生成的配音、图片与音效标签，不会清空旧缓存", use_container_width=True):
        with st.spinner(f"正在同步 {target_tab} 并按序号重排素材标签..."):
            try:
                old_records = st.session_state.get("script_data") or _store.get("script_data") or []
                new_records, read_diagnostics = fetch_script_data(
                    target_tab, return_diagnostics=True
                )

                # 保存到 session_state，后面的 st.rerun() 后诊断内容仍会显示。
                st.session_state["_last_sheet_read_diagnostics"] = read_diagnostics

                if old_records:
                    # 1. 按【序号】暂存本页已生成的精确配音与分组配音
                    old_voice_by_seq = {}
                    for old_i, old_r in enumerate(old_records):
                        seq_norm = _norm_seq(old_r.get("序号", ""), old_i + 1)
                        if old_i in st.session_state["voice_cache"]:
                            old_voice_by_seq[seq_norm] = st.session_state["voice_cache"][old_i]

                    # 1B. 保留旧版合并音频的明确 segments 标记。
                    # audio_cache 的 key 是 group_idx，不是表格行号；禁止按 dub_i / raw_idx 误重排。
                    old_audio_cache = dict(st.session_state.get("audio_cache", {}))
                    old_audio_by_grp_sig = {}
                    legacy_marked_audio = {}
                    old_dub_lines = [
                        (r_idx, r) for r_idx, r in enumerate(old_records)
                        if str(r.get("配音文字", "")).strip()
                    ]
                    old_segs_tmp = [
                        {
                            "idx": dub_i,
                            "raw_idx": r_idx,
                            "seq": str(r.get("序号", dub_i + 1)).strip(),
                            "char": str(r.get("配音人物", "")).strip() or "旁白",
                            "text": str(r.get("配音文字", "")).strip(),
                            "tone": str(r.get("配音语气", "")).strip(),
                        }
                        for dub_i, (r_idx, r) in enumerate(old_dub_lines)
                    ]
                    for og in group_segments(old_segs_tmp, split_every_line=False):
                        cached = old_audio_cache.get(og["group_idx"])
                        if not isinstance(cached, dict):
                            continue
                        expected_seqs = [str(x).strip() for x in og.get("scene_seqs", [])]
                        markers = cached.get("segments")
                        if isinstance(markers, list) and markers:
                            marked_seqs = [str(m.get("seq", "")).strip() for m in markers if isinstance(m, dict)]
                            if marked_seqs == expected_seqs:
                                sig = f"{og['start_seq']}_{og['end_seq']}_{og['char']}"
                                old_audio_by_grp_sig[sig] = cached
                            else:
                                # 例如旧版把 1-6 和 8-9 合成同一条 WAV：仍可按原标记供 Render 使用。
                                legacy_marked_audio[f"__legacy_marked_{og['group_idx']}"] = cached
                        elif str(cached.get("filename", "")) == og["filename"]:
                            sig = f"{og['start_seq']}_{og['end_seq']}_{og['char']}"
                            old_audio_by_grp_sig[sig] = cached

                    # 2. 按新表格序号恢复逐镜 voice_cache；合并 audio_cache 始终按 segments.seq 识别。
                    rebuilt_voice = {}
                    for new_i, new_r in enumerate(new_records):
                        seq_norm = _norm_seq(new_r.get("序号", ""), new_i + 1)
                        if seq_norm in old_voice_by_seq:
                            rebuilt_voice[int(new_i)] = old_voice_by_seq[seq_norm]
                    st.session_state["voice_cache"].clear()
                    st.session_state["voice_cache"].update(rebuilt_voice)

                    new_dub_lines = [
                        (r_idx, r) for r_idx, r in enumerate(new_records)
                        if str(r.get("配音文字", "")).strip()
                    ]
                    new_segs_tmp = [
                        {
                            "idx": dub_i,
                            "raw_idx": r_idx,
                            "seq": str(r.get("序号", dub_i + 1)).strip(),
                            "char": str(r.get("配音人物", "")).strip() or "旁白",
                            "text": str(r.get("配音文字", "")).strip(),
                            "tone": str(r.get("配音语气", "")).strip(),
                        }
                        for dub_i, (r_idx, r) in enumerate(new_dub_lines)
                    ]
                    cur_per_line = st.session_state.get("voice_gen_mode_radio", "🎯").startswith("🎯")
                    new_groups = group_segments(new_segs_tmp, split_every_line=cur_per_line)
                    rebuilt_audio = {}
                    new_seq_set = {
                        _norm_seq(r.get("序号", ""), i + 1)
                        for i, r in enumerate(new_records)
                    }

                    for ng in new_groups:
                        g_i = ng["group_idx"]
                        seq_norms = [
                            _norm_seq(x, i + 1)
                            for i, x in enumerate(ng.get("scene_seqs", []))
                        ]
                        sig = f"{ng['start_seq']}_{ng['end_seq']}_{ng['char']}"
                        if sig in old_audio_by_grp_sig:
                            rebuilt_audio[g_i] = old_audio_by_grp_sig[sig]
                        elif len(ng["items"]) == 1:
                            it = ng["items"][0]
                            if it["raw_idx"] in rebuilt_voice:
                                rebuilt_audio[g_i] = {
                                    "filename": ng["filename"],
                                    "bytes": rebuilt_voice[it["raw_idx"]]["bytes"],
                                }

                    # 如果旧 WAV 的一组标记跨越了新分组边界（如旧版 1-9 含 1-6、8-9），
                    # 不能丢弃，也不能冒充某一个新组；作为 legacy 合并音频保留，Render 会按 seq 读取。
                    for legacy_key, cached in legacy_marked_audio.items():
                        markers = cached.get("segments", []) if isinstance(cached, dict) else []
                        marked_seqs = [str(m.get("seq", "")).strip() for m in markers if isinstance(m, dict)]
                        if marked_seqs and all(_norm_seq(x, i + 1) in new_seq_set for i, x in enumerate(marked_seqs)):
                            rebuilt_audio[legacy_key] = cached

                    st.session_state["audio_cache"].clear()
                    st.session_state["audio_cache"].update(rebuilt_audio)

                    # 3. 同步按【序号】重排其他页面的图文与音效缓存
                    cross_keys = ["bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "scene_cache_meta", "sfx_final_cache"]
                    cross_by_seq = {}
                    for old_i, old_r in enumerate(old_records):
                        seq_norm = _norm_seq(old_r.get("序号", ""), old_i + 1)
                        bucket = {ck: _store[ck][old_i] for ck in cross_keys if ck in _store and old_i in _store[ck]}
                        if bucket:
                            cross_by_seq[seq_norm] = bucket

                    for ck in cross_keys:
                        if ck in _store and isinstance(_store[ck], dict):
                            rebuilt_c = {k: v for k, v in _store[ck].items() if not isinstance(k, int)}
                            for new_i, new_r in enumerate(new_records):
                                seq_norm = _norm_seq(new_r.get("序号", ""), new_i + 1)
                                if seq_norm in cross_by_seq and ck in cross_by_seq[seq_norm]:
                                    rebuilt_c[int(new_i)] = cross_by_seq[seq_norm][ck]
                            _store[ck].clear()
                            _store[ck].update(rebuilt_c)
                            st.session_state[ck] = _store[ck]

                    if "sfx_cache" in _store and isinstance(_store["sfx_cache"], dict):
                        old_sfx_by_seq = {}
                        for old_i, old_r in enumerate(old_records):
                            seq_norm = _norm_seq(old_r.get("序号", ""), old_i + 1)
                            raw_seq = str(old_r.get("序号", old_i + 1)).strip() or str(old_i + 1)
                            old_k = f"{old_i}_{raw_seq}"
                            if old_k in _store["sfx_cache"]:
                                old_sfx_by_seq[seq_norm] = _store["sfx_cache"][old_k]
                        rebuilt_sfx = {}
                        for new_i, new_r in enumerate(new_records):
                            seq_norm = _norm_seq(new_r.get("序号", ""), new_i + 1)
                            raw_seq = str(new_r.get("序号", new_i + 1)).strip() or str(new_i + 1)
                            if seq_norm in old_sfx_by_seq:
                                rebuilt_sfx[f"{new_i}_{raw_seq}"] = old_sfx_by_seq[seq_norm]
                        _store["sfx_cache"].clear()
                        _store["sfx_cache"].update(rebuilt_sfx)
                        st.session_state["sfx_cache"] = _store["sfx_cache"]

                # 清理旧文本框状态，防止插入行后输入框显示错位台词
                for k in list(st.session_state.keys()):
                    if k.startswith(("prompt_", "instruct_")):
                        del st.session_state[k]

                _store["script_data"] = new_records
                st.session_state["script_data"] = new_records
                st.session_state["shared_script_df"] = pd.DataFrame(new_records)
                st.rerun()
            except Exception as e:
                st.error(f"读取失败：{e}")

# 诊断结果放在按钮逻辑外，确保点击后即使执行 st.rerun() 也能看到。
_last_read_diag = st.session_state.get("_last_sheet_read_diagnostics")
if _last_read_diag:
    st.markdown("#### 🔎 最近一次读取诊断")
    st.write(f"**表格名称：** {_last_read_diag['spreadsheet_title'] or '未返回'}")
    st.write(f"**表格 ID：** `{_last_read_diag['spreadsheet_id'] or '未返回'}`")
    st.write(f"**工作表：** `{_last_read_diag['worksheet_title']}`（gid：`{_last_read_diag['worksheet_id']}`）")
    st.write(f"**读取行数：** 原始数据行 {_last_read_diag['raw_row_count']} 行；有效记录 {_last_read_diag['record_count']} 行")
    st.write(f"**实际读取地址：** `{_last_read_diag['resolved_sheet_url']}`")
    st.write(f"**识别到的表头：** {'、'.join(_last_read_diag['headers']) or '无'}")
    if _last_read_diag["samples"]:
        st.write("**前 5 条记录的序号与配音文字：**")
        st.dataframe(
            pd.DataFrame(_last_read_diag["samples"]),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.warning("该工作表没有读到任何有效数据行。")

# 生成模式切换（兼顾 Motion 精确时长 与 短剧同角色合并省额度）
gen_mode = st.radio(
    st.markdown("### 1. 🎛️ 选择API发送模式"),
    options=[
        "🎯 逐镜生成",
        "🎭 连续角色合并",
    ],
    horizontal=True,
    key="voice_gen_mode_radio",
)
is_per_line_mode = gen_mode.startswith("🎯")
is_speechify_model = str(SELECTED_MODEL_ID).startswith("simba-")
active_voice_dict = SPEECHIFY_VOICES if is_speechify_model else GEMINI_VOICES
active_api_key = SPEECHIFY_API_KEY if is_speechify_model else GEMINI_API_KEY
active_key_name = "Speechify_API_KEY" if is_speechify_model else "Gemini API Key"
if "script_data" in st.session_state and st.session_state.script_data:
    # 放在页面内容前部，确保无论是否存在配音文字，此按钮都可见；
    # 页面布局上也位于后面的“一键打包下载”按钮之前。
    if st.button("⏱️ 单独回填无配音片段时长（按视频/GIF实际时长）", use_container_width=True):
        cnt = fill_silent_durations(target_tab)
        st.success(f"已更新 {cnt} 个有时长素材的无配音片段！")
        skipped = st.session_state.get("_silent_duration_skipped_count", 0)
        if skipped:
            st.info(f"另有 {skipped} 个片段没有检测到视频/GIF等有时长素材（例如静态图片），因此保留原时长，不进行估算。")

    dubbing_lines = [
        (raw_idx, row)
        for raw_idx, row in enumerate(st.session_state.script_data)
        if str(row.get("配音文字", "")).strip()
    ]

    if not dubbing_lines:
        st.info("表格中没有检测到配音文字。")
    else:
        # 1. 按表格「配音人物」去重并严格绑定音色（保留全部 30 款男女角色音色）
        st.markdown("### 2. 绑定角色音色")
        unique_chars = list(
            dict.fromkeys([
                str(row.get("配音人物", "")).strip() or "旁白"
                for _, row in dubbing_lines
            ])
        )
        voice_labels = list(active_voice_dict.keys())
        map_cols = st.columns(min(len(unique_chars), 3) or 1)

        STRICT_CHAR_VOICE_MAP = {}
        for i, char in enumerate(unique_chars):
            with map_cols[i % 3]:
                saved_label = st.session_state["char_voice_binding"].get(
                    char, voice_labels[0]
                )
                default_idx = (
                    voice_labels.index(saved_label)
                    if saved_label in voice_labels
                    else 0
                )
                chosen_label = st.selectbox(
                    f"👤 【{char}】的声音",
                    options=voice_labels,
                    index=default_idx,
                    key=f"voice_bind_{'sf' if is_speechify_model else 'gm'}_{char}",
                )
                st.session_state["char_voice_binding"][char] = chosen_label
                STRICT_CHAR_VOICE_MAP[char] = active_voice_dict[chosen_label]

        # 读取界面上可能微调过的台词和语气
        all_segments = []
        for idx, (raw_idx, row) in enumerate(dubbing_lines):
            seq = str(row.get("序号", idx + 1)).strip()
            char = str(row.get("配音人物", "")).strip() or "旁白"
            all_segments.append({
                "idx": idx,
                "raw_idx": raw_idx,
                "seq": seq,
                "char": char,
                "text": st.session_state.get(
                    f"prompt_{idx}", str(row.get("配音文字", "")).strip()
                ),
                "tone": st.session_state.get(
                    f"instruct_{idx}", str(row.get("配音语气", "")).strip()
                ),
            })

        groups = group_segments(all_segments, split_every_line=is_per_line_mode)

        # 兼容已经生成、但旧版本尚未写入 segments 标记的配音缓存。
        # 只有缓存文件名与当前分组完全一致时才补标记，不根据 group_idx 猜测归属。
        for _grp in groups:
            _cached = st.session_state["audio_cache"].get(_grp["group_idx"])
            if not isinstance(_cached, dict) or _cached.get("segments"):
                continue
            _cached_bytes = _cached.get("bytes")
            if not isinstance(_cached_bytes, (bytes, bytearray)):
                continue
            if str(_cached.get("filename", "")) != str(_grp["filename"]):
                continue
            _markers = build_group_segment_markers(_grp["items"], bytes(_cached_bytes))
            if _markers:
                _cached["segments"] = _markers
                _cached["scene_seqs"] = [m["seq"] for m in _markers]
                _cached["duration"] = round(get_wav_duration(bytes(_cached_bytes)), 3)
                _cached["segment_timing_method"] = "旧缓存兼容：按台词字符数比例估算"

        # 2. 一键批量生成
        st.markdown("---")
        st.markdown("### 3. 生成配音")
        st.caption(
            f"共 {len(all_segments)} 个片段，当前模式下已划分为 **{len(groups)} 组**（共消耗 **{len(groups)} 次 API 请求**，自动回写 `片段时长` 列）。"
        )

        if st.button(
            f"🚀 一键生成全部 {len(groups)} 组配音文件",
            type="primary",
            use_container_width=True,
        ):
            if not active_api_key:
                st.error("缺少 {active_key_name}！")
            else:
                progress = st.progress(0)
                status = st.empty()
                for g_idx, grp in enumerate(groups):
                    status.text(
                        f"正在发送第 {g_idx + 1}/{len(groups)} 次 API 请求：{grp['title']}..."
                    )
                    voice_id = STRICT_CHAR_VOICE_MAP[grp["char"]]

                    latest_items = [
                        {
                            "idx": it["idx"],
                            "raw_idx": it["raw_idx"],
                            "seq": it["seq"],
                            "char": it["char"],
                            "tone": st.session_state.get(
                                f"instruct_{it['idx']}", it["tone"]
                            ),
                            "text": st.session_state.get(
                                f"prompt_{it['idx']}", it["text"]
                            ),
                        }
                        for it in grp["items"]
                    ]

                    wav_data, success = generate_single_speaker_group(
                        latest_items, voice_id, SELECTED_MODEL_ID, active_api_key
                    )
                    if success:
                        segment_markers = update_segment_durations(latest_items, wav_data, target_tab)
                        _remove_legacy_audio_markers_for_scenes(
                            st.session_state["audio_cache"],
                            [m.get("seq", "") for m in segment_markers],
                            keep_key=g_idx,
                        )
                        st.session_state["audio_cache"][g_idx] = {
                            "filename": grp["filename"],
                            "bytes": wav_data,
                            "duration": round(get_wav_duration(wav_data), 3),
                            "scene_seqs": [m["seq"] for m in segment_markers],
                            "segments": segment_markers,
                            "segment_timing_method": "按台词字符数比例估算；非真实语音对齐时间戳",
                            "speaker": grp["char"],
                        }
                    else:
                        st.error(f"{grp['title']} 生成失败：{wav_data}")

                    progress.progress((g_idx + 1) / len(groups))
                    if len(groups) > 3 and (g_idx + 1) % 3 == 0 and (g_idx + 1) < len(groups):
                        status.text(
                            "为避免触发免费版 3次/分钟 频率限制，等待 21 秒后继续..."
                        )
                        time.sleep(21)

                fill_silent_durations(target_tab)
                status.text("全部生成并缓存在网页中！")
                st.success(
                    f"已成功生成 {len(st.session_state['audio_cache'])}/{len(groups)} 组配音文件，并同步更新 `{target_tab}` 的片段时长！"
                )

        # 3. 按分组展示明细，支持修改台词后单独覆盖重做
        st.markdown("---")
        st.markdown("### 4. 配音分组明细")

        for grp in groups:
            g_idx = grp["group_idx"]
            char = grp["char"]
            bound_voice = STRICT_CHAR_VOICE_MAP[char]
            cached_item = st.session_state["audio_cache"].get(g_idx)
            legacy_cover = _legacy_audio_covers_group(st.session_state["audio_cache"], grp) if not cached_item else None

            if cached_item:
                dur = get_wav_duration(cached_item["bytes"])
                badge = f"✅ 已缓存 `{grp['filename']}` (⏱️ {dur:.2f}s)"
            elif legacy_cover:
                badge = "🟡 已有旧合并音频覆盖本组（Render 可按镜头标记读取；本组 WAV 尚未单独拆出）"
            else:
                badge = "⚪ 待生成"

            with st.expander(
                f"📁 {grp['title']} ｜ 绑定音色: {bound_voice} ｜ 共 {len(grp['items'])} 句 ｜ {badge}",
                expanded=True,
            ):
                st.caption("本组实际对应镜头序号：" + "、".join(str(x) for x in grp.get("scene_seqs", [])))
                if legacy_cover:
                    st.info("旧合并 WAV 仍保留，并含本组镜头的起止标记；Render 可正常取用。若要在本页单独试听/下载本组，请单独重新生成本组。")
                if cached_item and cached_item.get("segments"):
                    st.caption("已保存音频起止标记；时间边界按台词字符数比例估算。")
                for item in grp["items"]:
                    s_idx = item["idx"]
                    c_seq, c_tone, c_txt = st.columns([0.6, 1.4, 3.0])
                    with c_seq:
                        st.markdown(f"**片段 {item['seq']}**")
                    with c_tone:
                        st.text_input(
                            "配音语气",
                            value=item["tone"],
                            key=f"instruct_{s_idx}",
                            label_visibility="collapsed",
                            placeholder="配音语气",
                        )
                    with c_txt:
                        st.text_area(
                            "配音台词",
                            value=item["text"],
                            key=f"prompt_{s_idx}",
                            height=52,
                            label_visibility="collapsed",
                        )

                ac1, ac2 = st.columns([3.5, 1])
                with ac1:
                    if cached_item:
                        st.audio(cached_item["bytes"], format="audio/wav")
                    else:
                        st.caption("尚未生成此组音频")
                with ac2:
                    btn_text = (
                        "🔄 重新生成并覆盖"
                        if cached_item
                        else "▶️ 单独生成此组"
                    )
                    if st.button(
                        btn_text,
                        key=f"regen_grp_{g_idx}",
                        use_container_width=True,
                    ):
                        if not active_api_key:
                            st.error("缺少 {active_key_name}！")
                        else:
                            latest_items = [
                                {
                                    "idx": it["idx"],
                                    "raw_idx": it["raw_idx"],
                                    "seq": it["seq"],
                                    "char": it["char"],
                                    "tone": st.session_state.get(
                                        f"instruct_{it['idx']}", it["tone"]
                                    ),
                                    "text": st.session_state.get(
                                        f"prompt_{it['idx']}", it["text"]
                                    ),
                                }
                                for it in grp["items"]
                            ]
                            with st.spinner(f"正在生成 {grp['title']}..."):
                                wav_data, success = (
                                    generate_single_speaker_group(
                                        latest_items,
                                        bound_voice,
                                        SELECTED_MODEL_ID,
                                        active_api_key,
                                    )
                                )
                                if success:
                                    segment_markers = update_segment_durations(latest_items, wav_data, target_tab)
                                    _remove_legacy_audio_markers_for_scenes(
                                        st.session_state["audio_cache"],
                                        [m.get("seq", "") for m in segment_markers],
                                        keep_key=g_idx,
                                    )
                                    st.session_state["audio_cache"][g_idx] = {
                                        "filename": grp["filename"],
                                        "bytes": wav_data,
                                        "duration": round(get_wav_duration(wav_data), 3),
                                        "scene_seqs": [m["seq"] for m in segment_markers],
                                        "segments": segment_markers,
                                        "segment_timing_method": "按台词字符数比例估算；非真实语音对齐时间戳",
                                        "speaker": grp["char"],
                                    }
                                    st.rerun()
                                else:
                                    st.error(f"生成失败: {wav_data}")
            
        # 4. 纯本地一键打包下载（0 次 API 请求）
        st.markdown("---")
        cached_count = len(st.session_state["audio_cache"])
        if cached_count > 0:
            zip_bytes = build_zip_from_cache(
                st.session_state["audio_cache"], groups
            )
            st.download_button(
                label=f"⬇️ 一键打包下载已生成的 {cached_count} 个配音文件 (ZIP，不消耗 API)",
                data=zip_bytes,
                file_name=f"Dubbing_{int(time.time())}.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
            )
        else:
            st.info(
                "尚未生成任何音频，点击上方「一键生成全部」或「单独生成此组」后，此处将出现打包下载按钮。"
            )
        
else:
    st.info("请先在主页面拆解草稿，或点击上方「📥 从表格读取最新脚本」。")
