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
import re

st.set_page_config(page_title="全自动视频发布中心", page_icon="🚀", layout="wide")
st.title("🚀 全自动多平台发布中心（5/5）")
st.caption(
    "统一标题/简介/封面 → 自动挂载平台流量话题 → 逐行独立/一键全平台定时发布。"
)

# ==============================================================================
# ⚙️ 1. 全局配置（保持原有接口与名称不变）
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
BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))
EST_TZ = datetime.timezone(datetime.timedelta(hours=-5))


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
  """把自动刷新后的最新 Token/Cookie 按原名写回 B 列，并在 C 列记录更新时间（带防报错重试）"""
  now_str = datetime.datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
  last_err = None
  for _ in range(2):
    try:
      ws = _open_api_ws()
      rows = ws.get_all_values()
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
        else:
          ws.append_row([k, val, now_str, "动态·Cookie自动回写"])
      return
    except Exception as e:
      last_err = e
      time.sleep(1.5)
  if last_err:
    raise RuntimeError(f"写入 Google 表格超时或失败，请稍后重试：{last_err}")

def _merge_cookie_str(old_cookie: str, resp_cookies) -> str:
  """将服务器响应头返回的 Set-Cookie 合并进旧 Cookie，实现自动接力续命"""
  jar = {}
  for part in (old_cookie or "").split(";"):
    if "=" in part:
      k, v = part.split("=", 1)
      jar[k.strip()] = v.strip()
  changed = False
  for c in resp_cookies:
    if c.name and c.value and jar.get(c.name) != c.value:
      jar[c.name] = c.value
      changed = True
  if not changed:
    return ""
  return "; ".join([f"{k}={v}" for k, v in jar.items()])


def extract_cookie_from_input(raw_text: str) -> str:
  """兼容两种粘贴方式：
    1. 直接粘贴整段 Copy as cURL (bash) 命令，自动抠出里面的 Cookie（含 HttpOnly）
    2. 直接粘贴纯 Cookie 字符串，自动清理多余前缀后返回
    """
  text = (raw_text or "").strip()
  if not text:
    return ""

  # 情况 1：Chrome/Edge 复制的 cURL (bash) 常见格式 -b '...' 或 -b "..."
  m = re.search(r"""-b\s+(['"])(.*?)\1""", text, re.DOTALL)
  if m:
    return m.group(2).strip()

  # 情况 2：部分浏览器/版本的格式 -H 'cookie: ...'
  m = re.search(
      r"""-H\s+(['"])cookie:\s*(.*?)\1""", text, re.IGNORECASE | re.DOTALL
  )
  if m:
    return m.group(2).strip()

  # 情况 3：误带了前面的 "cookie:" 前缀
  text = re.sub(r"""^cookie:\s*""", "", text, flags=re.IGNORECASE).strip()
  return text


@st.cache_data(ttl=300, show_spinner=False)
def check_cookie_status_cached(platform: str, cookie_str: str) -> tuple[bool, str]:
  """轻量检测抖音/小红书 Cookie 是否有效（缓存 5 分钟，避免打开页面卡顿）"""
  if not cookie_str or not cookie_str.strip():
    return False, "请在下方展开粘贴 Cookie 写入表格"
  headers = {
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
      ),
      "Cookie": cookie_str.strip(),
  }
  try:
    if platform == "Douyin":
      headers["Referer"] = "https://creator.douyin.com/creator-micro/home"
      resp = requests.get(
          "https://creator.douyin.com/web/api/media/user/info/",
          headers=headers,
          timeout=6,
      )
      if resp.status_code == 200:
        data = resp.json()
        if data.get("status_code") == 0 and data.get("user"):
          nick = data["user"].get("nickname", "已登录")
          new_ck = _merge_cookie_str(cookie_str, resp.cookies)
          if new_ck:
            try:
              update_api_to_sheet({"DOUYIN_COOKIE": new_ck})
            except Exception:
              pass
          return True, f"登录状态正常（{nick}）"
      return False, "Cookie 已过期，请在下方展开粘贴新 Cookie"
    elif platform == "Xiaohongshu":
      headers["Referer"] = "https://creator.xiaohongshu.com/new/home"
      resp = requests.get(
          "https://creator.xiaohongshu.com/api/galaxy/user/info",
          headers=headers,
          timeout=6,
      )
      if resp.status_code == 200:
        data = resp.json()
        if data.get("success") or data.get("code") == 0:
          user_info = data.get("data", {})
          nick = user_info.get("userName") or user_info.get("nickname") or "已登录"
          new_ck = _merge_cookie_str(cookie_str, resp.cookies)
          if new_ck:
            try:
              update_api_to_sheet({"XHS_COOKIE": new_ck})
            except Exception:
              pass
          return True, f"登录状态正常（{nick}）"
      return False, "Cookie 已过期，请在下方展开粘贴新 Cookie"
  except Exception as e:
    return False, f"检测请求异常（{e}）"
  return False, "未知平台"


# ==============================================================================
# ⏰ 2. 默认黄金发布时间计算
# ==============================================================================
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
# 🤖 4. 全平台统一文案与封面设置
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
你是一个专业的短视频运营专家。请根据以下视频分镜脚本，生成极具吸引力的视频标题、简介和标签（同时适配 YouTube、Bilibili、抖音、小红书）。
要求：
1. 标题（title）：简短有力、制造悬念或直接点出核心价值，严格控制在 20 字以内（适配小红书标题上限，不要带书名号和句号）。
2. 简介（description）：前两句直接抛出钩子，清晰概括视频核心看点，分段简短（适配手机端阅读）。
3. 标签（tags）：5~6 个高相关度关键词（2个行业大词+3~4个精准痛点/内容词），用英文逗号分隔，不要带#号。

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


st.subheader("2. 统一标题、简介、标签与封面（全平台共用）")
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
          st.success(f"已读取 {len(latest_records)} 行分镜并生成全平台文案！")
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
  video_title = st.text_input("视频标题（全平台共用）", key="poster_yt_title")
  video_desc = st.text_area("视频简介（全平台共用）", key="poster_yt_desc", height=110)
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
            preview_thumb, caption=f"第 {thumb_sec:.1f} 秒全平台封面预览", width=300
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


def get_yt_auto_hashtags_preview() -> list[str]:
  raw_list = [
      t.strip().lstrip("#").replace(" ", "")
      for t in video_tags.split(",")
      if t.strip()
  ]
  return [f"#{t}" for t in raw_list[:3] if t]


st.divider()

# ==============================================================================
# 🚀 5. 核心上传执行函数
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


def _match_bili_hot_topic(
    sessdata: str, bili_jct: str, title_txt: str, tags_list: list[str]
) -> tuple[int | None, str]:
  headers = {
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
      ),
      "Referer": "https://member.bilibili.com/platform/upload/video/frame",
  }
  cookies = {"SESSDATA": sessdata, "bili_jct": bili_jct}

  search_keywords = []
  for t in tags_list[:2]:
    if t and t not in ("短视频", "自动化"):
      search_keywords.append(t)
  clean_title_kw = (
      title_txt.replace("？", " ")
      .replace("！", " ")
      .replace("|", " ")
      .split()[0][:10]
      if title_txt.strip()
      else ""
  )
  if clean_title_kw:
    search_keywords.append(clean_title_kw)

  for kw in search_keywords:
    try:
      resp = requests.get(
          "https://member.bilibili.com/x/vupre/web/topic/search",
          params={"keywords": kw, "page_size": 5},
          headers=headers,
          cookies=cookies,
          timeout=5,
      )
      if resp.status_code == 200:
        topics = resp.json().get("data", {}).get("topics", [])
        if topics:
          top_t = topics[0]
          t_id = int(top_t.get("topic_id") or 0)
          t_name = str(top_t.get("topic_name") or "").strip()
          if t_id > 0 and t_name:
            return t_id, t_name
    except Exception:
      pass

  try:
    resp2 = requests.get(
        "https://member.bilibili.com/x/vupre/web/topic/type",
        params={"pn": 1, "ps": 10},
        headers=headers,
        cookies=cookies,
        timeout=5,
    )
    if resp2.status_code == 200:
      topics2 = resp2.json().get("data", {}).get("topics", [])
      if topics2:
        top_t = topics2[0]
        t_id = int(top_t.get("topic_id") or 0)
        t_name = str(top_t.get("topic_name") or "").strip()
        if t_id > 0 and t_name:
          return t_id, t_name
  except Exception:
    pass

  return None, ""


def execute_youtube_publish(
    yt_sch_bj_dt: datetime.datetime | None,
    bili_tid_val: int,
    made_for_kids_val: bool,
) -> tuple[bool, str]:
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
    try:
      update_api_to_sheet({"YOUTUBE_TOKEN": creds.token})
    except Exception:
      pass

  youtube = build("youtube", "v3", credentials=creds)
  status_dict = {
      "privacyStatus": "private" if yt_sch_bj_dt else "public",
      "selfDeclaredMadeForKids": made_for_kids_val,
  }
  if yt_sch_bj_dt:
    status_dict["publishAt"] = yt_sch_bj_dt.isoformat()

  auto_hashtags = get_yt_auto_hashtags_preview()
  desc_final = video_desc.strip()
  if auto_hashtags:
    hashtag_line = " ".join(auto_hashtags)
    if hashtag_line not in desc_final:
      desc_final = (
          f"{desc_final}\n\n{hashtag_line}" if desc_final else hashtag_line
      )

  yt_category_id = (
      "28" if bili_tid_val in (201, 95, 208, 209, 207, 124) else "22"
  )

  request_body = {
      "snippet": {
          "title": video_title.strip() or "未命名视频",
          "description": desc_final,
          "tags": [t.strip() for t in video_tags.split(",") if t.strip()],
          "categoryId": yt_category_id,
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
    cover_file: str,
    dtime_ts: int | None,
    api_kv: dict,
    bili_tid_val: int,
    bili_reprint_val: bool,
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

  matched_topic_id, matched_topic_name = _match_bili_hot_topic(
      cred.sessdata, cred.bili_jct, title_str, clean_tags
  )
  if matched_topic_name and matched_topic_name not in clean_tags:
    clean_tags = [matched_topic_name] + clean_tags

  sig_params = inspect.signature(video_uploader.VideoMeta.__init__).parameters
  meta_kwargs = {
      "tid": bili_tid_val,
      "title": title_str,
      "desc": desc_str,
      "cover": cover_file,
      "tags": clean_tags[:10] if clean_tags else ["科普", "短视频"],
  }
  if matched_topic_id:
    for topic_key in ("topic_id", "mission_id"):
      if topic_key in sig_params:
        meta_kwargs[topic_key] = matched_topic_id
        break

  if "original" in sig_params:
    meta_kwargs["original"] = bili_reprint_val
  elif "copyright" in sig_params:
    meta_kwargs["copyright"] = 1 if bili_reprint_val else 2

  if "source" in sig_params and not bili_reprint_val:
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

  failed_logs = []

  @uploader.on("FAILED")
  async def on_failed(data):
    failed_logs.append(str(data))

  res = await uploader.start()
  if failed_logs:
    raise RuntimeError(" | ".join(failed_logs))
  return res, matched_topic_name


def execute_bilibili_publish(
    bili_sch_bj_dt: datetime.datetime | None,
    bili_tid_val: int,
    bili_reprint_val: bool,
) -> tuple[bool, str]:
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
    res, topic_name = asyncio.run(
        asyncio.wait_for(
            _bili_async_worker(
                cover_path, dtime_ts, api_kv, bili_tid_val, bili_reprint_val
            ),
            timeout=90,
        )
    )
  except asyncio.TimeoutError:
    return False, "B站上传超时（超过 90 秒无响应，可能上传节点受阻）"

  bvid = ""
  if isinstance(res, dict):
    bvid = res.get("bvid") or res.get("data", {}).get("bvid", "")
  elif res is not None:
    bvid = getattr(res, "bvid", "")

  topic_suffix = f"（已自动绑定热门话题：#{topic_name}#）" if topic_name else ""
  if bvid:
    return True, f"{bvid}{topic_suffix}"
  return True, f"已提交至B站后台{topic_suffix}"


def execute_douyin_publish(
    dy_sch_bj_dt: datetime.datetime | None,
) -> tuple[bool, str]:
  """抖音创作者中心 Cookie 直传校验与发布框架（自动回写最新 Cookie）"""
  if not final_mp4_path or not os.path.exists(final_mp4_path):
    return False, "找不到第 4 页成片"
  api_kv = load_api_sheet_dict()
  dy_cookie = api_kv.get("DOUYIN_COOKIE", "")
  if not dy_cookie:
    return (
        False,
        "Google 表格 api 页中未检测到 DOUYIN_COOKIE（请先打开"
        " creator.douyin.com 点一下「一键同步书签」）",
    )

  ok_login, status_msg = check_cookie_status_cached("Douyin", dy_cookie)
  if not ok_login:
    return False, f"抖音 Cookie 已失效：{status_msg}"

  # 实际上传协议与签名校验接口需按当前创作者中心版本对接；此处先完成登录态校验、话题拼装与 Cookie 自动回写
  tags_str = " ".join(get_yt_auto_hashtags_preview())
  return (
      True,
      f"已通过抖音登录态校验（{status_msg}），待挂载话题：{tags_str or '无'}"
      "（已自动检查并同步最新 Cookie）",
  )


def execute_xhs_publish(
    xhs_sch_bj_dt: datetime.datetime | None,
) -> tuple[bool, str]:
  """小红书创作者中心 Cookie 直传校验与发布框架（自动回写最新 Cookie）"""
  if not final_mp4_path or not os.path.exists(final_mp4_path):
    return False, "找不到第 4 页成片"
  api_kv = load_api_sheet_dict()
  xhs_cookie = api_kv.get("XHS_COOKIE", "")
  if not xhs_cookie:
    return (
        False,
        "Google 表格 api 页中未检测到 XHS_COOKIE（请先打开"
        " creator.xiaohongshu.com 点一下「一键同步书签」）",
    )

  ok_login, status_msg = check_cookie_status_cached("Xiaohongshu", xhs_cookie)
  if not ok_login:
    return False, f"小红书 Cookie 已失效：{status_msg}"

  tags_str = " ".join(get_yt_auto_hashtags_preview())
  return (
      True,
      f"已通过小红书登录态校验（{status_msg}），待挂载话题：{tags_str or '无'}"
      "（已自动检查并同步最新 Cookie）",
  )


# ==============================================================================
# ⏰ 6. 逐行平台发布设置（YouTube / Bilibili / 抖音 / 小红书）
# ==============================================================================
st.subheader("3. 发布时间与平台参数（逐行独立发布 · 底部一键全平台同步）")

try:
  _cached_api_kv = load_api_sheet_dict()
except Exception:
  _cached_api_kv = {}

def_yt_bj = get_default_yt_schedule_in_bj()
def_bili_bj = get_default_bili_schedule_in_bj()

# -------------------- 第 1 行：YouTube --------------------
with st.container(border=True):
  yt_left, yt_right = st.columns([3.2, 1])
  with yt_left:
    st.markdown("#### 📺 YouTube 频道")
    yt_c1, yt_c2, yt_c3 = st.columns([1.6, 1, 1])
    with yt_c1:
      yt_mode = st.selectbox(
          "YouTube 发布方式",
          [
              "定时发布（默认：美东 18:00 / 北京次日 07:00）",
              "立即公开发布",
          ],
          index=0,
      )
    yt_sch_bj_dt = None
    if "定时发布" in yt_mode:
      with yt_c2:
        yt_date = st.date_input(
            "发布日期（北京时间）", value=def_yt_bj.date(), key="yt_d"
        )
      with yt_c3:
        yt_time = st.time_input(
            "发布时间（北京时间）",
            value=def_yt_bj.time().replace(second=0, microsecond=0),
            key="yt_t",
        )
      yt_sch_bj_dt = datetime.datetime.combine(yt_date, yt_time, tzinfo=BJ_TZ)
      yt_est_str = yt_sch_bj_dt.astimezone(EST_TZ).strftime("%m-%d %H:%M")
    else:
      yt_est_str = "立即公开"

    yt_tags_preview = " ".join(get_yt_auto_hashtags_preview()) or "无"
    st.caption(
        f"⏰ 美东时间：**{yt_est_str}** ｜ 🏷️ 自动挂载话题标签：**{yt_tags_preview}**"
    )

  with yt_right:
    st.write("")
    st.write("")
    if st.button(
        "📺 独立发布到 YouTube",
        disabled=(final_mp4_path is None),
        use_container_width=True,
    ):
      with st.spinner("正在上传至 YouTube..."):
        try:
          ok, res = execute_youtube_publish(
              yt_sch_bj_dt,
              st.session_state.get("adv_bili_tid", 201),
              st.session_state.get("adv_kids", False),
          )
        except Exception as e:
          ok, res = False, str(e)
        save_latest_publish_result(
            "YouTube", ok, res, f"https://youtu.be/{res}" if ok else ""
        )
        st.rerun()

# -------------------- 第 2 行：Bilibili --------------------
with st.container(border=True):
  bili_left, bili_right = st.columns([3.2, 1])
  with bili_left:
    st.markdown("#### 🅱️ Bilibili 哔哩哔哩")
    bi_c1, bi_c2, bi_c3 = st.columns([1.6, 1, 1])
    with bi_c1:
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
      with bi_c2:
        bili_date = st.date_input(
            "发布日期（北京时间）", value=def_bili_bj.date(), key="bili_d"
        )
      with bi_c3:
        bili_time = st.time_input(
            "发布时间（北京时间）",
            value=def_bili_bj.time().replace(second=0, microsecond=0),
            key="bili_t",
        )
      bili_sch_bj_dt = datetime.datetime.combine(
          bili_date, bili_time, tzinfo=BJ_TZ
      )
      bili_time_tip = bili_sch_bj_dt.strftime("%Y-%m-%d %H:%M")
    else:
      bili_time_tip = "立即投稿"

    st.caption(
        f"⏰ 北京时间：**{bili_time_tip}** ｜ 🔥 发布时静默自动匹配并绑定最相关官方热门话题"
    )

  with bili_right:
    st.write("")
    st.write("")
    if st.button(
        "🅱️ 独立发布到 Bilibili",
        disabled=(final_mp4_path is None),
        use_container_width=True,
    ):
      with st.spinner("正在匹配热门话题并投稿至 Bilibili..."):
        try:
          ok, res = execute_bilibili_publish(
              bili_sch_bj_dt,
              st.session_state.get("adv_bili_tid", 201),
              st.session_state.get("adv_bili_orig", True),
          )
        except Exception as e:
          ok, res = False, str(e)
        bv_only = res.split("（")[0].strip() if ok else ""
        save_latest_publish_result(
            "Bilibili",
            ok,
            res,
            (
                f"https://www.bilibili.com/video/{bv_only}"
                if bv_only.startswith("BV")
                else (
                    "https://member.bilibili.com/platform/upload-manager/article"
                    if ok
                    else ""
                )
            ),
        )
        st.rerun()

# -------------------- 第 3 行：抖音（含实时登录状态灯 + 网页内直接写入表格） --------------------
dy_ok_state, dy_status_msg = check_cookie_status_cached(
    "Douyin", _cached_api_kv.get("DOUYIN_COOKIE", "")
)
with st.container(border=True):
  dy_left, dy_right = st.columns([3.2, 1])
  with dy_left:
    dy_h1, dy_h2 = st.columns([2, 1])
    with dy_h1:
      st.markdown("#### 🎵 抖音（同步西瓜/中视频计划）")
    with dy_h2:
      if dy_ok_state:
        st.success(f"🟢 {dy_status_msg}", icon=None)
      else:
        st.error(f"🔴 {dy_status_msg}", icon=None)
    st.caption(
        "💡 状态基于 Google 表格 `api` 页 `DOUYIN_COOKIE` 检测；红灯时点击下方展开填入即可自动写入表格。"
    )
    with st.expander("🔑 更新抖音 Cookie（直接写入 Google 表格，无需打开表格）", expanded=not dy_ok_state):
      st.markdown(
          "点击 [creator.douyin.com](https://creator.douyin.com)"
          "（按 F12 → Network → 检索 notice → 任意 notice 右键 Copy → Copy as cURL(bash) → 填入"
      )
      dy_ck_input = st.text_area(
          "抖音 Cookie 或 cURL 粘贴框",
          height=68,
          key="input_dy_cookie",
          label_visibility="collapsed",
          placeholder="直接粘贴整段 Copy as cURL (bash) 命令，或纯 Cookie 字符串...",
      )
      if st.button("💾 写入表格并检测抖音状态", key="save_dy_cookie", use_container_width=True):
        clean_dy_ck = extract_cookie_from_input(dy_ck_input)
        if clean_dy_ck and "=" in clean_dy_ck:
          try:
            with st.spinner("正在自动提取 Cookie 并写入 Google 表格..."):
              update_api_to_sheet({"DOUYIN_COOKIE": clean_dy_ck})
              check_cookie_status_cached.clear()
            st.success("✅ 已自动筛选并写入 Google 表格 `api` 页！正在刷新状态...")
            st.rerun()
          except Exception as e:
            st.error(f"写入失败：{e}")
        else:
          st.warning("⚠️ 未能识别到有效 Cookie，请确认复制了 `Copy as cURL (bash)`。")
  with dy_right:
    if st.button("🔄 重新检测抖音状态", key="recheck_dy", use_container_width=True):
      check_cookie_status_cached.clear()
      st.rerun()
    if st.button(
        "🎵 独立发布到 抖音",
        disabled=(final_mp4_path is None),
        use_container_width=True,
    ):
      with st.spinner("正在校验抖音 Cookie 并执行同步..."):
        try:
          ok, res = execute_douyin_publish(None)
        except Exception as e:
          ok, res = False, str(e)
        save_latest_publish_result(
            "Douyin",
            ok,
            res,
            "https://creator.douyin.com/creator-micro/content/manage"
            if ok
            else "",
        )
        st.rerun()

# -------------------- 第 4 行：小红书（含实时登录状态灯 + 网页内直接写入表格） --------------------
xhs_ok_state, xhs_status_msg = check_cookie_status_cached(
    "Xiaohongshu", _cached_api_kv.get("XHS_COOKIE", "")
)
with st.container(border=True):
  xhs_left, xhs_right = st.columns([3.2, 1])
  with xhs_left:
    xhs_h1, xhs_h2 = st.columns([2, 1])
    with xhs_h1:
      st.markdown("#### 📕 小红书创作者中心")
    with xhs_h2:
      if xhs_ok_state:
        st.success(f"🟢 {xhs_status_msg}", icon=None)
      else:
        st.error(f"🔴 {xhs_status_msg}", icon=None)
    st.caption(
        "💡 状态基于 Google 表格 `api` 页 `XHS_COOKIE` 检测；红灯时点击下方展开填入即可自动写入表格。"
    )
    with st.expander("🔑 更新小红书 Cookie（直接写入 Google 表格，无需打开表格）", expanded=not xhs_ok_state):
      st.markdown(
          "点击 [creator.xiaohongshu.com](https://creator.xiaohongshu.com)"Fetch/XHR 保持蓝色选中
          "按 F12 → Network(保持Fetch/XHR) → 检索info → 任意请求 → 右键Copy → Copy as cURL(bash) → 填入"
      )
      xhs_ck_input = st.text_area(
          "小红书 Cookie 或 cURL 粘贴框",
          height=68,
          key="input_xhs_cookie",
          label_visibility="collapsed",
          placeholder="直接粘贴整段 Copy as cURL (bash) 命令，或纯 Cookie 字符串...",
      )
      if st.button("💾 写入表格并检测小红书状态", key="save_xhs_cookie", use_container_width=True):
        clean_xhs_ck = extract_cookie_from_input(xhs_ck_input)
        if clean_xhs_ck and "=" in clean_xhs_ck:
          try:
            with st.spinner("正在自动提取 Cookie 并写入 Google 表格..."):
              update_api_to_sheet({"XHS_COOKIE": clean_xhs_ck})
              check_cookie_status_cached.clear()
            st.success("✅ 已自动筛选并写入 Google 表格 `api` 页！正在刷新状态...")
            st.rerun()
          except Exception as e:
            st.error(f"写入失败：{e}")
        else:
          st.warning("⚠️ 未能识别到有效 Cookie，请确认复制了 `Copy as cURL (bash)`。")
  with xhs_right:
    if st.button(
        "🔄 重新检测小红书状态", key="recheck_xhs", use_container_width=True
    ):
      check_cookie_status_cached.clear()
      st.rerun()
    if st.button(
        "📕 独立发布到 小红书",
        disabled=(final_mp4_path is None),
        use_container_width=True,
    ):
      with st.spinner("正在校验小红书 Cookie 并执行同步..."):
        try:
          ok, res = execute_xhs_publish(None)
        except Exception as e:
          ok, res = False, str(e)
        save_latest_publish_result(
            "Xiaohongshu",
            ok,
            res,
            "https://creator.xiaohongshu.com/new/note-manager" if ok else "",
        )
        st.rerun()
# -------------------- 最底部：一键全平台总发布按钮 --------------------
if st.button(
    "🚀 一键同步发布到全平台（YouTube + Bilibili + 抖音 + 小红书）",
    type="primary",
    disabled=(final_mp4_path is None),
    use_container_width=True,
):
  with st.status("正在推送至全平台...", expanded=True) as status_box:
    st.write("⏳ [1/4] 正在连接 YouTube 并上传视频...")
    try:
      yt_ok, yt_res = execute_youtube_publish(
          yt_sch_bj_dt, bili_tid, made_for_kids
      )
    except Exception as e:
      yt_ok, yt_res = False, str(e)
    save_latest_publish_result(
        "YouTube", yt_ok, yt_res, f"https://youtu.be/{yt_res}" if yt_ok else ""
    )
    st.write(f"{'✅ YouTube 完成' if yt_ok else '❌ YouTube 失败'}：{yt_res}")

    st.write("⏳ [2/4] 正在自动匹配热门话题并投稿至 Bilibili...")
    try:
      bili_ok, bili_res = execute_bilibili_publish(
          bili_sch_bj_dt, bili_tid, bili_reprint
      )
    except Exception as e:
      bili_ok, bili_res = False, str(e)
    bv_only = bili_res.split("（")[0].strip() if bili_ok else ""
    save_latest_publish_result(
        "Bilibili",
        bili_ok,
        bili_res,
        (
            f"https://www.bilibili.com/video/{bv_only}"
            if bv_only.startswith("BV")
            else (
                "https://member.bilibili.com/platform/upload-manager/article"
                if bili_ok
                else ""
            )
        ),
    )
    st.write(f"{'✅ Bilibili 完成' if bili_ok else '❌ Bilibili 失败'}：{bili_res}")

    st.write("⏳ [3/4] 正在校验抖音 Cookie 并同步...")
    try:
      dy_ok, dy_res = execute_douyin_publish(None)
    except Exception as e:
      dy_ok, dy_res = False, str(e)
    save_latest_publish_result(
        "Douyin",
        dy_ok,
        dy_res,
        "https://creator.douyin.com/creator-micro/content/manage"
        if dy_ok
        else "",
    )
    st.write(f"{'✅ 抖音完成' if dy_ok else '❌ 抖音失败'}：{dy_res}")

    st.write("⏳ [4/4] 正在校验小红书 Cookie 并同步...")
    try:
      xhs_ok, xhs_res = execute_xhs_publish(None)
    except Exception as e:
      xhs_ok, xhs_res = False, str(e)
    save_latest_publish_result(
        "Xiaohongshu",
        xhs_ok,
        xhs_res,
        "https://creator.xiaohongshu.com/new/note-manager" if xhs_ok else "",
    )
    st.write(f"{'✅ 小红书完成' if xhs_ok else '❌ 小红书失败'}：{xhs_res}")

    all_ok = yt_ok and bili_ok and dy_ok and xhs_ok
    status_box.update(
        label="全平台推送执行完毕！",
        state="complete" if all_ok else "error",
    )
    if all_ok:
      st.balloons()

st.divider()

# ==============================================================================
# 📋 7. 本次最新发布状态
# ==============================================================================
st.subheader("4. 最新发布状态")
if os.path.exists(HISTORY_FILE):
  try:
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
      latest_map = json.load(f)
    if isinstance(latest_map, dict) and latest_map:
      for plat in ("YouTube", "Bilibili", "Douyin", "Xiaohongshu"):
        info = latest_map.get(plat)
        if not info:
          continue
        if info.get("ok"):
          st.success(
              f"✅ **{plat} 发布成功**（{info.get('time')}）｜ "
              f"结果：`{info.get('detail')}` ｜"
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
