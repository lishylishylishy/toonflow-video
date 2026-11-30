import glob
import hashlib
import json
import os
import shutil
import tempfile
import time
import wave
from io import BytesIO

# 仅写入容器临时磁盘，不进 GitHub，也不占 Python 1GB 运行内存
CACHE_ROOT = os.path.join(tempfile.gettempdir(), "toonflow_disk_cache")
DIR_META = os.path.join(CACHE_ROOT, "meta")
DIR_P1 = os.path.join(CACHE_ROOT, "p1_visuals")
DIR_P2 = os.path.join(CACHE_ROOT, "p2_voices")
DIR_P3 = os.path.join(CACHE_ROOT, "p3_sfx")
DIR_P4 = os.path.join(CACHE_ROOT, "p4_export")

for _d in (DIR_META, DIR_P1, DIR_P2, DIR_P3, DIR_P4):
    os.makedirs(_d, exist_ok=True)


def _atomic_write(path: str, data: bytes):
    tmp = f"{path}.tmp_{os.getpid()}_{time.time_ns()}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _remove(path: str):
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ==================== 分镜表（纯文本 JSON，几 KB） ====================
def save_script_data(records: list[dict]):
    path = os.path.join(DIR_META, "script_data.json")
    _atomic_write(path, json.dumps(records, ensure_ascii=False).encode("utf-8"))


def load_script_data() -> list[dict]:
    path = os.path.join(DIR_META, "script_data.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


# ==================== 第 1 页：只存文件、只返路径 ====================
def save_p1_bg(idx: int, data: bytes | None) -> str | None:
    path = os.path.join(DIR_P1, f"bg_{int(idx)}.png")
    if data:
        _atomic_write(path, data)
        return path
    _remove(path)
    return None


def save_p1_vid(idx: int, data: bytes | None) -> str | None:
    path = os.path.join(DIR_P1, f"vid_{int(idx)}.mp4")
    if data:
        _atomic_write(path, data)
        return path
    _remove(path)
    return None


def save_p1_vis(idx: int, data: bytes | None) -> str | None:
    path = os.path.join(DIR_P1, f"vis_{int(idx)}.png")
    if data:
        _atomic_write(path, data)
        return path
    _remove(path)
    return None


def get_p1_bg_path(idx: int) -> str | None:
    p = os.path.join(DIR_P1, f"bg_{int(idx)}.png")
    return p if os.path.exists(p) else None


def get_p1_vid_path(idx: int) -> str | None:
    p = os.path.join(DIR_P1, f"vid_{int(idx)}.mp4")
    return p if os.path.exists(p) else None


def get_p1_vis_path(idx: int) -> str | None:
    p = os.path.join(DIR_P1, f"vis_{int(idx)}.png")
    return p if os.path.exists(p) else None


# ==================== 第 2 页：配音路径 + 时长 ====================
def save_p2_voice(idx: int, audio_bytes: bytes | None, duration: float = 0.0) -> str | None:
    wav_path = os.path.join(DIR_P2, f"voice_{int(idx)}.wav")
    meta_path = os.path.join(DIR_P2, f"voice_{int(idx)}.json")
    if not audio_bytes:
        _remove(wav_path)
        _remove(meta_path)
        return None
    if duration <= 0 and audio_bytes[:4] == b"RIFF":
        try:
            with wave.open(BytesIO(audio_bytes), "rb") as wf:
                duration = wf.getnframes() / float(wf.getframerate() or 24000)
        except Exception:
            pass
    _atomic_write(wav_path, audio_bytes)
    _atomic_write(meta_path, json.dumps({"duration": float(duration)}).encode("utf-8"))
    return wav_path


def get_p2_voice_info(idx: int) -> dict | None:
    """只返回路径和时长，不把音频读进内存"""
    wav_path = os.path.join(DIR_P2, f"voice_{int(idx)}.wav")
    meta_path = os.path.join(DIR_P2, f"voice_{int(idx)}.json")
    if not os.path.exists(wav_path):
        return None
    dur = 0.0
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                dur = float(json.load(f).get("duration", 0.0))
        except Exception:
            pass
    if dur <= 0:
        try:
            with wave.open(wav_path, "rb") as wf:
                dur = wf.getnframes() / float(wf.getframerate() or 24000)
        except Exception:
            pass
    return {"path": wav_path, "duration": dur}


# ==================== 第 3 页：环境音路径 ====================
def save_p3_sfx(idx: int, audio_bytes: bytes | None, prompt: str = "") -> str | None:
    wav_path = os.path.join(DIR_P3, f"sfx_{int(idx)}.wav")
    if not audio_bytes:
        _remove(wav_path)
        return None
    _atomic_write(wav_path, audio_bytes)
    prompt = str(prompt or "").strip()
    if prompt and prompt.lower() != "none":
        h = hashlib.md5(prompt.encode("utf-8")).hexdigest()
        _atomic_write(os.path.join(DIR_P3, f"prompt_{h}.wav"), audio_bytes)
    return wav_path


def get_p3_sfx_path(idx: int, prompt: str = "") -> str | None:
    prompt = str(prompt or "").strip()
    if prompt and prompt.lower() != "none":
        h = hashlib.md5(prompt.encode("utf-8")).hexdigest()
        p_path = os.path.join(DIR_P3, f"prompt_{h}.wav")
        if os.path.exists(p_path):
            return p_path
    wav_path = os.path.join(DIR_P3, f"sfx_{int(idx)}.wav")
    return wav_path if os.path.exists(wav_path) else None


# ==================== 第 4 页：仅保留最新 1 份成片 ====================
def save_p4_export_replace_old(src_mp4_path: str) -> str:
    """移动/覆盖成新成片，并立刻删光旧成片，避免临时盘越积越大"""
    old_files = glob.glob(os.path.join(DIR_P4, "final_*.mp4"))
    new_path = os.path.join(DIR_P4, f"final_{int(time.time())}.mp4")
    shutil.move(src_mp4_path, new_path)  # 用 move 避免复制双份体积
    for old_f in old_files:
        if os.path.abspath(old_f) != os.path.abspath(new_path):
            _remove(old_f)
    return new_path


def get_p4_latest_export() -> str | None:
    files = glob.glob(os.path.join(DIR_P4, "final_*.mp4"))
    if not files:
        return None
    files.sort(key=os.path.getmtime, reverse=True)
    return files[0]
