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
    "自动抓取第 4 页合成的最终高清成片，读取 Google 表格脚本由 AI"
    " 生成爆款标题，一键发布至 YouTube。"
)

# ==============================================================================
# ⚙️ 1. 全局配置（与 4_Render.py 保持一致）
# ==============================================================================
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_MOTION = "motion-Script"


# 获取与 4_Render.py 共享的全局状态字典（兼容你前几页的 _store 架构）
@st.cache_resource
def _get_shared_store():
  return {}


_store = _get_shared_store()


# ==============================================================================
# 🎬 2. 精准抓取 4_Render.py 生成的最终高清 MP4 成片（绝不抓取素材）
# ==============================================================================
def get_rendered_final_mp4() -> str | None:
  # 优先从共享 _store 读取 4_Render.py 写入的 final_rendered_mp4
  mp4_path = _store.get("final_rendered_mp4")
  if (
      isinstance(mp4_path, str)
      and os.path.isfile(mp4_path)
      and os.path.getsize(mp4_path) > 1024
  ):
    return mp4_path
  # 兜底检查 session_state
  ss_path = st.session_state.get("final_rendered_mp4")
  if (
      isinstance(ss_path, str)
      and os.path.isfile(ss_path)
      and os.path.getsize(ss_path) > 1024
  ):
    return ss_path
  return None


final_mp4_path = get_rendered_final_mp4()

st.subheader("1. 锁定第 4 页最终成片")
if final_mp4_path:
  file_size_mb = os.path.getsize(final_mp4_path) / (1024 * 1024)
  st.success(
      f"✅ 已自动锁定第 4 页生成的最终高清成片：`{os.path.basename(final_mp4_path)}`"
      f"（大小：{file_size_mb:.2f} MB）"
  )
  # 轻量预览（如果第4页有生成低清预览优先用预览播放，节省内存）
  preview_path = _store.get("final_rendered_preview") or final_mp4_path
  if os.path.isfile(preview_path):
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
# 🤖 3. 读取 Google 表格脚本 & AI 自动生成标题与简介
# ==============================================================================
def fetch_script_summary_from_sheet() -> str:
  """直接复用你原有的 Service Account 凭证读取 motion-Script 表格内容"""
  # 优先用第4页已经抓好的缓存，没有则直接连表抓取
  records = _store.get("script_data")
  if not records:
    # 自动寻找 st.secrets 中的服务账号配置（兼容常见命名）
    sa_info = None
    for key in [
        "gcp_service_account",
        "google_service_account",
        "service_account",
        "GOOGLE_CREDENTIALS",
    ]:
      if key in st.secrets:
        val = st.secrets[key]
        sa_info = json.loads(val) if isinstance(val, str) else dict(val)
        break
    if not sa_info:
      raise ValueError(
          "未在 st.secrets 中找到 Google 表格服务账号凭证，请先在第 4"
          " 页点击一次抓取表格。"
      )

    scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
    creds = ServiceCredentials.from_service_account_info(sa_info, scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_url(DEFAULT_SHEET_URL)
    ws = sh.worksheet(TAB_NAME_MOTION)
    records = ws.get_all_records()

  # 提取每一镜的标题与口播文案，拼成脚本摘要
  lines = []
  for idx, row in enumerate(records, 1):
    seg_title = str(row.get("片段标题") or row.get("标题") or "").strip()
    voice_txt = str(
        row.get("口播文案") or row.get("配音文案") or row.get("字幕") or ""
    ).strip()
    if seg_title or voice_txt:
      lines.append(f"镜头{idx} [{seg_title}]: {voice_txt}")
  return "\n".join(lines)


def generate_metadata_with_ai(script_text: str) -> dict:
  """调用 AI 根据脚本生成 YouTube 爆款标题、简介和标签"""
  prompt = f"""
    你是一个专业的 YouTube 短视频运营专家。请根据以下视频分镜脚本，生成极具吸引力的 YouTube 视频标题、简介和标签。
    要求：
    1. 标题（title）：简短有力、制造好奇心或直接点出核心价值（控制在 60 字以内）。
    2. 简介（description）：总结视频核心看点，分段清晰，适合 YouTube 展示。
    3. 标签（tags）：5~8 个高相关度关键词，用英文逗号分隔。
    
    请严格以纯 JSON 格式返回，不要包含 Markdown 代码块标记，格式如下：
    {{"title": "...", "description": "...", "tags": "标签1,标签2,标签3"}}

    【视频分镜脚本】：
    {script_text[:3500]}
    """

  # 自动检测你 st.secrets 中已配置的 AI API Key（支持 Gemini / OpenAI / DeepSeek）
  if "GEMINI_API_KEY" in st.secrets or "GOOGLE_API_KEY" in st.secrets:
    api_key = st.secrets.get("GEMINI_API_KEY") or st.secrets.get(
        "GOOGLE_API_KEY"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    resp = requests.post(
        url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=30
    )
    resp.raise_for_status()
    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
  elif "OPENAI_API_KEY" in st.secrets:
    api_key = st.secrets["OPENAI_API_KEY"]
    base_url = st.secrets.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    resp = requests.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": st.secrets.get("OPENAI_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=30,
    )
    resp.raise_for_status()
    raw_text = resp.json()["choices"][0]["message"]["content"]
  elif "DEEPSEEK_API_KEY" in st.secrets:
    api_key = st.secrets["DEEPSEEK_API_KEY"]
    resp = requests.post(
        "https://api.deepseek.com/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=30,
    )
    resp.raise_for_status()
    raw_text = resp.json()["choices"][0]["message"]["content"]
  else:
    raise ValueError(
        "未在 st.secrets 中检测到 GEMINI_API_KEY / OPENAI_API_KEY /"
        " DEEPSEEK_API_KEY，请检查 Secrets 里的 Key 名称。"
    )

  # 清洗 JSON 字符串并解析
  clean_json = raw_text.strip().removeprefix("```json").removesuffix("```").strip()
  return json.loads(clean_json)


st.subheader("2. AI 读取表格脚本生成标题与简介")
col_ai1, col_ai2 = st.columns([1, 2])
with col_ai1:
  if st.button(
      "✨ 读取表格并让 AI 写标题", type="secondary", use_container_width=True
  ):
    try:
      with st.spinner("正在读取 Google 表格脚本并呼叫 AI 撰写标题..."):
        script_summary = fetch_script_summary_from_sheet()
        if not script_summary:
          st.warning("表格中未读取到有效的口播或标题文案。")
        else:
          ai_res = generate_metadata_with_ai(script_summary)
          st.session_state["poster_yt_title"] = ai_res.get("title", "")
          st.session_state["poster_yt_desc"] = ai_res.get("description", "")
          st.session_state["poster_yt_tags"] = ai_res.get("tags", "")
          st.success("AI 已根据最新表格内容生成标题和简介！")
    except Exception as e:
      st.error(f"AI 生成失败：{e}")

# 初始化输入框默认值
if "poster_yt_title" not in st.session_state:
  st.session_state["poster_yt_title"] = "我的自动生成短视频"
if "poster_yt_desc" not in st.session_state:
  st.session_state["poster_yt_desc"] = "由自动化工作流制作发布。"
if "poster_yt_tags" not in st.session_state:
  st.session_state["poster_yt_tags"] = "短视频,自动化,科普"

video_title = st.text_input("视频标题（可手动微调）", key="poster_yt_title")
video_desc = st.text_area("视频简介", key="poster_yt_desc", height=120)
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
    with st.spinner("正在将高清成片推送到 YouTube，请勿关闭页面..."):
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
