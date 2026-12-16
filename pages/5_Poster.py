import asyncio
import datetime
import glob
import inspect
import json
import os
import subprocess
import tempfile
import time
from bilibili_api import Credential as BiliCredential
from bilibili_api import video as bili_video
from bilibili_api import video_uploader
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google.oauth2.service_account import Credentials as ServiceCredentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import gspread
import requests
import streamlit as st

st.set_page_config(page_title="全自动视频发布中心", page_icon="🚀", layout="wide")
st.title("🚀 全自动双平台发布中心（5/5）")
st.caption(
    "统一标题/简介/封面 → 默认美东 18:00 (YT) & 北京 19:00 (B站) 定时发布 →"
    " 一键双发 & 实时播放量追踪。"
)

# ==============================================================================
# ⚙️ 1. 全局配置
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"
TAB_NAME_API = "api"

GCP_SERVICE_ACCOUNT_SECRET_KEYS = ("GCP_SA_KEY", "gcp_sa_key")
GEMINI_API_KEY_SECRET_KEYS = (
    "GEMINI_API_KEY",
    "gemini_api_key",
    "GOOGLE_API_KEY",
)
GOOGLE_API_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
RECOMMENDED_MODELS = {
    "gemini-3.5-flash-lite": "⚡ gemini-3.5-flash-lite (推荐！)",
    "gemini-3.1-flash-lite": "⚡ gemini-3.1-flash-lite (额度大！)",
    "gemini-3.8-flash": "🧠 gemini-3.8-flash (最新性能王！)",
    "gemini-2.5-flash": "🛡️ gemini-2.5-flash (高稳定版)",
}
BILI_ZONES = {
    201: "科技 · 科学科普 (默认)",
    95: "科技 · 数码",
    208: "知识 · 校园学习",
    209: "知识 · 职业职场",
    207: "知识 · 财经商业",
    124: "知识 · 社科·法律·心理",
    138: "生活 · 搞笑",
    5: "娱乐 · 综艺/娱乐",
}
HISTORY_FILE = os.path.join(
    tempfile.gettempdir(), "toonflow_publish_history.json"
)

def _open_api_ws():
  sheet_url = get_config(
      ["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], SHEET_EDIT_URL
  )
  gcp_key = get_config(GCP_SERVICE_ACCOUNT_SECRET_KEYS)
  if not gcp_key:
    raise RuntimeError(
        "缺少 GCP_SA_KEY（请在 Streamlit Secrets 中保留 GCP_SA_KEY）。"
    )
  creds_info = (
      json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
  )
  creds = ServiceCredentials.from_service_account_info(
      creds_info, scopes=GOOGLE_API_SCOPES
  )
  return gspread.authorize(creds).open_by_url(sheet_url).worksheet(TAB_NAME_API)


def load_api_sheet_dict() -> dict:
  """一次性读取 Google 表格 api 页的所有 key -> value"""
  ws = _open_api_ws()
  kv = {}
  for r in ws.get_all_values():
    if (
        len(r) >= 2
        and str(r[0]).strip()
        and str(r[0]).strip().lower() != "key"
    ):
      kv[str(r[0]).strip()] = str(r[1]).strip()
  return kv


def update_api_to_sheet(updates: dict):
  """把自动刷新后的最新 Token/Cookie 按原名写回 B 列，并在 C 列记录更新时间"""
  ws = _open_api_ws()
  rows = ws.get_all_values()
  now_str = datetime.datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
  key_to_row = {
      str(r[0]).strip(): idx
      for idx, r in enumerate(rows, start=1)
      if r and str(r[0]).strip()
  }
  for k, v in updates.items():
    val = str(v or "").strip()
    if not val:
      continue
    if k in key_to_row:
      r_num = key_to_row[k]
      ws.update(f"B{r_num}:C{r_num}", [[val, now_str]])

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


# ==============================================================================
# ⏰ 2. 默认黄金发布时间计算（统一转换为北京时间展示，自动对齐各自平台要求）
# ==============================================================================
BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))
EST_TZ = datetime.timezone(datetime.timedelta(hours=-5))


def get_default_yt_schedule_in_bj() -> datetime.datetime:
  """下一个美东时间 18:00（折合北京时间次日 07:00）"""
  now_est = datetime.datetime.now(EST_TZ)
  target_est = now_est.replace(hour=18, minute=0, second=0, microsecond=0)
  if target_est <= now_est + datetime.timedelta(minutes=20):
    target_est += datetime.timedelta(days=1)
  return target_est.astimezone(BJ_TZ)


def get_default_bili_schedule_in_bj() -> datetime.datetime:
  """下一个北京时间 19:00（满足 B站至少提前 2 小时的硬性要求）"""
  now_bj = datetime.datetime.now(BJ_TZ)
  target_bj = now_bj.replace(hour=19, minute=0, second=0, microsecond=0)
  if target_bj <= now_bj + datetime.timedelta(hours=2, minutes=10):
    target_bj += datetime.timedelta(days=1)
  return target_bj


# ==============================================================================
# 🎬 3. 抓取第 4 页最终成片与封面截取
# ==============================================================================
def sync_latest_rendered_mp4_to_poster_cache() -> (
    tuple[str | None, str | None]
):
  persist_dir = os.path.join(tempfile.gettempdir(), "toonflow_exports")
  if os.path.isdir(persist_dir):
    candidates = [
        p
        for p in glob.glob(os.path.join(persist_dir, "final_video_*.mp4"))
        if os.path.isfile(p) and os.path.getsize(p) > 1024
    ]
    if candidates:
      latest_mp4 = max(candidates, key=os.path.getmtime)
      stamp = (
          os.path.basename(latest_mp4)
          .replace("final_video_", "")
          .replace(".mp4", "")
      )
      matching_preview = os.path.join(persist_dir, f"preview_{stamp}.mp4")
      if (
          not os.path.isfile(matching_preview)
          or os.path.getsize(matching_preview) <= 1024
      ):
        matching_preview = latest_mp4
      st.session_state["poster_locked_mp4"] = latest_mp4
      st.session_state["poster_locked_preview"] = matching_preview
      return latest_mp4, matching_preview

  cached_mp4 = st.session_state.get("poster_locked_mp4")
  if (
      isinstance(cached_mp4, str)
      and os.path.isfile(cached_mp4)
      and os.path.getsize(cached_mp4) > 1024
  ):
    return cached_mp4, (
        st.session_state.get("poster_locked_preview") or cached_mp4
    )

  st.session_state["poster_locked_mp4"] = None
  st.session_state["poster_locked_preview"] = None
  return None, None


def get_video_duration_sec(video_path: str) -> float:
  cmd = [
      "ffprobe",
      "-v",
      "error",
      "-show_entries",
      "format=duration",
      "-of",
      "default=noprint_wrappers=1:nokey=1",
      video_path,
  ]
  proc = subprocess.run(
      cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
  )
  try:
    return max(1.0, float((proc.stdout or "10.0").strip()))
  except Exception:
    return 10.0


def extract_auto_thumbnail(video_path: str, sec: float = 2.0) -> str | None:
  thumb_path = os.path.join(tempfile.gettempdir(), "poster_auto_thumb.jpg")
  cmd = [
      "ffmpeg",
      "-hide_banner",
      "-loglevel",
      "error",
      "-y",
      "-ss",
      f"{sec:.2f}",
      "-i",
      video_path,
      "-frames:v",
      "1",
      "-q:v",
      "2",
      thumb_path,
  ]
  proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
  if (
      proc.returncode == 0
      and os.path.isfile(thumb_path)
      and os.path.getsize(thumb_path) > 1024
  ):
    return thumb_path
  return None


col_h1, col_h2 = st.columns([3, 1])
with col_h1:
  st.subheader("1. 锁定第 4 页最终成片")
with col_h2:
  if st.button(
      "🔄 抓取第 4 页最新成片", type="secondary", use_container_width=True
  ):
    sync_latest_rendered_mp4_to_poster_cache()
    st.rerun()

final_mp4_path, preview_mp4_path = sync_latest_rendered_mp4_to_poster_cache()

if final_mp4_path:
  file_size_mb = os.path.getsize(final_mp4_path) / (1024 * 1024)
  gen_time_str = time.strftime(
      "%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(final_mp4_path))
  )
  st.success(
      f"✅ 已锁定高清成片：`{os.path.basename(final_mp4_path)}`"
      f"（大小：{file_size_mb:.2f} MB ｜ 生成时间：{gen_time_str}）"
  )
  if preview_mp4_path and os.path.isfile(preview_mp4_path):
    with st.expander("点击展开预览当前锁定成片", expanded=False):
      st.video(preview_mp4_path)
else:
  st.warning(
      "⚠️ 暂未检测到第 4 页生成的最终成片。请先在 **4_Render** 页面完成合成，也可下方手动上传。"
  )
  manual_upload = st.file_uploader(
      "备用通道：手动拖入 MP4 成片", type=["mp4"]
  )
  if manual_upload:
    temp_manual = os.path.join(
        tempfile.gettempdir(), "poster_manual_upload.mp4"
    )
    with open(temp_manual, "wb") as f:
      f.write(manual_upload.getbuffer())
    st.session_state["poster_locked_mp4"] = temp_manual
    st.session_state["poster_locked_preview"] = temp_manual
    final_mp4_path = temp_manual

st.divider()


# ==============================================================================
# 🤖 4. 双平台统一文案与封面设置（只需配置一次）
# ==============================================================================
def fetch_motion_records_direct() -> list[dict]:
  sheet_url = get_config(
      ["sheet_url", "SHEET_URL", "SHEET_EDIT_URL"], SHEET_EDIT_URL
  )
  gcp_key = get_config(GCP_SERVICE_ACCOUNT_SECRET_KEYS)
  if not gcp_key:
    raise RuntimeError("缺少 GCP_SA_KEY / gcp_sa_key，无法读取 Google 表格。")
  creds_info = (
      json.loads(gcp_key) if isinstance(gcp_key, str) else dict(gcp_key)
  )
  creds = ServiceCredentials.from_service_account_info(
      creds_info, scopes=GOOGLE_API_SCOPES
  )
  ws = (
      gspread.authorize(creds)
      .open_by_url(sheet_url)
      .worksheet(TAB_NAME_MOTION)
  )
  all_values = ws.get_all_values()
  if not all_values or len(all_values) < 2:
    return []
  headers = [str(h).strip() for h in all_values[0]]
  return [
      {
          h: (row[idx] if idx < len(row) else "")
          for idx, h in enumerate(headers)
          if h
      }
      for row in all_values[1:]
      if any(str(cell).strip() for cell in row)
  ]


def build_script_summary(records: list[dict]) -> str:
  lines = []
  for idx, row in enumerate(records, 1):
    seq = str(row.get("序号") or idx).strip()
    segment = str(row.get("片段") or "").strip()
    title_txt = str(row.get("标题文字") or "").strip()
    voice_txt = str(row.get("配音文字") or "").strip()
    if segment or title_txt or voice_txt:
      lines.append(
          f"镜头{seq}（{segment}）| 画面标题：{title_txt} | 配音：{voice_txt}"
      )
  return "\n".join(lines)


def generate_metadata_with_gemini(script_text: str, model_name: str) -> dict:
  api_key = get_config(GEMINI_API_KEY_SECRET_KEYS)
  if not api_key:
    raise RuntimeError(
        "未检测到 GEMINI_API_KEY / gemini_api_key / GOOGLE_API_KEY。"
    )

  prompt = f"""
你是一个专业的短视频运营专家。请根据以下视频分镜脚本，生成极具吸引力的视频标题、简介和标签（同时适配 YouTube 与 Bilibili）。
要求：
1. 标题（title）：简短有力、制造悬念或直接点出核心价值（控制在 60 字以内，不要带书名号）。
2. 简介（description）：清晰概括视频核心看点，分段合理。
3. 标签（tags）：5~8 个高相关度关键词，用英文逗号分隔。

请严格以纯 JSON 格式返回，不要包含任何 Markdown 代码块标记：
{{"title": "...", "description": "...", "tags": "标签1,标签2,标签3"}}

【视频分镜脚本】：
{script_text[:4000]}
"""
  url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
  payload = {
      "contents": [{"parts": [{"text": prompt}]}],
      "generationConfig": {"responseMimeType": "application/json"},
  }
  resp = requests.post(url, json=payload, timeout=30)
  if resp.status_code == 503:
    raise RuntimeError(
        f"Google {model_name} 服务器当前临时拥堵（503），请在下拉框换一个模型再点一次。"
    )
  resp.raise_for_status()
  raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
  clean_json = (
      raw_text.strip().removeprefix("```json").removesuffix("```").strip()
  )
  return json.loads(clean_json)


st.subheader("2. 统一标题、简介、标签与封面（双平台共用）")
col_ai1, col_ai2 = st.columns([1.5, 1])
with col_ai1:
  selected_model = st.selectbox(
      "选择 Gemini 模型",
      options=list(RECOMMENDED_MODELS.keys()),
      format_func=lambda k: RECOMMENDED_MODELS[k],
      index=0,
  )
with col_ai2:
  st.write("")
  st.write("")
  if st.button(
      "✨ 读取表格并让 AI 写标题", type="primary", use_container_width=True
  ):
    try:
      with st.spinner(
          f"正在读取 Google 表格并调用 {selected_model} 生成标题..."
      ):
        latest_records = fetch_motion_records_direct()
        script_summary = build_script_summary(latest_records)
        if not script_summary:
          st.warning("表格 motion-Script 中未读取到有效文案。")
        else:
          ai_res = generate_metadata_with_gemini(script_summary, selected_model)
          st.session_state["poster_yt_title"] = ai_res.get("title", "")
          st.session_state["poster_yt_desc"] = ai_res.get("description", "")
          st.session_state["poster_yt_tags"] = ai_res.get("tags", "")
          st.success(f"已读取 {len(latest_records)} 行分镜并生成双平台文案！")
    except Exception as e:
      st.error(f"生成失败：{e}")

if "poster_yt_title" not in st.session_state:
  st.session_state["poster_yt_title"] = "我的自动生成短视频"
if "poster_yt_desc" not in st.session_state:
  st.session_state["poster_yt_desc"] = "由自动化工作流制作发布。"
if "poster_yt_tags" not in st.session_state:
  st.session_state["poster_yt_tags"] = "短视频,自动化,科普"

meta_c1, meta_c2 = st.columns([1.4, 1])
with meta_c1:
  video_title = st.text_input("视频标题（双平台共用）", key="poster_yt_title")
  video_desc = st.text_area("视频简介（双平台共用）", key="poster_yt_desc", height=110)
  video_tags = st.text_input("视频标签（英文逗号分隔）", key="poster_yt_tags")

with meta_c2:
  thumb_mode = st.radio(
      "封面图来源（默认自动截取第 2 秒）",
      ["自定义截取成片某一秒（推荐）", "手动上传封面图片"],
      index=0,
  )
  custom_thumb_file = None
  thumb_sec = 2.0
  if thumb_mode == "自定义截取成片某一秒（推荐）":
    max_vid_sec = (
        get_video_duration_sec(final_mp4_path) if final_mp4_path else 30.0
    )
    default_sec = min(2.0, max(0.0, max_vid_sec - 0.5))
    thumb_sec = st.slider(
        "截取第几秒作为封面（0.1秒微调）",
        min_value=0.0,
        max_value=float(round(max(0.5, max_vid_sec - 0.1), 1)),
        value=float(round(default_sec, 1)),
        step=0.1,
    )
    if final_mp4_path:
      preview_thumb = extract_auto_thumbnail(final_mp4_path, thumb_sec)
      if preview_thumb:
        st.image(
            preview_thumb, caption=f"第 {thumb_sec:.1f} 秒双平台封面预览", width=300
        )
  else:
    custom_thumb_file = st.file_uploader(
        "上传 JPG / PNG 封面（小于 2MB）", type=["jpg", "jpeg", "png"]
    )


def prepare_final_thumbnail_path() -> str | None:
  if thumb_mode == "自定义截取成片某一秒（推荐）" and final_mp4_path:
    return extract_auto_thumbnail(final_mp4_path, thumb_sec)
  elif thumb_mode == "手动上传封面图片" and custom_thumb_file:
    ext = (
        ".png" if custom_thumb_file.name.lower().endswith(".png") else ".jpg"
    )
    t_path = os.path.join(tempfile.gettempdir(), f"poster_custom_thumb{ext}")
    with open(t_path, "wb") as f:
      f.write(custom_thumb_file.getbuffer())
    return t_path
  return None


st.divider()

# ==============================================================================
# ⏰ 5. 默认黄金时间定时发布配置（统一按北京时间设定） & 一键双发总按钮
# ==============================================================================
st.subheader("3. 发布时间与平台参数（已设好默认黄金时段，可直接一键双发）")

def_yt_bj = get_default_yt_schedule_in_bj()
def_bili_bj = get_default_bili_schedule_in_bj()

cfg_c1, cfg_c2 = st.columns(2)
with cfg_c1:
  st.markdown("#### 📺 YouTube 发布设定")
  yt_mode = st.selectbox(
      "YouTube 发布方式",
      [
          "定时发布（默认：最近的美东 18:00 / 北京次日 07:00）",
          "立即公开发布",
      ],
      index=0,
  )
  yt_sch_bj_dt = None
  if "定时发布" in yt_mode:
    yc1, yc2 = st.columns(2)
    with yc1:
      yt_date = st.date_input("YT 发布日期（北京时间）", value=def_yt_bj.date())
    with yc2:
      yt_time = st.time_input(
          "YT 发布时间（北京时间）",
          value=def_yt_bj.time().replace(second=0, microsecond=0),
      )
    yt_sch_bj_dt = datetime.datetime.combine(yt_date, yt_time, tzinfo=BJ_TZ)
    yt_est_str = yt_sch_bj_dt.astimezone(EST_TZ).strftime("%m-%d %H:%M")
    st.caption(
        f"⏰ 对应美东时间：**{yt_est_str} EST**（北京时间："
        f" {yt_sch_bj_dt.strftime('%m-%d %H:%M')}）"
    )

with cfg_c2:
  st.markdown("#### 🅱️ Bilibili 发布设定")
  bili_mode = st.selectbox(
      "Bilibili 发布方式",
      [
          "定时发布（默认：最近的北京时间 19:00）",
          "立即发布（审核后自动公开）",
      ],
      index=0,
  )
  bili_sch_bj_dt = None
  if "定时发布" in bili_mode:
    bc1, bc2 = st.columns(2)
    with bc1:
      bili_date = st.date_input(
          "B站发布日期（北京时间）", value=def_bili_bj.date()
      )
    with bc2:
      bili_time = st.time_input(
          "B站发布时间（北京时间）",
          value=def_bili_bj.time().replace(second=0, microsecond=0),
      )
    bili_sch_bj_dt = datetime.datetime.combine(
        bili_date, bili_time, tzinfo=BJ_TZ
    )
    st.caption(
        f"⏰ B站定时（北京时间）：**{bili_sch_bj_dt.strftime('%Y-%m-%d %H:%M')}**"
    )

with st.expander("展开特殊参数微调（B站分区、原创声明、儿童属性）", expanded=False):
  adv_c1, adv_c2, adv_c3 = st.columns(3)
  with adv_c1:
    bili_tid = st.selectbox(
        "B站分区",
        options=list(BILI_ZONES.keys()),
        format_func=lambda k: BILI_ZONES[k],
        index=0,
    )
  with adv_c2:
    bili_reprint = st.checkbox("B站声明为原创投稿", value=True)
  with adv_c3:
    made_for_kids = st.checkbox("YouTube 设为儿童专属内容", value=False)

# ==============================================================================
# 🚀 6. 核心上传执行函数（含错误事件捕获 & 统一状态存储）
# ==============================================================================
def save_latest_publish_result(
    platform: str, ok: bool, detail: str, url: str = ""
):
  latest = {}
  if os.path.exists(HISTORY_FILE):
    try:
      with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        latest = json.load(f)
      if not isinstance(latest, dict):
        latest = {}
    except Exception:
      latest = {}
  latest[platform] = {
      "ok": ok,
      "title": video_title.strip(),
      "time": datetime.datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
      "detail": detail,
      "url": url,
  }
  with open(HISTORY_FILE, "w", encoding="utf-8") as f:
    json.dump(latest, f, ensure_ascii=False, indent=2)


def execute_youtube_publish() -> tuple[bool, str]:
  if not final_mp4_path or not os.path.exists(final_mp4_path):
    return False, "找不到第 4 页成片"

  now_bj = datetime.datetime.now(BJ_TZ)
  if yt_sch_bj_dt and yt_sch_bj_dt <= now_bj + datetime.timedelta(minutes=15):
    return False, "YouTube 定时时间必须晚于当前北京时间至少 15 分钟"

  api_kv = load_api_sheet_dict()
  yt_token = api_kv.get("YOUTUBE_TOKEN", "")
  yt_refresh = api_kv.get("YOUTUBE_REFRESH_TOKEN", "")
  yt_client_id = api_kv.get("YOUTUBE_CLIENT_ID", "")
  yt_client_secret = api_kv.get("YOUTUBE_CLIENT_SECRET", "")

  if not yt_refresh or not yt_client_id or not yt_client_secret:
    return (
        False,
        "Google 表格 api 页缺少 YOUTUBE_REFRESH_TOKEN / CLIENT_ID /"
        " CLIENT_SECRET",
    )

  creds = UserCredentials(
      token=yt_token or None,
      refresh_token=yt_refresh,
      token_uri="https://oauth2.googleapis.com/token",
      client_id=yt_client_id,
      client_secret=yt_client_secret,
  )
  if not creds.valid or creds.expired:
    creds.refresh(Request())
    # 自动把刷新后的最新 YOUTUBE_TOKEN 写回表格第 6 行
    try:
      update_api_to_sheet({"YOUTUBE_TOKEN": creds.token})
    except Exception:
      pass

  youtube = build("youtube", "v3", credentials=creds)
  status_dict = {
      "privacyStatus": "private" if yt_sch_bj_dt else "public",
      "selfDeclaredMadeForKids": made_for_kids,
  }
  if yt_sch_bj_dt:
    status_dict["publishAt"] = yt_sch_bj_dt.isoformat()

  request_body = {
      "snippet": {
          "title": video_title.strip() or "未命名视频",
          "description": video_desc.strip(),
          "tags": [t.strip() for t in video_tags.split(",") if t.strip()],
          "categoryId": "22",
      },
      "status": status_dict,
  }

  import socket

  socket.setdefaulttimeout(60)
  media = MediaFileUpload(
      final_mp4_path,
      chunksize=5 * 1024 * 1024,
      resumable=True,
      mimetype="video/mp4",
  )
  response = (
      youtube.videos()
      .insert(part="snippet,status", body=request_body, media_body=media)
      .execute()
  )
  video_id = response["id"]

  final_thumb = prepare_final_thumbnail_path()
  if final_thumb and os.path.exists(final_thumb):
    try:
      mime_t = "image/png" if final_thumb.endswith(".png") else "image/jpeg"
      youtube.thumbnails().set(
          videoId=video_id,
          media_body=MediaFileUpload(final_thumb, mimetype=mime_t),
      ).execute()
    except Exception:
      pass

  return True, video_id

async def _bili_async_worker(
    cover_file: str, dtime_ts: int | None, api_kv: dict
):
  sessdata = api_kv.get("BILI_SESSDATA", "")
  bili_jct = api_kv.get("BILI_JCT", "")
  buvid3 = api_kv.get("BILI_BUVID3", "")
  ac_time_value = api_kv.get("BILI_AC_TIME_VALUE", "")

  cred = BiliCredential(
      sessdata=sessdata,
      bili_jct=bili_jct,
      buvid3=buvid3,
      ac_time_value=ac_time_value or None,
  )

  # 按需检测：只有 B 站接口判定临期（约十天半个月一次）时才自动换新并写回 api 表格
  try:
    if ac_time_value and await cred.check_refresh():
      await cred.refresh()
      update_api_to_sheet({
          "BILI_SESSDATA": cred.sessdata,
          "BILI_JCT": cred.bili_jct,
          "BILI_AC_TIME_VALUE": cred.ac_time_value or ac_time_value,
      })
  except Exception:
    pass

  # 1. 前置校验 Cookie 是否有效
  try:
    is_valid = await cred.check_valid()
  except Exception as e:
    raise RuntimeError(f"Cookie 校验请求异常：{e}")
  if not is_valid:
    raise RuntimeError(
        "B站 Cookie 已失效或未填写（请检查 Google 表格 api 页中的"
        " BILI_SESSDATA / BILI_JCT / BILI_BUVID3）"
    )

  clean_tags = [t.strip() for t in video_tags.split(",") if t.strip()]
  title_str = (video_title.strip() or "自动生成科普短视频")[:80]
  desc_str = video_desc.strip()[:2000]

  sig_params = inspect.signature(video_uploader.VideoMeta.__init__).parameters
  meta_kwargs = {
      "tid": bili_tid,
      "title": title_str,
      "desc": desc_str,
      "cover": cover_file,
      "tags": clean_tags[:10] if clean_tags else ["科普", "短视频"],
  }
  if "original" in sig_params:
    meta_kwargs["original"] = bili_reprint
  elif "copyright" in sig_params:
    meta_kwargs["copyright"] = 1 if bili_reprint else 2

  if "source" in sig_params and not bili_reprint:
    meta_kwargs["source"] = "网络"

  if dtime_ts:
    for time_key in ("delay_time", "dtime", "ptime"):
      if time_key in sig_params:
        meta_kwargs[time_key] = dtime_ts
        break

  meta = video_uploader.VideoMeta(**meta_kwargs)
  page = video_uploader.VideoUploaderPage(
      path=final_mp4_path,
      title=title_str,
      description=desc_str,
  )
  uploader = video_uploader.VideoUploader([page], meta, cred)

  # 2. 监听内部 FAILED 事件（只有真正失败时才抛出异常）
  failed_logs = []

  @uploader.on("FAILED")
  async def on_failed(data):
    failed_logs.append(str(data))

  res = await uploader.start()
  if failed_logs:
    raise RuntimeError(" | ".join(failed_logs))
  return res


def execute_bilibili_publish() -> tuple[bool, str]:
  api_kv = load_api_sheet_dict()
  sessdata = api_kv.get("BILI_SESSDATA", "")
  bili_jct = api_kv.get("BILI_JCT", "")
  if not sessdata or not bili_jct:
    return False, "未在 Google 表格 api 页中检测到 BILI_SESSDATA 或 BILI_JCT"
  if not final_mp4_path or not os.path.exists(final_mp4_path):
    return False, "找不到第 4 页成片"

  now_bj = datetime.datetime.now(BJ_TZ)
  dtime_ts = None
  if bili_sch_bj_dt:
    if bili_sch_bj_dt <= now_bj + datetime.timedelta(hours=2):
      return False, "B站规定定时发布时间必须晚于当前北京时间至少 2 小时"
    dtime_ts = int(bili_sch_bj_dt.timestamp())

  cover_path = prepare_final_thumbnail_path()
  if not cover_path or not os.path.exists(cover_path):
    cover_path = extract_auto_thumbnail(final_mp4_path, 1.0)
  if not cover_path:
    return False, "无法生成封面图"

  try:
    res = asyncio.run(
        asyncio.wait_for(
            _bili_async_worker(cover_path, dtime_ts, api_kv), timeout=90
        )
    )
  except asyncio.TimeoutError:
    return False, "B站上传超时（超过 90 秒无响应，可能上传节点受阻）"

  bvid = ""
  if isinstance(res, dict):
    bvid = res.get("bvid") or res.get("data", {}).get("bvid", "")
  elif res is not None:
    bvid = getattr(res, "bvid", "")

  if bvid:
    return True, bvid
  return True, "已提交至B站后台（转码入库约需 3~10 分钟，请在创作中心查看）"
# ==============================================================================
# 🎯 7. 一键双平台总发布按钮 & 单平台独立按钮（仅展示本次最新发布结果）
# ==============================================================================
if st.button(
    "🚀 一键同步发布到 YouTube + Bilibili（按上方设定时间自动定时）",
    type="primary",
    disabled=(final_mp4_path is None),
    use_container_width=True,
):
  with st.status("正在推送至双平台...", expanded=True) as status_box:
    st.write("⏳ [1/2] 正在连接 YouTube 并上传视频...")
    try:
      yt_ok, yt_res = execute_youtube_publish()
    except Exception as e:
      yt_ok, yt_res = False, str(e)
    save_latest_publish_result(
        "YouTube", yt_ok, yt_res, f"https://youtu.be/{yt_res}" if yt_ok else ""
    )
    st.write(f"{'✅ YouTube 完成' if yt_ok else '❌ YouTube 失败'}：{yt_res}")

    st.write("⏳ [2/2] 正在连接 Bilibili 并上传稿件（最长等待 90 秒）...")
    try:
      bili_ok, bili_res = execute_bilibili_publish()
    except Exception as e:
      bili_ok, bili_res = False, str(e)
    save_latest_publish_result(
        "Bilibili",
        bili_ok,
        bili_res,
        (
            f"https://www.bilibili.com/video/{bili_res}"
            if (bili_ok and str(bili_res).startswith("BV"))
            else (
                "https://member.bilibili.com/platform/upload-manager/article"
                if bili_ok
                else ""
            )
        ),
    )
    st.write(f"{'✅ Bilibili 完成' if bili_ok else '❌ Bilibili 失败'}：{bili_res}")

    status_box.update(
        label="双平台推送执行完毕！",
        state="complete" if (yt_ok and bili_ok) else "error",
    )
    if yt_ok and bili_ok:
      st.balloons()

sub_b1, sub_b2 = st.columns(2)
with sub_b1:
  if st.button(
      "📺 仅单独发布到 YouTube",
      disabled=(final_mp4_path is None),
      use_container_width=True,
  ):
    with st.spinner("正在上传至 YouTube..."):
      try:
        ok, res = execute_youtube_publish()
      except Exception as e:
        ok, res = False, str(e)
      save_latest_publish_result(
          "YouTube", ok, res, f"https://youtu.be/{res}" if ok else ""
      )
      st.rerun()

with sub_b2:
  if st.button(
      "🅱️ 仅单独发布到 Bilibili",
      disabled=(final_mp4_path is None),
      use_container_width=True,
  ):
    with st.spinner("正在投稿至 Bilibili..."):
      try:
        ok, res = execute_bilibili_publish()
      except Exception as e:
        ok, res = False, str(e)
      save_latest_publish_result(
          "Bilibili",
          ok,
          res,
          (
              f"https://www.bilibili.com/video/{res}"
              if (ok and str(res).startswith("BV"))
              else (
                  "https://member.bilibili.com/platform/upload-manager/article"
                  if ok
                  else ""
              )
          ),
      )
      st.rerun()

st.divider()

# ==============================================================================
# 📋 8. 本次最新发布状态（每个平台仅保留最新 1 条结果）
# ==============================================================================
st.subheader("4. 最新发布状态")
if os.path.exists(HISTORY_FILE):
  try:
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
      latest_map = json.load(f)
    if isinstance(latest_map, dict) and latest_map:
      for plat in ("YouTube", "Bilibili"):
        info = latest_map.get(plat)
        if not info:
          continue
        if info.get("ok"):
          st.success(
              f"✅ **{plat} 发布成功**（{info.get('time')}）｜ "
              f"视频 ID/BV：`{info.get('detail')}` ｜"
              f" [打开查看]({info.get('url')})"
          )
        else:
          st.error(
              f"❌ **{plat} 发布失败**（{info.get('time')}）｜"
              f" 原因：{info.get('detail')}"
          )
    else:
      st.caption("尚未触发本次发布。")
  except Exception as e:
    st.warning(f"状态读取异常：{e}")
else:
  st.caption("尚未触发本次发布（点击上方按钮后，此处会显示本次最新结果）。")
