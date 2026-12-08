import asyncio
import datetime
import glob
import json
import os
import subprocess
import tempfile
import time
from bilibili_api import Credential as BiliCredential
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
st.title("🚀 全自动视频发布中心（5/5）")
st.caption(
    "锁定第 4 页高清成片 → AI 生成标题与简介 → 自定义截取/上传封面 →"
    " 一键同步发布至 YouTube 与 Bilibili。"
)

# ==============================================================================
# ⚙️ 1. 全局配置
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"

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
# B站常用分区 TID 对照表
BILI_ZONES = {
    201: "科技 · 科学科普 (推荐)",
    95: "科技 · 数码",
    208: "知识 · 校园学习",
    209: "知识 · 职业职场",
    207: "知识 · 财经商业",
    124: "知识 · 社科·法律·心理",
    171: "游戏 · 电子竞技",
    138: "生活 · 搞笑",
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


# ==============================================================================
# 🎬 2. 抓取第 4 页最终成片与封面工具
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


col_head1, col_head2 = st.columns([3, 1])
with col_head1:
  st.subheader("1. 锁定第 4 页最终成片")
with col_head2:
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
      f"✅ 已同步第 4 页高清成片：`{os.path.basename(final_mp4_path)}`"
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
# 🤖 3. 读取 Google 表格 & AI 生成标题与简介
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
你是一个专业的短视频运营专家。请根据以下视频分镜脚本，生成极具吸引力的视频标题、简介和标签（适配 YouTube 与 Bilibili）。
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


st.subheader("2. 读取 Google 表格脚本 & Gemini AI 自动写标题")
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
          st.success(
              f"已读取 {len(latest_records)} 行分镜并生成标题与简介！"
          )
    except Exception as e:
      st.error(f"生成失败：{e}")

if "poster_yt_title" not in st.session_state:
  st.session_state["poster_yt_title"] = "我的自动生成短视频"
if "poster_yt_desc" not in st.session_state:
  st.session_state["poster_yt_desc"] = "由自动化工作流制作发布。"
if "poster_yt_tags" not in st.session_state:
  st.session_state["poster_yt_tags"] = "短视频,自动化,科普"

video_title = st.text_input("视频标题（双平台共用，可微调）", key="poster_yt_title")
video_desc = st.text_area("视频简介（双平台共用）", key="poster_yt_desc", height=110)
video_tags = st.text_input("视频标签（英文逗号分隔）", key="poster_yt_tags")

st.divider()

# ==============================================================================
# 🖼️ 4. 封面图设置（YouTube 与 Bilibili 共用同一张封面）
# ==============================================================================
st.subheader("3. 封面图设置（YouTube & Bilibili 共用）")
thumb_c1, thumb_c2 = st.columns([1.2, 1.8])
with thumb_c1:
  thumb_mode = st.radio(
      "封面图来源",
      ["自定义截取成片某一秒（推荐）", "手动上传封面图片", "不设置封面"],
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
        "拖动选择截取第几秒（支持 0.1 秒精细微调）",
        min_value=0.0,
        max_value=float(round(max(0.5, max_vid_sec - 0.1), 1)),
        value=float(round(default_sec, 1)),
        step=0.1,
    )
  elif thumb_mode == "手动上传封面图片":
    custom_thumb_file = st.file_uploader(
        "上传 JPG / PNG 封面（小于 2MB）", type=["jpg", "jpeg", "png"]
    )

with thumb_c2:
  if thumb_mode == "自定义截取成片某一秒（推荐）" and final_mp4_path:
    preview_thumb = extract_auto_thumbnail(final_mp4_path, thumb_sec)
    if preview_thumb:
      st.image(
          preview_thumb,
          caption=f"当前预览：第 {thumb_sec:.1f} 秒画面（发布时将同步作为 YouTube 与 B站封面）",
          width=360,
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
# 📤 5. 双平台发布控制台（左侧 YouTube ｜ 右侧 Bilibili）
# ==============================================================================
st.subheader("4. 一键发布到各平台")
yt_col, bili_col = st.columns(2)

# -------------------- 左侧：YouTube 发布区 --------------------
with yt_col:
  st.markdown("### 📺 YouTube 发布")
  privacy_choice = st.selectbox(
      "YouTube 发布状态",
      [
          "public（立即公开发布，全网可见）",
          "schedule（定时/延时发布，到点自动公开）",
          "unlisted（不公开列出，仅凭链接可见）",
          "private（私享草稿，仅自己可见）",
      ],
      index=0,
  )
  raw_mode = privacy_choice.split("（")[0]

  publish_at_iso = None
  if raw_mode == "schedule":
    privacy_status = "private"
    local_tz = datetime.timezone(datetime.timedelta(hours=-5))  # 美东时间 EST
    now_local = datetime.datetime.now(local_tz)
    default_dt = now_local + datetime.timedelta(hours=1)

    sc1, sc2 = st.columns(2)
    with sc1:
      sch_date = st.date_input("YT 发布日期", value=default_dt.date())
    with sc2:
      sch_time = st.time_input(
          "YT 发布时间（美东 EST）",
          value=default_dt.time().replace(second=0, microsecond=0),
      )

    scheduled_dt = datetime.datetime.combine(sch_date, sch_time, tzinfo=local_tz)
    if scheduled_dt <= now_local + datetime.timedelta(minutes=5):
      st.warning("⚠️ 定时时间必须晚于当前时间至少 5~15 分钟！")
    else:
      publish_at_iso = scheduled_dt.isoformat()
      st.info(f"⏰ YT 定时：{publish_at_iso}")
  else:
    privacy_status = raw_mode

  made_for_kids = st.checkbox("是否为儿童专属内容（Made for Kids）", value=False)

  if st.button(
      "🚀 一键发布到 YouTube",
      type="primary",
      disabled=(final_mp4_path is None),
      use_container_width=True,
  ):
    if "youtube_token" not in st.secrets:
      st.error("未检测到 youtube_token，请先在 Streamlit Secrets 中配置！")
    elif not final_mp4_path or not os.path.exists(final_mp4_path):
      st.error("找不到最终成片文件，请返回第 4 页重新合成。")
    elif raw_mode == "schedule" and not publish_at_iso:
      st.error("请先选择一个有效的定时发布时间！")
    else:
      with st.spinner("正在推送至 YouTube..."):
        try:
          token_info = json.loads(st.secrets["youtube_token"])
          creds = UserCredentials.from_authorized_user_info(token_info)
          if creds.expired and creds.refresh_token:
            creds.refresh(Request())

          youtube = build("youtube", "v3", credentials=creds)
          status_dict = {
              "privacyStatus": privacy_status,
              "selfDeclaredMadeForKids": made_for_kids,
          }
          if publish_at_iso:
            status_dict["publishAt"] = publish_at_iso

          request_body = {
              "snippet": {
                  "title": video_title.strip() or "未命名视频",
                  "description": video_desc.strip(),
                  "tags": [
                      t.strip() for t in video_tags.split(",") if t.strip()
                  ],
                  "categoryId": "22",
              },
              "status": status_dict,
          }

          media = MediaFileUpload(
              final_mp4_path, chunksize=-1, resumable=True, mimetype="video/mp4"
          )
          response = (
              youtube.videos()
              .insert(part="snippet,status", body=request_body, media_body=media)
              .execute()
          )
          video_id = response["id"]

          thumb_msg = "未设置封面"
          final_thumb = prepare_final_thumbnail_path()
          if final_thumb and os.path.exists(final_thumb):
            try:
              mime_t = (
                  "image/png" if final_thumb.endswith(".png") else "image/jpeg"
              )
              youtube.thumbnails().set(
                  videoId=video_id,
                  media_body=MediaFileUpload(final_thumb, mimetype=mime_t),
              ).execute()
              thumb_msg = "✅ 封面已同步"
            except Exception as te:
              thumb_msg = f"⚠️ 封面设置失败({te})"

          st.balloons()
          st.success(f"🎉 YouTube 发布成功！{thumb_msg}")
          st.markdown(
              f"📺 **[观看视频](https://youtu.be/{video_id})** ｜ "
              f"⚙️ **[Studio 后台](https://studio.youtube.com/video/{video_id}/edit)**"
          )
        except Exception as e:
          st.error(f"YouTube 发布失败：{e}")

# -------------------- 右侧：Bilibili 发布区 --------------------
with bili_col:
  st.markdown("### 🅱️ Bilibili（B站）同步发布")
  bili_tid = st.selectbox(
      "选择 B站投稿分区",
      options=list(BILI_ZONES.keys()),
      format_func=lambda k: BILI_ZONES[k],
      index=0,
  )
  bili_pub_mode = st.selectbox(
      "B站发布方式",
      ["立即发布（审核通过后自动公开）", "定时发布（需晚于当前 2 小时以上）"],
      index=0,
  )
  bili_dtime = None
  if "定时发布" in bili_pub_mode:
    bj_tz = datetime.timezone(datetime.timedelta(hours=8))  # B站服务器使用北京时间
    now_bj = datetime.datetime.now(bj_tz)
    def_bj = now_bj + datetime.timedelta(hours=3)
    bc1, bc2 = st.columns(2)
    with bc1:
      b_date = st.date_input("B站发布日期（北京时间）", value=def_bj.date())
    with bc2:
      b_time = st.time_input(
          "B站发布时间（北京时间）",
          value=def_bj.time().replace(second=0, microsecond=0),
      )
    b_dt = datetime.datetime.combine(b_date, b_time, tzinfo=bj_tz)
    if b_dt <= now_bj + datetime.timedelta(hours=2):
      st.warning("⚠️ B站规定定时发布必须晚于当前北京时间至少 2 小时！")
    else:
      bili_dtime = int(b_dt.timestamp())
      st.info(f"⏰ B站定时（北京时间）：{b_dt.strftime('%Y-%m-%d %H:%M')}")

  bili_reprint = st.checkbox("声明为原创投稿（取消勾选则为转载）", value=True)

  async def _upload_to_bilibili_async(
      mp4_file: str,
      cover_file: str | None,
      title: str,
      desc: str,
      tags_list: list[str],
      tid: int,
      dtime_ts: int | None,
      is_original: bool,
  ):
    cred = BiliCredential(
        sessdata=get_config(["BILI_SESSDATA"]),
        bili_jct=get_config(["BILI_JCT"]),
        buvid3=get_config(["BILI_BUVID3"]),
    )
    # 若无封面则必须传一张默认图，B站接口强制要求封面参数
    if not cover_file or not os.path.exists(cover_file):
      cover_file = extract_auto_thumbnail(mp4_file, 1.0)
    if not cover_file:
      raise RuntimeError("B站投稿必须包含封面图，请开启自动截取或上传封面。")

    meta = video_uploader.VideoMeta(
        tid=tid,
        title=title[:80],
        desc=desc[:2000],
        cover=cover_file,
        tags=tags_list[:10] if tags_list else ["科普", "短视频"],
        copyright=1 if is_original else 2,
        source="" if is_original else "网络",
        dtime=dtime_ts,
    )
    page = video_uploader.VideoUploaderPage(
        path=mp4_file,
        title=title[:80],
        description=desc[:2000],
    )
    uploader = video_uploader.VideoUploader([page], meta, cred)
    return await uploader.start()

  if st.button(
      "🚀 同步发布到 Bilibili",
      type="secondary",
      disabled=(final_mp4_path is None),
      use_container_width=True,
  ):
    if not get_config(["BILI_SESSDATA"]) or not get_config(["BILI_JCT"]):
      st.error(
          "未检测到 B站凭证！请在 Secrets 中配置 BILI_SESSDATA、BILI_JCT 和"
          " BILI_BUVID3。"
      )
    elif not final_mp4_path or not os.path.exists(final_mp4_path):
      st.error("找不到最终成片文件，请返回第 4 页重新合成。")
    elif "定时发布" in bili_pub_mode and not bili_dtime:
      st.error("请先选择一个晚于当前北京时间 2 小时以上的发布时间！")
    else:
      with st.spinner("正在分片上传视频并投稿至 Bilibili，请稍候..."):
        try:
          clean_tags = [t.strip() for t in video_tags.split(",") if t.strip()]
          cover_path = prepare_final_thumbnail_path()
          res = asyncio.run(
              _upload_to_bilibili_async(
                  mp4_file=final_mp4_path,
                  cover_file=cover_path,
                  title=video_title.strip() or "自动生成科普短视频",
                  desc=video_desc.strip(),
                  tags_list=clean_tags,
                  tid=bili_tid,
                  dtime_ts=bili_dtime,
                  is_original=bili_reprint,
              )
          )
          bvid = res.get("bvid", "")
          st.balloons()
          st.success(f"🎉 Bilibili 投稿成功！BV号：`{bvid}`")
          st.markdown(
              f"📺 **[前往 B站创作中心查看稿件](https://member.bilibili.com/platform/upload-manager/article)**"
          )
        except Exception as be:
          st.error(f"Bilibili 投稿失败：{be}")
