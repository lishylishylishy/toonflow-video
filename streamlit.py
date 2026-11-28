import streamlit as st

st.set_page_config(
    page_title="Auto Video Studio",
    page_icon="🎬",
    layout="wide",
    initial_sidebar_state="expanded",
)

import json
import os
import time
import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
import requests

# ==============================================================================
# ⚙️ 【全局配置区】
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
SHEET_EMBED_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/htmlview"

TAB_NAME_MOTION = "motion-Script"
TAB_NAME_PROMPT = "prompt"

MOTION_HEADERS = [
    "序号",
    "片段",
    "片段时长",
    "画面类型",
    "画面数据",
    "入场动效",
    "标题文字",
    "配音人物",
    "配音语气",
    "配音文字",
    "背景音",
]

RECOMMENDED_MODELS = {
    "gemini-3.5-flash-lite": "⚡ gemini-3.5-flash-lite (推荐！)",
    "gemini-3.1-flash-lite": "⚡ gemini-3.1-flash-lite (额度大！)",
    "gemini-3.8-flash": "🧠 gemini-3.8-flash (最新性能王！)",
}


def get_secret(key, default=""):
    try:
        return st.secrets[key] if key in st.secrets else os.getenv(key, default)
    except Exception:
        return os.getenv(key, default)


def get_gspread_client():
    gcp_key_str = get_secret("GCP_SA_KEY", "")
    if not gcp_key_str:
        raise RuntimeError("未配置 GCP_SA_KEY")
    creds_info = (
        json.loads(gcp_key_str)
        if isinstance(gcp_key_str, str)
        else dict(gcp_key_str)
    )
    creds = Credentials.from_service_account_info(
        creds_info,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    return gspread.authorize(creds)


def safe_get_sheet_records(ws):
    """安全读取工作表为字典列表，自动忽略空表头列与空行"""
    all_values = ws.get_all_values()
    if not all_values or len(all_values) < 2:
        return []
    headers = [h.strip() for h in all_values[0]]
    records = []
    for row in all_values[1:]:
        if not any(cell.strip() for cell in row):
            continue
        item = {}
        for idx, h in enumerate(headers):
            if h and h not in item:
                item[h] = row[idx] if idx < len(row) else ""
        records.append(item)
    return records


@st.cache_data(ttl=60)
def fetch_prompts_from_sheet():
    try:
        gc = get_gspread_client()
        sh = gc.open_by_url(SHEET_EDIT_URL)
        ws_prompt = sh.worksheet(TAB_NAME_PROMPT)
        records = ws_prompt.get_all_values()
        prompts = {}
        for row in records:
            if len(row) >= 2 and row[0].strip():
                prompts[row[0].strip()] = row[1].strip()
        return prompts if prompts else {"默认": "请在 prompt 表格中添加数据。"}
    except Exception as e:
        return {"读取错误": f"读取 prompt 表格失败: {e}"}


@st.cache_data(ttl=10)
def fetch_motion_records():
    """读取 motion-Script 最新分镜数据"""
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    try:
        ws = sh.worksheet(TAB_NAME_MOTION)
        return safe_get_sheet_records(ws)
    except Exception:
        return []


def clear_motion_sheet():
    """清空 motion-Script 现有数据并保留表头"""
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    try:
        ws = sh.worksheet(TAB_NAME_MOTION)
        ws.clear()
        ws.append_row(MOTION_HEADERS)
    except Exception:
        ws = sh.add_worksheet(title=TAB_NAME_MOTION, rows="100", cols="20")
        ws.append_row(MOTION_HEADERS)
    fetch_motion_records.clear()


# ==============================================================================
# 🤖 【核心逻辑：AI 解析与写入 Google 表格】
# ==============================================================================
def call_gemini_json(prompt_text, model_name):
    gemini_key = get_secret("GEMINI_API_KEY", "")
    if not gemini_key:
        raise RuntimeError("未配置 GEMINI_API_KEY")

    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {"response_mime_type": "application/json"},
    }
    candidate_models = [model_name] + [
        m for m in RECOMMENDED_MODELS.keys() if m != model_name
    ]
    res = None
    for current_model in candidate_models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{current_model}:generateContent?key={gemini_key}"
        for attempt in range(3):
            res = requests.post(
                url,
                headers={"Content-Type": "application/json"},
                json=payload,
                timeout=90,
            )
            if res.status_code == 200:
                break
            if res.status_code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(
                f"模型 [{current_model}] 请求失败 ({res.status_code}): {res.text}"
            )
        if res is not None and res.status_code == 200:
            break
    if res is None or res.status_code != 200:
        raise RuntimeError("模型无响应")

    text_content = res.json()["candidates"][0]["content"]["parts"][0]["text"]
    start_idx, end_idx = text_content.find("{"), text_content.rfind("}")
    if start_idx == -1:
        start_idx = text_content.find("[")
    if end_idx == -1 or text_content.rfind("]") > end_idx:
        end_idx = text_content.rfind("]")
    clean_json = (
        text_content[start_idx : end_idx + 1]
        if start_idx != -1 and end_idx != -1
        else text_content
    )
    return json.loads(clean_json)


def process_and_append_motion(raw_text, selected_prompt, model_name):
    gc = get_gspread_client()
    sh = gc.open_by_url(SHEET_EDIT_URL)
    st.toast("⏳ 正在请求 AI 拆解 Motion 分镜...")

    final_prompt = f"{selected_prompt}\n\n【草稿文案内容】：\n{raw_text}"
    result_data = call_gemini_json(final_prompt, model_name)

    motion_new = (
        result_data.get("motion_script")
        or result_data.get("motion-Script")
        or result_data.get("script")
        or []
    )
    if not motion_new:
        raise RuntimeError("AI 未返回有效的分镜列表，请检查 Prompt 格式。")

    try:
        ws_motion = sh.worksheet(TAB_NAME_MOTION)
        # 若表头为空则补写表头
        if not ws_motion.row_values(1):
            ws_motion.append_row(MOTION_HEADERS)
    except Exception:
        ws_motion = sh.add_worksheet(title=TAB_NAME_MOTION, rows="100", cols="20")
        ws_motion.append_row(MOTION_HEADERS)

    rows_to_add = [
        [str(item.get(col, "")) for col in MOTION_HEADERS] for item in motion_new
    ]
    ws_motion.append_rows(rows_to_add)
    fetch_motion_records.clear()


# ==============================================================================
# 🎨 【Streamlit 样式与侧边栏】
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
        iframe { border-radius: 8px; border: 1px solid #e0e0e0; }
    </style>
""",
    unsafe_allow_html=True,
)

available_prompts = fetch_prompts_from_sheet()

with st.sidebar:
    st.header("📊 Google 表格数据")
    st.link_button(
        "🔗 打开 Google 表格编辑", SHEET_EDIT_URL, use_container_width=True
    )
    with st.expander("📋 表格实时预览（可切换查看）", expanded=True):
        st.components.v1.iframe(SHEET_EMBED_URL, height=580, scrolling=True)

# ==============================================================================
# 🖥️ 【主界面渲染区】
# ==============================================================================
st.title("🎬 Auto Video Studio")
st.divider()

# ------------------------------------------------------------------------------
# 第一部分：草稿解析 -> 写入 motion-Script
# ------------------------------------------------------------------------------
st.subheader("1. 草稿拆解（生成 Motion 分镜）")

prompt_keys = list(available_prompts.keys()) if isinstance(available_prompts, dict) else []
default_prompt_idx = prompt_keys.index("Motion分镜") if "Motion分镜" in prompt_keys else 0

c_p1, c_p2 = st.columns([1.2, 1])
with c_p1:
    selected_prompt_name = st.selectbox(
        "选择 Prompt 模板",
        prompt_keys,
        index=default_prompt_idx,
    )
with c_p2:
    selected_model = st.selectbox(
        "选择解析模型",
        list(RECOMMENDED_MODELS.keys()),
        format_func=lambda k: RECOMMENDED_MODELS[k],
    )

with st.expander("📝 查看 / 临时微调当前 Prompt", expanded=False):
    current_prompt_text = st.text_area(
        "Prompt 内容",
        value=available_prompts.get(selected_prompt_name, "")
        if isinstance(available_prompts, dict)
        else "",
        height=180,
        label_visibility="collapsed",
    )

raw_story = st.text_area(
    "输入草稿文案",
    height=180,
    placeholder="在此粘贴你要做成科普/解说视频的草稿文案...",
)

col_run, col_clear = st.columns([3, 1])
with col_run:
    if st.button("🚀 解析并写入 motion-Script", type="primary", use_container_width=True):
        if raw_story.strip():
            try:
                process_and_append_motion(raw_story, current_prompt_text, selected_model)
                st.success("✅ 拆解完成并已写入 `motion-Script`！请在下方或左侧表格确认修改。")
                time.sleep(0.8)
                st.rerun()
            except Exception as e:
                st.error(f"解析失败：{e}")
        else:
            st.warning("请先输入草稿文案。")

with col_clear:
    if st.button("🗑️ 清空旧分镜表", use_container_width=True, help="开始新视频前清空 motion-Script 旧数据"):
        try:
            clear_motion_sheet()
            st.toast("已清空 motion-Script 表格")
            time.sleep(0.5)
            st.rerun()
        except Exception as e:
            st.error(f"清空失败：{e}")

st.divider()

# ------------------------------------------------------------------------------
# 第二部分：分镜结果确认（同步 Google 表格修改，准备进入配音）
# ------------------------------------------------------------------------------
h_c1, h_c2 = st.columns([4, 1])
with h_c1:
    st.subheader("2. 分镜数据确认（`motion-Script`）")
with h_c2:
    if st.button("🔄 同步最新表格", use_container_width=True):
        fetch_motion_records.clear()
        st.rerun()

st.caption("提示：你可以在左侧（或新标签页）打开 Google 表格直接修改文字、图表数据或动效，改完点击右上角 **「🔄 同步最新表格」** 确认无误后，前往左侧边栏 **`voice`** 页面生成配音。")

try:
    motion_records = fetch_motion_records()
    if motion_records:
        df_motion = pd.DataFrame(motion_records)
        # 同步存入 session_state，方便切到 voice 页面时直接读取
        st.session_state["script_data"] = motion_records
        st.session_state["shared_script_df"] = df_motion

        st.dataframe(df_motion, use_container_width=True, hide_index=True)
        st.success(f"当前共确认 **{len(motion_records)}** 个分镜镜头，可直接进入下一步 **`voice`** 配音。")
    else:
        st.info("`motion-Script` 表格当前为空，请在上方输入草稿文案并点击解析。")
except Exception as e:
    st.error(f"读取 `motion-Script` 表格失败：{e}")
