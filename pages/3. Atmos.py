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
for _k, _v in _store.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v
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
# 🎛️ 【MMAudio 云端声学引擎（完整保留原功能，适合环境氛围与复杂音效）】
# ==============================================================================
def get_mmaudio_client(hf_token: str) -> Client:
    token = (hf_token or "").strip() or None
    try:
        return Client("hkchengrex/MMAudio", token=token)
    except TypeError:
        return Client("hkchengrex/MMAudio", hf_token=token)


def call_mmaudio_api(client: Client, *args):
    last_err = None
    for attempt in range(3):
        try:
            res = client.predict(*args, api_name="/text_to_audio")
            if isinstance(res, (tuple, list)):
                for item in res:
                    if isinstance(item, str) and os.path.exists(item):
                        return item
                    if isinstance(item, dict):
                        p = item.get("path") or item.get("video") or item.get("audio")
                        if p:
                            return p
                return str(res[0])
            if isinstance(res, dict):
                return res.get("path") or res.get("video") or res.get("audio") or str(res)
            return res
        except Exception as e:
            last_err = e
            if "quota" in str(e).lower():
                raise RuntimeError(f"ZeroGPU 算力受限（请检查 Token 是否为 Read 类型）：{e}")
            if attempt < 2:
                time.sleep(3)
    raise RuntimeError(f"MMAudio 接口调用失败: {last_err}")


def translate_scene_sfx_with_gemini(
    api_key: str, tasks: list[dict], sheet_prompt: str
) -> dict[str, str]:
    if not tasks or not api_key.strip():
        return {t["id"]: t["sfx"] for t in tasks}

    # 为内置短标签提供默认英文声学映射兜底
    builtin_en = {
        "whoosh": "clean fast UI swoosh transition sound effect, crisp studio quality",
        "pop": "crisp soft UI bubble pop notification sound effect",
        "ding": "clear gentle bell ding highlight sound effect",
    }

    if not sheet_prompt.strip():
        return {t["id"]: builtin_en.get(t["sfx"].lower(), t["sfx"]) for t in tasks}

    full_prompt = (
        f"{sheet_prompt.strip()}\n\n"
        f"分镜列表：{json.dumps(tasks, ensure_ascii=False)}"
    )
    try:
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        resp = requests.post(
            url,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key.strip(),
            },
            json={"contents": [{"role": "user", "parts": [{"text": full_prompt}]}]},
            timeout=45,
        )
        if resp.status_code != 200:
            return {t["id"]: builtin_en.get(t["sfx"].lower(), t["sfx"]) for t in tasks}
        raw_text = (
            resp.json()
            .get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
        mapping = json.loads(raw_text)
        return {
            t["id"]: mapping.get(t["id"], builtin_en.get(t["sfx"].lower(), t["sfx"]))
            for t in tasks
        }
    except Exception:
        return {t["id"]: builtin_en.get(t["sfx"].lower(), t["sfx"]) for t in tasks}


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

st.session_state["sfx_cache"] = _store["sfx_cache"]
st.session_state["sfx_final_cache"] = _store["sfx_final_cache"]

c_tab, c_mode, c_btn = st.columns([1.2, 2.2, 1.1])
with c_tab:
    target_tab = st.selectbox("📑 目标工作表", options=["motion-Script", "toonflow-story-Script"], index=0)
with c_mode:
    sfx_engine = st.selectbox(
        "🔊 音效生成引擎",
        options=[
            "⚡ 混合智能模式（whoosh/pop/ding 毫秒内置合成 · 其余走 MMAudio AI）",
            "🎛️ 全量 MMAudio AI 模式（所有音效均通过 Hugging Face 生成）",
        ],
    )
    use_builtin_fast = sfx_engine.startswith("⚡")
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
                        raw_seq = str(old_r.get("序号", old_i + 1)).strip() or str(old_i + 1)
                        old_key = f"{old_i}_{raw_seq}"
                        if old_key in st.session_state["sfx_cache"]:
                            old_sfx_by_seq[seq_norm] = st.session_state["sfx_cache"][old_key]
                        elif old_i in st.session_state["sfx_final_cache"]:
                            old_sfx_by_seq[seq_norm] = st.session_state["sfx_final_cache"][old_i]

                    rebuilt_sfx = {}
                    rebuilt_sfx_final = {}
                    for new_i, new_r in enumerate(new_records):
                        seq_norm = _norm_seq(new_r.get("序号", ""), new_i + 1)
                        raw_seq = str(new_r.get("序号", new_i + 1)).strip() or str(new_i + 1)
                        if seq_norm in old_sfx_by_seq:
                            rebuilt_sfx[f"{new_i}_{raw_seq}"] = old_sfx_by_seq[seq_norm]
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
            # 分离需要调用 MMAudio 的任务
            mm_tasks = []
            for raw_idx, row in valid_rows.iterrows():
                seq = str(row.get("序号", raw_idx + 1)).strip() or str(raw_idx + 1)
                row_key = f"{raw_idx}_{seq}"
                cn_desc = str(row["背景音"]).strip()
                if not (use_builtin_fast and cn_desc.lower() in ("whoosh", "pop", "ding")):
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
                row_key = f"{raw_idx}_{seq}"
                cn_desc = str(row["背景音"]).strip()

                try:
                    dur = float(row.get("片段时长", 6.0))
                except (ValueError, TypeError):
                    dur = 6.0
                dur = max(1.0, min(20.0, dur))

                # 优先判断是否走内置极速合成
                builtin_wav = synthesize_builtin_ui_sfx(cn_desc) if use_builtin_fast else None
                if builtin_wav:
                    fname = f"片段{seq}_动效_{safe_filename(cn_desc)}.wav"
                    old_ver = st.session_state["sfx_cache"].get(row_key, {}).get("ver", 0)
                    item_data = {
                        "filename": fname,
                        "bytes": builtin_wav,
                        "cn_desc": cn_desc,
                        "en_prompt": f"[内置清脆UI音效] {cn_desc}",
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
            row_key = f"{raw_idx}_{seq}"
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
            row_key = f"{raw_idx}_{seq}"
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
                                builtin_wav = (
                                    synthesize_builtin_ui_sfx(cn_desc)
                                    if (use_builtin_fast and not edited_en.startswith("[内置") and edited_en == "")
                                    else None
                                )
                                if builtin_wav:
                                    fname = f"片段{seq}_动效_{safe_filename(cn_desc)}.wav"
                                    old_ver = cached.get("ver", 0) if cached else 0
                                    item_data = {
                                        "filename": fname,
                                        "bytes": builtin_wav,
                                        "cn_desc": cn_desc,
                                        "en_prompt": f"[内置清脆UI音效] {cn_desc}",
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
