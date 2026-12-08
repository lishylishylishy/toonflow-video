import json
import os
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
    "精准锁定第 4 页合成的最终高清成片，读取 Google 表格 motion-Script 调用"
    " Gemini 生成标题与简介，一键发布至 YouTube。"
)

# ==============================================================================
# ⚙️ 1. 全局配置（100% 对齐你前几页与 4_Render.py 的真实配置）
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
# 💾 2. 跨页面共享存储（仅读取 4_Render.py 写入的 final_rendered_mp4，绝不抓取素材）
# ==============================================================================
@st.cache_resource
def get_global_store() -> dict:
  return {
      "script_data": [],
      "final_rendered_mp4": None,
      "final_rendered_preview": None,
  }


_store = get_global_store()


def get_rendered_final_mp4() -> str | None:
  """只读取第 4 页合成完毕的高清母带成片路径，绝不触碰前几页素材缓存"""
  mp4_path = _store.get("final_rendered_mp4")
  if (
      isinstance(mp4_path, str)
      and os.path.isfile(mp4_path)
      and os.path.getsize(mp4_path) > 1024
  ):
    return mp4_path
  return None


final_mp4_path = get_rendered_final_mp4()

st.subheader("1. 锁定第 4 页最终成片（已隔离前序素材）")
if final_mp4_path:
  file_size_mb = os.path.getsize(final_mp4_path) / (1024 * 1024)
  st.success(
      f"✅ 已精准锁定第 4 页生成的最终高清成片：`{os.path.basename(final_mp4_path)}`"
      f"（大小：{file_size_mb:.2f} MB）"
  )
  preview_path = _store.get("final_rendered_preview") or final_mp4_path
  if isinstance(preview_path, str) and os.path.isfile(preview_path):
    with st.expander("点击展开预览当前锁定成片", expanded=False):
      st.video(preview_path)
else:
  st.warning(
      "⚠️ 尚未检测到第 4 页生成的最终成片！请先前往 **4_Render** 页面点击「🚀"
      " 一键合成完整视频成片」，或下方手动上传。"
  )
  manual_upload = st.file_uploader(
      "备用通道：手动拖入 MP4 成片", type=["mp4"]
  )
  if manual_upload:
    temp_manual = "temp_manual_poster.mp4"
    with open(temp_manual, "wb") as f:
      f.write(manual_upload.getbuffer())
    final_mp4_path = temp_manual

st.divider()


# ==============================================================================
# 🤖 3. 读取 Google 表格 motion-Script & 调用 Gemini AI 自动写标题与简介
# ==============================================================================
def fetch_motion_records_direct() -> list[dict]:
  """使用与 4_Render.py 完全一致的 GCP_SA_KEY 直接读取 motion-Script 表"""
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
  records = []
  for row in all_values[1:]:
    if not any(str(cell).strip() for cell in row):
      continue
    rec = {
        h: (row[idx] if idx < len(row) else "")
        for idx, h in enumerate(headers)
        if h
    }
    records.append(rec)
  return records


def build_script_summary(records: list[dict]) -> str:
  """严格按照 MOTION_HEADERS 提取：序号、片段、标题文字、配音文字"""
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
  """调用你已配置的 Gemini API Key 与推荐模型生成标题、简介和标签"""
  api_key = get_config(GEMINI_API_KEY_SECRET_KEYS)
  if not api_key:
    raise RuntimeError(
        "未检测到 GEMINI_API_KEY / gemini_api_key / GOOGLE_API_KEY，请检查"
        " Secrets。"
    )

  prompt = f"""
你是一个专业的 YouTube 短视频运营专家。请根据以下视频分镜脚本（来自 motion-Script 表格），生成极具吸引力的 YouTube 视频标题、简介和标签。
要求：
1. 标题（title）：简短有力、制造悬念或直接点出核心价值（控制在 60 字以内，不要带书名号）。
2. 简介（description）：清晰概括视频核心看点，分段合理，适合 YouTube 展示。
3. 标签（tags）：5~8 个高相关度关键词，用英文逗号分隔。

请严格以纯 JSON 格式返回，不要包含任何 Markdown 代码块标记，格式如下：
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
  resp.raise_for_status()
  raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
  clean_json = (
      raw_text.strip().removeprefix("```json").removesuffix("```").strip()
  )
  return json.loads(clean_json)


st.subheader("2. 读取 Google 表格脚本 & Gemini AI 自动写标题")
col_ai1, col_ai2, col_ai3 = st.columns([1.4, 1.3, 1.3])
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
      with st.spinner("正在读取 Google 表格 motion-Script 并调用 Gemini 生成..."):
        # 每次点击主动拉取最新表格，确保与你刚改的表格内容同步
        latest_records = fetch_motion_records_direct()
        if latest_records:
          _store["script_data"] = latest_records
        else:
          latest_records = _store.get("script_data") or []

        script_summary = build_script_summary(latest_records)
        if not script_summary:
          st.warning(
              "表格 motion-Script 中未读取到有效的「片段 / 标题文字 /"
              " 配音文字」。"
          )
        else:
          ai_res = generate_metadata_with_gemini(script_summary, selected_model)
          st.session_state["poster_yt_title"] = ai_res.get("title", "")
          st.session_state["poster_yt_desc"] = ai_res.get("description", "")
          st.session_state["poster_yt_tags"] = ai_res.get("tags", "")
          st.success(
              f"已读取 {len(latest_records)} 行分镜，并由 {selected_model}"
              " 生成标题与简介！"
          )
    except Exception as e:
      st.error(f"读取表格或 AI 生成失败：{e}")

if "poster_yt_title" not in st.session_state:
  st.session_state["poster_yt_title"] = "我的自动生成短视频"
if "poster_yt_desc" not in st.session_state:
  st.session_state["poster_yt_desc"] = "由自动化工作流制作发布。"
if "poster_yt_tags" not in st.session_state:
  st.session_state["poster_yt_tags"] = "短视频,自动化,科普"

video_title = st.text_input("视频标题（可手动微调）", key="poster_yt_title")
video_desc = st.text_area("视频简介", key="poster_yt_desc", height=130)
video_tags = st.text_input("视频标签（英文逗号分隔）", key="poster_yt_tags")

st.divider()

# ==============================================================================
# 📤 4. 一键发布到 YouTube
# ==============================================================================
st.subheader("3. 一键发布到 YouTube")

if st.button(
    "🚀 立即上传并发布到 YouTube",
    type="primary",
    disabled=(final_mp4_path is None),
    use_container_width=True,
):
  if "youtube_token" not in st.secrets:
    st.error(
        "未检测到 youtube_token，请先在 Streamlit 后台 Settings -> Secrets"
        " 中配置！"
    )
  elif not final_mp4_path or not os.path.exists(final_mp4_path):
    st.error("找不到最终成片文件，请返回第 4 页重新合成。")
  else:
    with st.spinner("正在将第 4 页高清成片推送到 YouTube，请勿关闭页面..."):
      try:
        token_info = json.loads(st.secrets["youtube_token"])
        creds = UserCredentials.from_authorized_user_info(token_info)
        if creds.expired and creds.refresh_token:
          creds.refresh(Request())

        youtube = build("youtube", "v3", credentials=creds)

        request_body = {
            "snippet": {
                "title": video_title.strip() or "未命名视频",
                "description": video_desc.strip(),
                "tags": [
                    t.strip() for t in video_tags.split(",") if t.strip()
                ],
                "categoryId": "22",
            },
            "status": {
                "privacyStatus": "private",  # 未过 Google 官方审核前保持 private，审核通过后可改为 public
                "selfDeclaredMadeForKids": False,
            },
        }

        media = MediaFileUpload(
            final_mp4_path, chunksize=-1, resumable=True, mimetype="video/mp4"
        )
        request = youtube.videos().insert(
            part="snippet,status", body=request_body, media_body=media
        )
        response = request.execute()

        video_id = response["id"]
        st.balloons()
        st.success(f"🎉 上传成功！视频 ID：`{video_id}`")
        st.markdown(
            f"👉 **[点击此处直达 YouTube 工作室设为公开](https://studio.youtube.com/video/{video_id}/edit)**"
        )
      except Exception as e:
        st.error(f"YouTube 上传失败：{e}")
