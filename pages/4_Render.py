import base64
import gc
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import streamlit as st

from render_engine import (
    DEFAULT_BGM_VOLUME,
    DEFAULT_KEN_BURNS,
    DEFAULT_SFX_VOLUME,
    GH_JOB_BRANCH,
    GH_RELEASE_TAG,
    GH_WORKFLOW_FILE,
    MEDIA_CACHE_DIR,
    PREVIEW_MAX_SIDE,
    RESOLUTION_OPTIONS,
    _media_suffix,
    _normalize_seq_value,
    build_ready_scenes,
    compose_scene_preview,
    fetch_motion_records,
    get_env_or_secret,
    get_motion_worksheet,
    parse_resolution_choice,
    run_ffmpeg,
)

st.set_page_config(page_title="全自动视频合成中心", page_icon="🎞️", layout="wide")


# ==============================================================================
# 💾 【跨页面持久化缓存初始化（100% 保留原键名，不破坏前3页与后续 Poster 衔接）】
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
        "gh_active_job_id": None,
        "gh_active_run_id": None,
        "gh_synced_job_id": None,
    }


def _rebind_local_media_by_seq(records: list[dict]):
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

    if os.path.isdir(MEDIA_CACHE_DIR):
        bg_cache = st.session_state.setdefault("bg_raw_cache", _store.setdefault("bg_raw_cache", {}))
        vid_cache = st.session_state.setdefault("px_video_cache", _store.setdefault("px_video_cache", {}))
        fv_cache = st.session_state.setdefault("frame_video_cache", _store.setdefault("frame_video_cache", {}))
        fv_mode = st.session_state.setdefault("frame_video_mode_map", _store.setdefault("frame_video_mode_map", {}))
        for seq, idx in seq_to_new_idx.items():
            token = urllib.parse.quote(seq, safe="")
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


def _sync_merged_durations_to_sheet(scenes: list[dict]) -> int:
    ws = get_motion_worksheet()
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
# ☁️ 【GitHub Actions 任务调度、去重分片上传与成片同步（Public/Private 全兼容）】
# ==============================================================================
def _get_github_config() -> tuple[str, str]:
    token = get_env_or_secret(["GITHUB_TOKEN", "github_token", "GH_TOKEN"])
    repo = get_env_or_secret(["GITHUB_REPO", "github_repo", "GITHUB_REPOSITORY"])
    if not token or not repo:
        raise RuntimeError(
            "未配置 GITHUB_TOKEN 或 GITHUB_REPO。请在 Streamlit Cloud 的 Settings -> Secrets 中添加：\n"
            'GITHUB_TOKEN = "ghp_你的令牌"\n'
            'GITHUB_REPO = "你的用户名/toonflow-video"'
        )
    return str(token).strip(), str(repo).strip()


def _gh_request(url: str, token: str, method: str = "GET", payload: dict | None = None, accept: str = "application/vnd.github+json") -> bytes:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Toonflow-Streamlit-Dispatcher",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"GitHub API 请求失败 ({e.code}): {err_body[:400]}")


def _ensure_job_branch(repo: str, token: str, branch: str = GH_JOB_BRANCH) -> str:
    """确保隔离的中转分支 render-jobs 存在，若不存在则自动基于默认分支创建。"""
    ref_url = f"https://api.github.com/repos/{repo}/git/ref/heads/{urllib.parse.quote(branch)}"
    try:
        ref_info = json.loads(_gh_request(ref_url, token).decode("utf-8"))
        return ref_info["object"]["sha"]
    except RuntimeError:
        repo_info = json.loads(_gh_request(f"https://api.github.com/repos/{repo}", token).decode("utf-8"))
        default_branch = repo_info.get("default_branch", "main")
        base_ref = json.loads(
            _gh_request(f"https://api.github.com/repos/{repo}/git/ref/heads/{urllib.parse.quote(default_branch)}", token).decode("utf-8")
        )
        base_sha = base_ref["object"]["sha"]
        created = json.loads(
            _gh_request(
                f"https://api.github.com/repos/{repo}/git/refs",
                token,
                "POST",
                {"ref": f"refs/heads/{branch}", "sha": base_sha},
            ).decode("utf-8")
        )
        return created["object"]["sha"]


def dispatch_render_job_to_github(
    scenes: list[dict],
    target_size: tuple[int, int],
    enable_ken_burns: bool,
    enable_subtitles: bool,
    sfx_volume: float,
    bgm_bytes: bytes | None,
    bgm_volume: float,
    status_box,
    progress_bar,
) -> str:
    """将去重后的素材分片上传到 render-jobs 分支，并触发 GitHub Actions 后台渲染。"""
    token, repo = _get_github_config()
    job_id = f"job_{int(time.time())}_{os.urandom(3).hex()}"
    job_prefix = f"jobs/{job_id}/"

    status_box.info("🔗 正在连接 GitHub 仓库并准备隔离传输通道...")
    latest_commit_sha = _ensure_job_branch(repo, token, GH_JOB_BRANCH)
    commit_info = json.loads(
        _gh_request(f"https://api.github.com/repos/{repo}/git/commits/{latest_commit_sha}", token).decode("utf-8")
    )
    base_tree_sha = commit_info["tree"]["sha"]

    # 按 SHA256 去重：同一段背景视频、画框视频或合并配音只上传一次！
    uploaded_hashes: dict[str, str] = {}
    tree_entries: list[dict] = []

    def _stage_blob(raw_bytes: bytes | None, ext_hint: str) -> str | None:
        if not raw_bytes:
            return None
        digest = hashlib.sha256(raw_bytes).hexdigest()[:24]
        if digest in uploaded_hashes:
            return uploaded_hashes[digest]
        rel_name = f"assets/{digest}{ext_hint}"
        b64_str = base64.b64encode(raw_bytes).decode("ascii")
        blob_resp = json.loads(
            _gh_request(
                f"https://api.github.com/repos/{repo}/git/blobs",
                token,
                "POST",
                {"content": b64_str, "encoding": "base64"},
            ).decode("utf-8")
        )
        tree_entries.append({
            "path": f"{job_prefix}{rel_name}",
            "mode": "100644",
            "type": "blob",
            "sha": blob_resp["sha"],
        })
        uploaded_hashes[digest] = rel_name
        return rel_name

    serialized_scenes = []
    total_steps = len(scenes) + 2
    for idx, sc in enumerate(scenes):
        status_box.info(f"📤 正在打包并上传第 {idx + 1}/{len(scenes)} 镜素材（自动去重中）...")
        bg_kind = sc.get("bg_media_kind", "image")
        bg_motion_b = sc.get("bg_motion_bytes")
        raw_bg_b = sc.get("raw_bg_bytes")
        px_vid_b = sc.get("px_video_bytes")
        fv_b = sc.get("frame_video_bytes")

        sc_payload = {
            "idx": sc["idx"],
            "seq": sc["seq"],
            "row": sc["row"],
            "duration": sc["duration"],
            "frame_count": sc["frame_count"],
            "timeline_start": sc["timeline_start"],
            "timeline_end": sc["timeline_end"],
            "voice_text": sc["voice_text"],
            "voice_start": sc["voice_start"],
            "bg_media_kind": bg_kind,
            "bg_video_start": sc.get("bg_video_start", 0.0),
            "frame_video_start": sc.get("frame_video_start", 0.0),
            "raw_bg_file": _stage_blob(raw_bg_b, ".bin"),
            "px_video_file": _stage_blob(px_vid_b, _media_suffix(px_vid_b, "video") if px_vid_b else ".mp4"),
            "bg_motion_file": _stage_blob(bg_motion_b, _media_suffix(bg_motion_b, bg_kind) if bg_motion_b else ".mp4"),
            "frame_video_file": _stage_blob(fv_b, _media_suffix(fv_b, "video") if fv_b else ".mp4"),
            "voice_file": _stage_blob(sc.get("voice_bytes"), ".audio"),
            "voice_source_file": _stage_blob(sc.get("voice_source_bytes"), ".audio"),
            "sfx_file": _stage_blob(sc.get("sfx_bytes"), ".audio"),
        }
        serialized_scenes.append(sc_payload)
        progress_bar.progress((idx + 1) / total_steps)

    bgm_rel = _stage_blob(bgm_bytes, ".audio") if bgm_bytes else None
    manifest = {
        "job_id": job_id,
        "width": target_size[0],
        "height": target_size[1],
        "enable_ken_burns": enable_ken_burns,
        "enable_subtitles": enable_subtitles,
        "sfx_volume": sfx_volume,
        "bgm_volume": bgm_volume,
        "bgm_file": bgm_rel,
        "scenes": serialized_scenes,
    }
    manifest_b64 = base64.b64encode(json.dumps(manifest, ensure_ascii=False).encode("utf-8")).decode("ascii")
    manifest_blob = json.loads(
        _gh_request(
            f"https://api.github.com/repos/{repo}/git/blobs",
            token,
            "POST",
            {"content": manifest_b64, "encoding": "base64"},
        ).decode("utf-8")
    )
    tree_entries.append({
        "path": f"{job_prefix}manifest.json",
        "mode": "100644",
        "type": "blob",
        "sha": manifest_blob["sha"],
    })

    status_box.info("📦 正在提交云端渲染任务包并唤醒 GitHub Actions（16GB 内存渲染器）...")
    new_tree = json.loads(
        _gh_request(
            f"https://api.github.com/repos/{repo}/git/trees",
            token,
            "POST",
            {"base_tree": base_tree_sha, "tree": tree_entries},
        ).decode("utf-8")
    )
    new_commit = json.loads(
        _gh_request(
            f"https://api.github.com/repos/{repo}/git/commits",
            token,
            "POST",
            {
                "message": f"Enqueue render job {job_id} ({len(scenes)} scenes)",
                "tree": new_tree["sha"],
                "parents": [latest_commit_sha],
            },
        ).decode("utf-8")
    )
    _gh_request(
        f"https://api.github.com/repos/{repo}/git/refs/heads/{urllib.parse.quote(GH_JOB_BRANCH)}",
        token,
        "PATCH",
        {"sha": new_commit["sha"], "force": True},
    )
    progress_bar.progress((len(scenes) + 1) / total_steps)

    # 触发 workflow_dispatch
    repo_info = json.loads(_gh_request(f"https://api.github.com/repos/{repo}", token).decode("utf-8"))
    default_branch = repo_info.get("default_branch", "main")
    _gh_request(
        f"https://api.github.com/repos/{repo}/actions/workflows/{urllib.parse.quote(GH_WORKFLOW_FILE)}/dispatches",
        token,
        "POST",
        {"ref": default_branch, "inputs": {"job_id": job_id}},
    )
    progress_bar.progress(1.0)
    return job_id


def check_github_render_status(job_id: str | None = None) -> dict:
    """查询 GitHub Actions 最新渲染流水线状态，以及 Release 中是否已生成对应 MP4。"""
    token, repo = _get_github_config()
    runs_url = f"https://api.github.com/repos/{repo}/actions/workflows/{urllib.parse.quote(GH_WORKFLOW_FILE)}/runs?per_page=5"
    runs_data = json.loads(_gh_request(runs_url, token).decode("utf-8"))
    runs = runs_data.get("workflow_runs", [])
    latest_run = runs[0] if runs else None

    asset_info = None
    try:
        rel_url = f"https://api.github.com/repos/{repo}/releases/tags/{urllib.parse.quote(GH_RELEASE_TAG)}"
        rel_data = json.loads(_gh_request(rel_url, token).decode("utf-8"))
        assets = rel_data.get("assets", [])
        if job_id:
            target_names = (f"output_{job_id}.mp4", f"final_{job_id}.mp4")
            for a in assets:
                if a.get("name") in target_names:
                    asset_info = a
                    break
        else:
            mp4_assets = [a for a in assets if a.get("name", "").endswith(".mp4")]
            if mp4_assets:
                asset_info = max(mp4_assets, key=lambda x: x.get("updated_at", ""))
    except RuntimeError:
        pass

    return {
        "latest_run": latest_run,
        "asset": asset_info,
        "repo": repo,
    }


def download_release_mp4_to_local(asset: dict) -> tuple[str, str]:
    """从 GitHub Release 拉取已渲染的高清成片（支持私有仓库鉴权），写入本地并生成轻量预览供页面与 Poster 使用。"""
    token, _ = _get_github_config()
    asset_api_url = asset["url"]
    mp4_bytes = _gh_request(asset_api_url, token, accept="application/octet-stream")
    if not mp4_bytes or len(mp4_bytes) < 1024:
        raise RuntimeError("从 GitHub Release 下载的 MP4 文件为空或损坏。")

    persist_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
    os.makedirs(persist_dir, exist_ok=True)
    export_stamp = time.time_ns()
    out_disk_path = os.path.join(persist_dir, f"final_video_{export_stamp}.mp4")
    with open(out_disk_path, "wb") as f:
        f.write(mp4_bytes)
    del mp4_bytes
    gc.collect()

    preview_path = os.path.join(persist_dir, f"preview_{export_stamp}.mp4")
    try:
        run_ffmpeg([
            "ffmpeg", "-y", "-i", out_disk_path,
            "-vf", f"scale={PREVIEW_MAX_SIDE}:{PREVIEW_MAX_SIDE}:force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-threads", "1",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", preview_path,
        ])
    except Exception:
        preview_path = out_disk_path

    if not os.path.isfile(preview_path) or os.path.getsize(preview_path) < 1024:
        preview_path = out_disk_path
    return out_disk_path, preview_path


# ==============================================================================
# 🖥️ 【Streamlit UI 界面与云端渲染控制】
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
st.caption("数据先从 Google 表格抓取；图文素材与配音、背景音来自前三页缓存，核对通过后交由 GitHub Actions 高算力云端引擎渲染成片。")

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
                temp_scenes = build_ready_scenes(_store["script_data"], temp_caches, "auto", with_thumbs=False)
                has_merged_voice = any(sc.get("voice_source_bytes") for sc in temp_scenes)
                updated_rows = 0
                if has_merged_voice:
                    raw_records_no_dur = [{**r, "片段时长": ""} for r in _store["script_data"]]
                    pure_merged_scenes = build_ready_scenes(raw_records_no_dur, temp_caches, "auto", with_thumbs=False)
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
        temp_scenes = build_ready_scenes(_store["script_data"], temp_caches, "auto", with_thumbs=False)
        if any(sc.get("voice_source_bytes") for sc in temp_scenes):
            raw_records_no_dur = [{**r, "片段时长": ""} for r in _store["script_data"]]
            pure_merged_scenes = build_ready_scenes(raw_records_no_dur, temp_caches, "auto", with_thumbs=False)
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
scenes = build_ready_scenes(script_records, caches, voice_mode, with_thumbs=True)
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

# 实时同步分辨率比例与字幕开关
_cur_res = st.session_state.get("p4_res_choice", RESOLUTION_OPTIONS[0])
_preview_target_size = parse_resolution_choice(_cur_res)
_preview_show_sub = bool(st.session_state.get("p4_enable_subtitles", True))

st.subheader("2. 逐镜全图层合成预览（实时读取全局自定义配置）")
st.caption("已将底层背景 + 左侧画框视频 + 顶层人物 + 标题/图表/卡片 + 底部字幕按 render_engine.py 顶部【全局自定义配置区】参数实时叠加显示。")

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
        RESOLUTION_OPTIONS,
        key="p4_res_choice",
    )
    target_size = parse_resolution_choice(res_choice)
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

# 4. 提交任务到 GitHub Actions 云端渲染
all_ready = ready_count == len(scenes) and len(scenes) > 0

if _store.get("last_render_error"):
    st.error(_store["last_render_error"])

if st.button("🚀 提交到 GitHub Actions 云端合成完整视频", type="primary", disabled=not all_ready, width="stretch"):
    _store["last_render_error"] = None
    progress_bar = st.progress(0.0)
    status_box = st.empty()
    bgm_bytes = bgm_file.getvalue() if bgm_file else None
    try:
        gc.collect()
        job_id = dispatch_render_job_to_github(
            scenes=scenes,
            target_size=target_size,
            enable_ken_burns=enable_ken_burns,
            enable_subtitles=enable_subtitles,
            sfx_volume=sfx_volume,
            bgm_bytes=bgm_bytes,
            bgm_volume=bgm_volume,
            status_box=status_box,
            progress_bar=progress_bar,
        )
        _store["gh_active_job_id"] = job_id
        _store["gh_synced_job_id"] = None
        _store["gh_finished_job_id"] = None
        status_box.success(f"任务 `{job_id}` 已成功派发至 GitHub Actions！请点击下方「刷新云端渲染状态」查看进度。")
    except Exception as e:
        err_msg = f"云端任务派发失败：{e}"
        _store["last_render_error"] = err_msg
        status_box.error(err_msg)

# 5. 云端渲染状态追踪 & 成片同步（局部刷新：仅渲染中每10秒检查，成功/失败或空闲时完全静止）
st.divider()
st.subheader("4. 云端渲染进度与最终成片")


def _is_job_actively_rendering() -> bool:
    job_id = _store.get("gh_active_job_id")
    if not job_id:
        return False
    # 如果已经标记该任务结束（成功同步或失败终止），停止自动刷新
    if _store.get("gh_finished_job_id") == job_id:
        return False
    return True


@st.fragment(run_every=10 if _is_job_actively_rendering() else None)
def _render_cloud_status_panel():
    active_job_id = _store.get("gh_active_job_id")
    status_col1, status_col2 = st.columns([2.2, 1])
    with status_col1:
        if active_job_id:
            st.caption(f"当前追踪任务编号：`{active_job_id}`")
        else:
            st.caption("点击右侧按钮可随时拉取最近一次 GitHub Actions 云端渲染状态与成片。")
    with status_col2:
        refresh_clicked = st.button("🔄 刷新云端渲染状态 / 拉取成片", width="stretch")

    if refresh_clicked and active_job_id:
        # 手动点击刷新时，允许重新检查当前任务
        if _store.get("gh_finished_job_id") == active_job_id:
            _store["gh_finished_job_id"] = None

    if refresh_clicked or active_job_id:
        try:
            gh_state = check_github_render_status(active_job_id)
            latest_run = gh_state.get("latest_run")
            asset = gh_state.get("asset")

            if latest_run:
                run_status = latest_run.get("status")
                run_conclusion = latest_run.get("conclusion")
                run_url = latest_run.get("html_url", "")
                if run_status in ("queued", "in_progress", "waiting"):
                    st.info(f"⏳ GitHub Actions 正在云端渲染中（状态：`{run_status}`，每10秒自动检测）... [查看后台实时日志]({run_url})")
                elif run_status == "completed" and run_conclusion == "success":
                    st.success(f"✅ 云端渲染任务已完成！[查看 Actions 运行详情]({run_url})")
                elif run_status == "completed":
                    st.error(f"❌ 云端渲染失败（结果：`{run_conclusion}`），已停止自动刷新：[查看错误日志]({run_url})")
                    if active_job_id:
                        _store["gh_finished_job_id"] = active_job_id

            if asset:
                asset_tag = f"{asset.get('name')}_{asset.get('updated_at')}"
                cur_mp4 = _store.get("final_rendered_mp4")
                need_sync = (
                    _store.get("gh_synced_job_id") != asset_tag
                    or not (isinstance(cur_mp4, str) and os.path.isfile(cur_mp4))
                )
                if need_sync:
                    with st.spinner("📥 检测到新成片已就绪，正在下载并自动替换旧视频..."):
                        old_mp4 = _store.get("final_rendered_mp4")
                        old_preview = _store.get("final_rendered_preview")
                        local_mp4, local_preview = download_release_mp4_to_local(asset)

                        _store["final_rendered_mp4"] = local_mp4
                        _store["final_rendered_preview"] = local_preview
                        _store["gh_synced_job_id"] = asset_tag
                        st.session_state["final_rendered_mp4"] = local_mp4
                        st.session_state["final_rendered_preview"] = local_preview

                        for stale_path in {old_mp4, old_preview}:
                            if (
                                isinstance(stale_path, str)
                                and stale_path not in {local_mp4, local_preview}
                                and os.path.exists(stale_path)
                            ):
                                try:
                                    os.remove(stale_path)
                                except OSError:
                                    pass
                        st.toast("✅ 新视频已自动替换旧成片，并同步至全局缓存！")

                # 新视频已下载并替换完成，标记任务终结以停止后续自动刷新
                if active_job_id and str(asset.get("name", "")).startswith(f"output_{active_job_id}"):
                    _store["gh_finished_job_id"] = active_job_id
                    st.rerun()
        except Exception as e:
            st.warning(f"查询云端状态提示：{e}")

    final_video_path = _store.get("final_rendered_mp4")
    preview_video_path = _store.get("final_rendered_preview") or final_video_path
    if isinstance(final_video_path, str) and os.path.isfile(final_video_path) and os.path.getsize(final_video_path) > 1024:
        preview_target = preview_video_path if isinstance(preview_video_path, str) and os.path.isfile(preview_video_path) else final_video_path
        st.caption("下方播放器使用轻量预览（节省浏览器内存）；下载按钮导出原始高清成片，且已同步至全局缓存供 Poster 页面调用。")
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


_render_cloud_status_panel()
