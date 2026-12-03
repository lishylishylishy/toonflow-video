from io import BytesIO
import json
import math
import os
import random
import re
import struct
import time
import wave
import zipfile
from google.oauth2.service_account import Credentials
from gradio_client import Client
import gspread
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="AI 背景音与动效音控制台", page_icon="🎧", layout="wide")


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
_SHARED_KEYS = (
    "bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache",
    "audio_cache", "voice_cache", "sfx_cache", "sfx_final_cache",
)
for _key in _SHARED_KEYS:
    _state_value = st.session_state.get(_key)
    _store_value = _store.get(_key)
    if isinstance(_state_value, dict):
        _store[_key] = _state_value
    elif isinstance(_store_value, dict):
        st.session_state[_key] = _store_value

# ==============================================================================
# ⚙️ 【全局配置区】
# ==============================================================================
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
DEFAULT_TAB_NAME = "motion-Script"
TAB_NAME_PROMPT = "prompt"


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


def get_gspread_client():
    gcp_key = get_config(["GCP_SA_KEY", "gcp_sa_key"])
    creds_info = (
        json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
    )
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    return gspread.authorize(creds)


def fetch_prompt_only() -> str:
    """单独从 prompt 标签页读取 A 列为「背景音」的 B 列内容"""
    sheet_url = get_config(
        ["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL
    )
    sh = get_gspread_client().open_by_url(sheet_url)
    rows = sh.worksheet(TAB_NAME_PROMPT).get_all_values()
    for row in rows:
        if len(row) >= 2 and row[0].strip() == "背景音":
            return row[1].strip()
    return ""


def fetch_script_and_prompt(tab_name: str) -> tuple[pd.DataFrame, str]:
    """同时读取分镜表与 prompt 标签页中的「背景音」提示词"""
    sheet_url = get_config(
        ["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], DEFAULT_SHEET_URL
    )
    sh = get_gspread_client().open_by_url(sheet_url)

    all_values = sh.worksheet(tab_name).get_all_values()
    if all_values and len(all_values) >= 2:
        headers = [h.strip() for h in all_values[0]]
        records = []
        for row in all_values[1:]:
            if not any(c.strip() for c in row):
                continue
            item = {
                h: (row[idx] if idx < len(row) else "")
                for idx, h in enumerate(headers)
                if h
            }
            records.append(item)
        df = pd.DataFrame(records)
    else:
        df = pd.DataFrame()

    sfx_prompt = ""
    rows = sh.worksheet(TAB_NAME_PROMPT).get_all_values()
    for row in rows:
        if len(row) >= 2 and row[0].strip() == "背景音":
            sfx_prompt = row[1].strip()
            break

    return df, sfx_prompt


# ==============================================================================
# ⚡ 【内置 Motion UI 动效合成器（零算力消耗 · 瞬间生成清脆 whoosh / pop / ding）】
# ==============================================================================
def synthesize_builtin_ui_sfx(tag: str) -> bytes | None:
    """针对 whoosh / pop / ding 标签瞬间生成高质量 44.1kHz 立体声 WAV 动效"""
    clean = tag.strip().lower()
    if clean not in ("whoosh", "pop", "ding"):
        return None

    sr = 44100
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)

        frames = bytearray()
        if clean == "pop":
            # 0.16s 清脆气泡弹出音（频率快速上扬 + 指数衰减）
            dur = 0.16
            total = int(sr * dur)
            for i in range(total):
                t = i / sr
                env = math.exp(-t * 28.0) * min(1.0, t / 0.005)
                freq = 320.0 + 780.0 * (t / dur)
                val = int(26000 * env * math.sin(2 * math.pi * freq * t))
                frames.extend(struct.pack("<h", max(-32767, min(32767, val))))

        elif clean == "ding":
            # 0.65s 柔和双泛音提示音（基频 880Hz + 泛音 1320Hz）
            dur = 0.65
            total = int(sr * dur)
            for i in range(total):
                t = i / sr
                env = math.exp(-t * 5.2) * min(1.0, t / 0.008)
                sig = 0.72 * math.sin(2 * math.pi * 880.0 * t) + 0.28 * math.sin(2 * math.pi * 1318.5 * t)
                val = int(22000 * env * sig)
                frames.extend(struct.pack("<h", max(-32767, min(32767, val))))

        elif clean == "whoosh":
            # 0.35s 丝滑转场刷屏气流声（带包络的低通滤波白噪声）
            dur = 0.35
            total = int(sr * dur)
            rng = random.Random(42)
            prev = 0.0
            for i in range(total):
                t = i / sr
                env = math.sin(math.pi * (t / dur)) ** 1.6
                alpha = 0.04 + 0.16 * math.sin(math.pi * (t / dur))
                white = rng.uniform(-1.0, 1.0)
                prev = prev + alpha * (white - prev)
                val = int(28000 * env * prev)
                frames.extend(struct.pack("<h", max(-32767, min(32767, val))))

        wf.writeframes(bytes(frames))
    return buf.getvalue()


# ==============================================================================
# ⚡ 【全场景本地代码声学合成器（零 API 消耗 · 支持多声部混合叠加）】
# ==============================================================================
def synthesize_procedural_sfx(desc: str, dur: float = 3.0) -> bytes:
    """
    纯 Python 物理声学合成器（24kHz 16-bit WAV）：
    支持 UI动效(whoosh/pop/ding)、古琴/古筝拨弦、远钟/风铃、金属/陶瓷轻击、微风/水流/雨声、纸张/衣料沙沙声。
    若描述中包含多个意象（如“古筝拨弦与纸张展开声”），会自动混合多个声部。
    """
    text = str(desc).strip().lower()
    sr = 24000
    rng = random.Random(sum(ord(ch) for ch in text) + 42)

    # UI 短动效优先按固定精准时长生成，其余环境/拟音按表格片段时长生成
    if text in ("pop", "ding", "whoosh"):
        real_dur = {"pop": 0.16, "ding": 0.68, "whoosh": 0.36}[text]
    else:
        real_dur = max(0.8, min(25.0, float(dur)))

    total = int(sr * real_dur)
    mix = [0.0] * total
    matched_any = False

    def add_wave(idx: int, sample: float):
        if 0 <= idx < total:
            mix[idx] += sample

    # 1. UI 动效：pop / ding / whoosh
    if "pop" in text:
        matched_any = True
        n = min(total, int(sr * 0.16))
        for i in range(n):
            t = i / sr
            env = math.exp(-t * 28.0) * min(1.0, t / 0.005)
            freq = 320.0 + 780.0 * (t / 0.16)
            add_wave(i, 0.78 * env * math.sin(2 * math.pi * freq * t))

    if "ding" in text:
        matched_any = True
        n = min(total, int(sr * 0.68))
        for i in range(n):
            t = i / sr
            env = math.exp(-t * 5.0) * min(1.0, t / 0.008)
            sig = 0.72 * math.sin(2 * math.pi * 880.0 * t) + 0.28 * math.sin(2 * math.pi * 1318.5 * t)
            add_wave(i, 0.70 * env * sig)

    if "whoosh" in text:
        matched_any = True
        n = min(total, int(sr * 0.36))
        prev = 0.0
        for i in range(n):
            t = i / sr
            env = math.sin(math.pi * (t / 0.36)) ** 1.6
            alpha = 0.04 + 0.16 * math.sin(math.pi * (t / 0.36))
            prev += alpha * (rng.uniform(-1.0, 1.0) - prev)
            add_wave(i, 0.85 * env * prev)

    # 2. 古筝 / 古琴 / 拨弦琴音（Karplus-Strong 拨弦物理建模 + 中国五声音阶）
    if any(k in text for k in ("古筝", "古琴", "琴", "拨弦", "弦")):
        matched_any = True
        notes = [293.66, 329.63, 392.00, 440.00, 493.88, 587.33]  # D4 E4 G4 A4 B4 D5
        pluck_times = [0.15]
        if real_dur >= 2.2:
            pluck_times.append(min(real_dur * 0.32, 1.15))
        if real_dur >= 4.5:
            pluck_times.append(min(real_dur * 0.62, 2.60))
        if real_dur >= 8.0:
            pluck_times.append(real_dur * 0.78)

        for p_idx, start_t in enumerate(pluck_times):
            freq = notes[(p_idx * 2 + len(text)) % len(notes)]
            delay_len = max(16, int(sr / freq))
            # 初始拨弦能量包（带柔和滤波的白噪声脉冲）
            ring = [rng.uniform(-1.0, 1.0) * (1.0 - j / delay_len) for j in range(delay_len)]
            start_i = int(start_t * sr)
            note_len = min(total - start_i, int(sr * 2.8))
            ptr = 0
            for j in range(note_len):
                cur = ring[ptr]
                nxt = ring[(ptr + 1) % delay_len]
                # 低通阻尼反馈模拟蚕丝弦余韵
                ring[ptr] = 0.9935 * 0.5 * (cur + nxt)
                ptr = (ptr + 1) % delay_len
                env = min(1.0, j / (sr * 0.008)) * math.exp(-j / (sr * 1.35))
                add_wave(start_i + j, 0.52 * env * cur)

    # 3. 远钟 / 寺钟 / 风铃（多泛音拍频共振）
    if any(k in text for k in ("钟", "远钟", "寺钟", "风铃")):
        matched_any = True
        is_chime = "风铃" in text
        f0 = 660.0 if is_chime else 210.0
        partials = [(1.0, 0.55, 1.8), (1.0035, 0.45, 1.9), (2.0, 0.25, 2.6), (2.42, 0.15, 3.4)]
        strikes = [0.25] if real_dur < 7.5 else [0.25, real_dur * 0.55]
        for st_t in strikes:
            st_i = int(st_t * sr)
            bell_len = min(total - st_i, int(sr * 4.8))
            for j in range(bell_len):
                t = j / sr
                att = min(1.0, t / (0.005 if is_chime else 0.045))
                sig = sum(amp * math.exp(-t * dec) * math.sin(2 * math.pi * f0 * mult * t) for mult, amp, dec in partials)
                add_wave(st_i + j, 0.48 * att * sig)

    # 4. 金属 / 鱼符 / 陶瓷 / 玉石轻击（高频非谐振金属泛音）
    if any(k in text for k in ("金属", "鱼符", "碰撞", "陶瓷", "瓷", "玉", "清脆", "轻击")):
        matched_any = True
        is_ceramic = any(k in text for k in ("陶瓷", "瓷", "玉"))
        freqs = [1920.0, 2890.0, 4210.0] if is_ceramic else [1180.0, 1745.0, 2560.0, 3690.0]
        decay_rate = 16.0 if is_ceramic else 9.5
        taps = [0.18, 0.36] if any(k in text for k in ("碰撞", "鱼符")) else [0.20]
        if real_dur >= 6.0:
            taps.append(real_dur * 0.58)
        for tap_t in taps:
            tap_i = int(tap_t * sr)
            tap_len = min(total - tap_i, int(sr * 0.75))
            for j in range(tap_len):
                t = j / sr
                env = min(1.0, t / 0.002) * math.exp(-t * decay_rate)
                sig = sum((0.6 ** idx) * math.sin(2 * math.pi * fq * t) for idx, fq in enumerate(freqs))
                add_wave(tap_i + j, 0.42 * env * sig)

    # 5. 微风 / 水流 / 雨声（双极点动态低通滤波噪声 + 呼吸起伏包络）
    if any(k in text for k in ("风", "微风", "水", "水流", "溪", "雨", "波浪")):
        matched_any = True
        is_water = any(k in text for k in ("水", "水流", "溪", "雨", "波浪"))
        lp1, lp2 = 0.0, 0.0
        for i in range(total):
            t = i / sr
            fade = min(1.0, t / 0.35) * min(1.0, (real_dur - t) / 0.45)
            swell = 0.65 + 0.35 * math.sin(2 * math.pi * 0.22 * t)
            white = rng.uniform(-1.0, 1.0)
            if is_water:
                alpha = 0.16 + 0.08 * math.sin(2 * math.pi * 1.7 * t)
                lp1 += alpha * (white - lp1)
                lp2 += 0.28 * (lp1 - lp2)
                sample = (lp1 - lp2) * 1.45
            else:
                alpha = 0.035 + 0.025 * math.sin(2 * math.pi * 0.18 * t)
                lp1 += alpha * (white - lp1)
                lp2 += alpha * (lp1 - lp2)
                sample = lp2 * 2.2
            add_wave(i, 0.40 * fade * swell * sample)

    # 6. 纸张 / 展开 / 衣料 / 沙沙声（高通颗粒噪声脉冲）
    if any(k in text for k in ("纸", "展开", "翻页", "衣", "布", "摩擦", "沙沙")):
        matched_any = True
        bursts = [0.22]
        if real_dur >= 2.5:
            bursts.append(real_dur * 0.45)
        if real_dur >= 5.5:
            bursts.append(real_dur * 0.75)
        lp = 0.0
        for b_t in bursts:
            b_i = int(b_t * sr)
            b_len = min(total - b_i, int(sr * 0.55))
            for j in range(b_len):
                t = j / sr
                white = rng.uniform(-1.0, 1.0)
                lp += 0.32 * (white - lp)
                hp = white - lp
                flutter = 0.55 + 0.45 * math.sin(2 * math.pi * 19.0 * t + rng.uniform(-0.3, 0.3))
                env = math.sin(math.pi * (j / max(1, b_len))) ** 1.3
                add_wave(b_i + j, 0.38 * env * flutter * hp)

    # 7. 未命中特定关键词时的温和氛围垫底兜底
    if not matched_any:
        lp = 0.0
        for i in range(total):
            t = i / sr
            fade = min(1.0, t / 0.25) * min(1.0, (real_dur - t) / 0.35)
            lp += 0.04 * (rng.uniform(-1.0, 1.0) - lp)
            add_wave(i, 0.25 * fade * lp)

    # 限幅归一化 + 首尾微淡入淡出防爆音
    peak = max((abs(x) for x in mix), default=0.0)
    scale = (0.86 / peak) if peak > 0.86 else 1.0
    fade_in_n = min(total, int(sr * 0.015))
    fade_out_n = min(total, int(sr * 0.06))

    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i, val in enumerate(mix):
            env = 1.0
            if i < fade_in_n:
                env *= i / max(1, fade_in_n)
            if i >= total - fade_out_n:
                env *= (total - 1 - i) / max(1, fade_out_n)
            pcm = int(32767 * max(-1.0, min(1.0, val * scale * env)))
            frames.extend(struct.pack("<h", pcm))
        wf.writeframes(bytes(frames))

    return buf.getvalue()
def safe_filename(text: str, max_len: int = 18) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(text).strip())
    return cleaned[:max_len].strip("_") or "背景音"

# ==============================================================================
# 🖥️ 【UI 界面渲染】
# ==============================================================================
st.title("🎧 背景音与动效音控制台")

HF_TOKEN = get_config(["HF_TOKEN", "hf_token"])
GEMINI_API_KEY = get_config([
    "GEMINI_API_KEY",
    "gemini_api_key",
    "GOOGLE_API_KEY",
    "google_api_key",
    "api_key",
])

c_tab, c_mode, c_btn = st.columns([1.2, 2.2, 1.1])
with c_tab:
    target_tab = st.selectbox("📑 目标工作表", options=["motion-Script", "toonflow-story-Script"], index=0)
with c_mode:
    sfx_engine = st.selectbox(
        "🔊 音效生成引擎",
        options=[
            "⚡ 全本地代码声学合成（零额度消耗 · 毫秒出音 · 支持古琴/钟声/金属/微风/纸张/UI）",
            "🎛️ 云端 MMAudio AI 模式（需 Hugging Face Token · 易受限额影响）",
        ],
    )
    use_builtin_fast = sfx_engine.startswith("⚡")
def _norm_seq(val, fallback: int) -> str:
    raw = str(val if val is not None else "").strip()
    if not raw:
        return str(fallback)
    try:
        number = float(raw)
        if number.is_integer():
            return str(int(number))
    except (TypeError, ValueError):
        pass
    return raw

with c_btn:
    st.write("")
    st.write("")
    if st.button("📥 读取最新表格", help="从 Google 表格同步最新增删改，并按【序号】自动重排已生成的音效与图文缓存，不会清空旧素材", use_container_width=True):
        with st.spinner(f"正在同步 {target_tab} 并重排素材标签..."):
            try:
                old_df = st.session_state.get("sfx_df")
                old_records = old_df.to_dict("records") if (old_df is not None and not old_df.empty) else (st.session_state.get("script_data") or [])
                df_new, prompt_new = fetch_script_and_prompt(target_tab)
                new_records = df_new.to_dict("records") if not df_new.empty else []

                if old_records:
                    # 1. 按【序号】暂存本页已生成的音效
                    old_sfx_by_seq = {}
                    for old_i, old_r in enumerate(old_records):
                        seq_norm = _norm_seq(old_r.get("序号", ""), old_i + 1)
                        if old_i in st.session_state["sfx_cache"]:
                            old_sfx_by_seq[seq_norm] = st.session_state["sfx_cache"][old_i]
                        elif old_i in st.session_state["sfx_final_cache"]:
                            old_sfx_by_seq[seq_norm] = st.session_state["sfx_final_cache"][old_i]


                    rebuilt_sfx = {}
                    rebuilt_sfx_final = {}
                    for new_i, new_r in enumerate(new_records):
                        seq_norm = _norm_seq(new_r.get("序号", ""), new_i + 1)
                        if seq_norm in old_sfx_by_seq:
                            rebuilt_sfx[int(new_i)] = old_sfx_by_seq[seq_norm]
                            rebuilt_sfx_final[int(new_i)] = old_sfx_by_seq[seq_norm]

                    st.session_state["sfx_cache"].clear()
                    st.session_state["sfx_cache"].update(rebuilt_sfx)
                    st.session_state["sfx_final_cache"].clear()
                    st.session_state["sfx_final_cache"].update(rebuilt_sfx_final)

                    # 2. 同步按【序号】重排前两页的图文与配音缓存
                    cross_keys = ["bg_raw_cache", "px_video_cache", "px_offset_map", "visual_cache", "voice_cache"]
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

                st.session_state["sfx_df"] = df_new
                st.session_state["sfx_sheet_prompt"] = prompt_new
                st.session_state["script_data"] = new_records
                if "shared_script_df" in st.session_state:
                    st.session_state["shared_script_df"] = df_new.copy()
                st.rerun()
            except Exception as e:
                st.error(f"读取失败：{e}")

# 若刚从 voice.py 生成完配音切过来，自动同步最新时长并拉取一次 prompt
if "shared_script_df" in st.session_state:
    st.session_state["sfx_df"] = st.session_state["shared_script_df"].copy()
    if "sfx_sheet_prompt" not in st.session_state:
        try:
            st.session_state["sfx_sheet_prompt"] = fetch_prompt_only()
        except Exception:
            st.session_state["sfx_sheet_prompt"] = ""

current_prompt = st.session_state.get("sfx_sheet_prompt", "")
if current_prompt:
    with st.expander("📝 当前已加载的【背景音】Prompt（来自 Google 表格 prompt 页）", expanded=False):
        st.text(current_prompt)

df = st.session_state.get("sfx_df")
if df is not None and not df.empty:
    show_cols = [c for c in ["序号", "片段", "片段时长", "背景音"] if c in df.columns]
    edited_df = st.data_editor(
        df[show_cols] if show_cols else df,
        use_container_width=True,
        num_rows="dynamic",
    )

    if "背景音" not in edited_df.columns:
        st.warning("表格中未找到 `背景音` 列。")
    else:
        # 过滤掉空值和 "none"
        valid_mask = (
            edited_df["背景音"].notna()
            & (edited_df["背景音"].astype(str).str.strip() != "")
            & (edited_df["背景音"].astype(str).str.strip().str.lower() != "none")
        )
        valid_rows = edited_df[valid_mask].copy()
        st.info(f"共检测到 **{len(valid_rows)}** 条有效音效需求（已自动跳过 `none` 静音镜头）。")

       # 1. 一键批量生成全部音效
        if st.button(
            f"🚀 一键生成全部 {len(valid_rows)} 条音效",
            type="primary",
            use_container_width=True,
            disabled=len(valid_rows) == 0,
        ):
            # 分离需要调用 MMAudio 的任务（本地声学模式下全部本地生成，0 云端请求）
            mm_tasks = []
            if not use_builtin_fast:
                for raw_idx, row in valid_rows.iterrows():
                    seq = str(row.get("序号", raw_idx + 1)).strip() or str(raw_idx + 1)
                    row_key = int(raw_idx)
                    cn_desc = str(row["背景音"]).strip()
                    mm_tasks.append({
                        "id": row_key,
                        "scene": str(row.get("片段", "")).strip(),
                        "sfx": cn_desc,
                    })

            mm_client = None
            en_map = {}
            if mm_tasks:
                if not HF_TOKEN.strip():
                    st.error("存在需要 MMAudio 生成的环境音效，请先在 Secrets 中配置 `HF_TOKEN`。")
                    st.stop()
                with st.spinner("正在连接 MMAudio 并翻译声学提示词..."):
                    mm_client = get_mmaudio_client(HF_TOKEN)
                    en_map = translate_scene_sfx_with_gemini(GEMINI_API_KEY, mm_tasks, current_prompt)

            progress = st.progress(0)
            status = st.empty()
            for step_i, (raw_idx, row) in enumerate(valid_rows.iterrows()):
                seq = str(row.get("序号", raw_idx + 1)).strip() or str(raw_idx + 1)
                row_key = int(raw_idx)
                cn_desc = str(row["背景音"]).strip()
                try:
                    dur = float(row.get("片段时长", 6.0))
                except (ValueError, TypeError):
                    dur = 6.0
                dur = max(1.0, min(20.0, dur))
                # 本地代码声学合成
                builtin_wav = synthesize_procedural_sfx(cn_desc, dur) if use_builtin_fast else None
                if builtin_wav:
                    fname = f"片段{seq}_声学_{safe_filename(cn_desc)}.wav"
                    old_ver = st.session_state["sfx_cache"].get(row_key, {}).get("ver", 0)
                    item_data = {
                        "filename": fname,
                        "bytes": builtin_wav,
                        "cn_desc": cn_desc,
                        "en_prompt": f"[本地物理声学合成] {cn_desc}",
                        "dur": dur,
                        "ver": old_ver + 1,
                    }
                    st.session_state["sfx_cache"][row_key] = item_data
                    st.session_state["sfx_final_cache"][int(raw_idx)] = item_data
                else:
                    en_prompt = en_map.get(row_key, cn_desc)
                    # UI 短动效在 MMAudio 中限制为 1.5s 避免拖沓，环境音按片段时长生成
                    gen_dur = 1.5 if cn_desc.lower() in ("whoosh", "pop", "ding") else dur
                    status.info(f"正在生成片段 {seq}（{gen_dur:.1f}s）：{cn_desc} → `{en_prompt}`")
                    try:
                        audio_path = call_mmaudio_api(
                            mm_client,
                            en_prompt,
                            "music, speech, talking",
                            -1,
                            25,
                            4.5,
                            gen_dur,
                        )
                        ext = os.path.splitext(audio_path)[1] or ".flac"
                        fname = f"片段{seq}_背景_{safe_filename(cn_desc)}{ext}"
                        old_ver = st.session_state["sfx_cache"].get(row_key, {}).get("ver", 0)
                        with open(audio_path, "rb") as f:
                            item_data = {
                                "filename": fname,
                                "bytes": f.read(),
                                "cn_desc": cn_desc,
                                "en_prompt": en_prompt,
                                "dur": gen_dur,
                                "ver": old_ver + 1,
                            }
                        st.session_state["sfx_cache"][row_key] = item_data
                        st.session_state["sfx_final_cache"][int(raw_idx)] = item_data
                    except Exception as e:
                        st.error(f"片段 {seq} 生成失败：{e}")
                progress.progress((step_i + 1) / len(valid_rows))
            status.success("✅ 全部音效已生成并缓存在内存中，可直接前往最终成片页合成视频！")
            st.rerun()
            
        # 2. 备用打包下载按钮（低调次级样式，不干扰全自动流程）
        sfx_cache = st.session_state["sfx_cache"]
        ordered_items = []
        for raw_idx, row in valid_rows.iterrows():
            seq = str(row.get("序号", raw_idx + 1)).strip() or str(raw_idx + 1)
            row_key = int(raw_idx)
            if row_key in sfx_cache:
                ordered_items.append(sfx_cache[row_key])

        if ordered_items:
            zip_buf = BytesIO()
            with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for item in ordered_items:
                    zf.writestr(item["filename"], item["bytes"])

            st.download_button(
                label=f"⬇️ 备用：打包下载已生成的 {len(ordered_items)} 条音效 (.zip)",
                data=zip_buf.getvalue(),
                file_name="Motion_SFX_Pack.zip",
                mime="application/zip",
                use_container_width=True,
            )

        # 3. 分段明细（支持单条试听与独立覆盖重做）
        st.markdown("---")
        st.markdown("### 分段音效明细（支持单条试听与独立覆盖重做）")

        for raw_idx, row in valid_rows.iterrows():
            seq = str(row.get("序号", raw_idx + 1)).strip() or str(raw_idx + 1)
            row_key = int(raw_idx)
            cn_desc = str(row["背景音"]).strip()
            scene_desc = str(row.get("片段", "")).strip()

            try:
                dur = float(row.get("片段时长", 6.0))
            except (ValueError, TypeError):
                dur = 6.0
            dur = max(1.0, min(20.0, dur))

            cached = sfx_cache.get(row_key)
            badge = f"✅ 已缓存 `{cached['filename']}`" if cached else "⚪ 待生成"

            with st.expander(f"🔊 片段 {seq}（{cn_desc}） ｜ {badge}", expanded=True):
                ac1, ac2 = st.columns([3.5, 1])
                with ac1:
                    if cached:
                        en_key = f"bgm_en_{row_key}_{cached.get('ver', 0)}"
                        st.text_input(
                            "声学提示词（可直接修改为环境描述后点右侧走 MMAudio 重做）",
                            value=cached["en_prompt"],
                            key=en_key,
                        )
                        st.audio(cached["bytes"])
                    else:
                        st.caption("尚未生成此条音效，点击右侧按钮单独生成。")

                with ac2:
                    st.write("")
                    btn_text = "🔄 重新生成并覆盖" if cached else "▶️ 单独生成此条"
                    if st.button(btn_text, key=f"regen_bgm_{row_key}", use_container_width=True):
                        with st.spinner(f"正在生成片段 {seq}..."):
                            try:
                                edited_en = (
                                    st.session_state.get(
                                        f"bgm_en_{row_key}_{cached.get('ver', 0)}", ""
                                    ).strip()
                                    if cached
                                    else ""
                                )
                                builtin_wav = synthesize_procedural_sfx(cn_desc, dur) if use_builtin_fast else None
                                if builtin_wav:
                                    fname = f"片段{seq}_声学_{safe_filename(cn_desc)}.wav"
                                    old_ver = cached.get("ver", 0) if cached else 0
                                    item_data = {
                                        "filename": fname,
                                        "bytes": builtin_wav,
                                        "cn_desc": cn_desc,
                                        "en_prompt": f"[本地物理声学合成] {cn_desc}",
                                        "dur": dur,
                                        "ver": old_ver + 1,
                                    }
                                    st.session_state["sfx_cache"][row_key] = item_data
                                    st.session_state["sfx_final_cache"][int(raw_idx)] = item_data
                                    st.rerun()
                                else:
                                    if not HF_TOKEN.strip():
                                        st.error("请先配置 Hugging Face Token（HF_TOKEN）。")
                                    else:
                                        if cached and cached["cn_desc"] == cn_desc and edited_en and not edited_en.startswith("[内置"):
                                            final_en = edited_en
                                        else:
                                            one_task = [{"id": row_key, "scene": scene_desc, "sfx": cn_desc}]
                                            en_map = translate_scene_sfx_with_gemini(GEMINI_API_KEY, one_task, current_prompt)
                                            final_en = en_map.get(row_key, cn_desc)

                                        gen_dur = 1.5 if cn_desc.lower() in ("whoosh", "pop", "ding") else dur
                                        mm_client = get_mmaudio_client(HF_TOKEN)
                                        audio_path = call_mmaudio_api(
                                            mm_client,
                                            final_en,
                                            "music, speech, talking",
                                            -1,
                                            25,
                                            4.5,
                                            gen_dur,
                                        )
                                        ext = os.path.splitext(audio_path)[1] or ".flac"
                                        fname = f"片段{seq}_背景_{safe_filename(cn_desc)}{ext}"
                                        old_ver = cached.get("ver", 0) if cached else 0
                                        with open(audio_path, "rb") as f:
                                            item_data = {
                                                "filename": fname,
                                                "bytes": f.read(),
                                                "cn_desc": cn_desc,
                                                "en_prompt": final_en,
                                                "dur": gen_dur,
                                                "ver": old_ver + 1,
                                            }
                                        st.session_state["sfx_cache"][row_key] = item_data
                                        st.session_state["sfx_final_cache"][int(raw_idx)] = item_data
                                        st.rerun()
                            except Exception as e:
                                st.error(f"片段 {seq} 生成失败：{e}")
else:
    st.info("点击右上角「📥 读取最新表格」加载数据。")
