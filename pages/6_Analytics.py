import asyncio
import base64
import datetime
import json
import os
from bilibili_api import Credential as BiliCredential
from bilibili_api import user as bili_user
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google.oauth2.service_account import Credentials as ServiceCredentials
from googleapiclient.discovery import build
import gspread
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="全平台视频数据中心", page_icon="📊", layout="wide")
st.title("📊 全平台账号与视频数据中心（6/6）")
st.caption(
    "直接从云端 api 配置表拉取 YouTube 频道近 30 天每日独立报表、账号总览及单条视频明细。"
)

# ==============================================================================
# ⚙️ 1. 全局配置与 Google 表格 api 页动态读写（与 5_Poster 保持完全一致）
# ==============================================================================
SHEET_EDIT_URL = "https://docs.google.com/spreadsheets/d/1Y8YOEl5G2HV4C3WLZz9ttEEoByuWKGLqh_nmWvcb-_M/edit"
TAB_NAME_API = "api"
GCP_SERVICE_ACCOUNT_SECRET_KEYS = ("GCP_SA_KEY", "gcp_sa_key")
GOOGLE_API_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))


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
  """读取 Google 表格 api 页的所有 key -> value"""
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
  """按 A 列名称动态定位所在行，写回最新 Token/Cookie 到 B 列并记录 C 列更新时间"""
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


col_top1, col_top2 = st.columns([4, 1])
with col_top2:
  if st.button(
      "🔄 刷新全平台最新数据", type="primary", use_container_width=True
  ):
    st.cache_data.clear()
    st.rerun()


# ==============================================================================
# 📺 2. YouTube 频道总览 + 近 30 天每日独立报表 + 视频明细拉取
# ==============================================================================
def _fetch_yt_daily_analytics_30d(creds: UserCredentials) -> dict:
  """调用 YouTube Analytics API 拉取近 30 天每天独立产生的观看、点赞、评论"""
  today_dt = datetime.datetime.now(BJ_TZ).date()
  start_dt = today_dt - datetime.timedelta(days=29)
  start_str = start_dt.strftime("%Y-%m-%d")
  end_str = today_dt.strftime("%Y-%m-%d")

  try:
    yt_analytics = build("youtubeAnalytics", "v2", credentials=creds)
    resp = (
        yt_analytics.reports()
        .query(
            ids="channel==MINE",
            startDate=start_str,
            endDate=end_str,
            metrics="views,likes,comments",
            dimensions="day",
            sort="day",
        )
        .execute()
    )
  except Exception as e:
    err_msg = str(e)
    if (
        "403" in err_msg
        or "insufficientPermissions" in err_msg
        or "accessNotConfigured" in err_msg
    ):
      return {
          "error": (
              "尚未开通 YouTube Analytics 每日报表权限：请在 Google Cloud 启用"
              "「YouTube Analytics API」，并在重新生成 YOUTUBE_REFRESH_TOKEN"
              " 时勾选「https://www.googleapis.com/auth/yt-analytics.readonly」权限。"
          )
      }
    return {"error": f"每日报表拉取异常：{err_msg}"}

  raw_rows = resp.get("rows", [])
  api_map = {}
  for row in raw_rows:
    # row 格式: [day, views, likes, comments]
    if len(row) >= 4:
      api_map[str(row[0])] = {
          "当日观看量": int(row[1] or 0),
          "当日点赞数": int(row[2] or 0),
          "当日评论数": int(row[3] or 0),
      }

  # 补全连续 30 天自然日历（当天无数据则如实记为 0，绝不跳日期、不掺杂累计值）
  full_days = pd.date_range(start=start_dt, end=today_dt, freq="D").strftime(
      "%Y-%m-%d"
  )
  records = []
  for d_str in full_days:
    day_stat = api_map.get(
        d_str, {"当日观看量": 0, "当日点赞数": 0, "当日评论数": 0}
    )
    records.append({
        "日期": d_str,
        "当日观看量": day_stat["当日观看量"],
        "当日点赞数": day_stat["当日点赞数"],
        "当日评论数": day_stat["当日评论数"],
    })

  return {"records": records}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_youtube_full_analytics(max_videos: int = 50) -> dict:
  api_kv = load_api_sheet_dict()
  yt_token = api_kv.get("YOUTUBE_TOKEN", "")
  yt_refresh = api_kv.get("YOUTUBE_REFRESH_TOKEN", "")
  yt_client_id = api_kv.get("YOUTUBE_CLIENT_ID", "")
  yt_client_secret = api_kv.get("YOUTUBE_CLIENT_SECRET", "")

  if not yt_refresh or not yt_client_id or not yt_client_secret:
    return {
        "error": (
            "Google 表格 api 页缺少 YOUTUBE_REFRESH_TOKEN / CLIENT_ID /"
            " CLIENT_SECRET"
        )
    }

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

  try:
    ch_resp = (
        youtube.channels()
        .list(part="snippet,statistics,contentDetails", mine=True)
        .execute()
    )
  except Exception as e:
    err_str = str(e)
    if "insufficientPermissions" in err_str or "403" in err_str:
      return {
          "error": (
              "当前 YOUTUBE_REFRESH_TOKEN 缺少频道读取权限（youtube.readonly），"
              "请确认授权时勾选了频道只读权限。"
          )
      }
    return {"error": err_str}

  items = ch_resp.get("items", [])
  if not items:
    return {"error": "未查询到关联的 YouTube 频道"}

  ch_item = items[0]
  ch_title = ch_item.get("snippet", {}).get("title", "我的 YouTube 频道")
  ch_stats = ch_item.get("statistics", {})
  uploads_playlist_id = (
      ch_item.get("contentDetails", {})
      .get("relatedPlaylists", {})
      .get("uploads")
  )

  channel_summary = {
      "title": ch_title,
      "subscribers": int(ch_stats.get("subscriberCount", 0)),
      "total_views": int(ch_stats.get("viewCount", 0)),
      "video_count": int(ch_stats.get("videoCount", 0)),
  }

  # 拉取近 30 天每日独立报表（纯当日数据）
  daily_30d_res = _fetch_yt_daily_analytics_30d(creds)

  # 拉取所有视频基础信息与单条视频明细
  video_ids = []
  next_page_token = None
  while uploads_playlist_id and len(video_ids) < max_videos:
    pl_resp = (
        youtube.playlistItems()
        .list(
            part="contentDetails",
            playlistId=uploads_playlist_id,
            maxResults=min(50, max_videos - len(video_ids)),
            pageToken=next_page_token,
        )
        .execute()
    )
    for pi in pl_resp.get("items", []):
      vid = pi.get("contentDetails", {}).get("videoId")
      if vid:
        video_ids.append(vid)
    next_page_token = pl_resp.get("nextPageToken")
    if not next_page_token:
      break

  video_rows = []
  for i in range(0, len(video_ids), 50):
    batch_ids = video_ids[i : i + 50]
    v_resp = (
        youtube.videos()
        .list(part="snippet,statistics,status", id=",".join(batch_ids))
        .execute()
    )
    for v in v_resp.get("items", []):
      snip = v.get("snippet", {})
      stat = v.get("statistics", {})
      status_obj = v.get("status", {})
      pub_raw = snip.get("publishedAt", "")[:16].replace("T", " ")
      privacy = status_obj.get("privacyStatus", "")
      pub_at = status_obj.get("publishAt", "")
      state_label = (
          f"定时({pub_at[:16].replace('T', ' ')})"
          if (privacy == "private" and pub_at)
          else ("公开" if privacy == "public" else privacy)
      )
      thumb_url = (
          snip.get("thumbnails", {}).get("medium", {}).get("url")
          or snip.get("thumbnails", {}).get("default", {}).get("url", "")
      )
      views = int(stat.get("viewCount", 0))
      likes = int(stat.get("likeCount", 0))
      comments = int(stat.get("commentCount", 0))
      video_rows.append({
          "封面": thumb_url,
          "视频标题": snip.get("title", ""),
          "状态": state_label,
          "发布时间": pub_raw,
          "观看量": views,
          "点赞数": likes,
          "评论数": comments,
          "视频链接": f"https://youtu.be/{v['id']}",
      })

  return {
      "summary": channel_summary,
      "daily_30d": daily_30d_res,
      "videos": video_rows,
  }


# ==============================================================================
# 🅱️ 3. Bilibili 账号总览 & 所有投稿视频明细拉取（含封面防盗链 Base64 处理）
# ==============================================================================
async def _fetch_bili_async(max_videos: int = 50) -> dict:
  api_kv = load_api_sheet_dict()
  sessdata = api_kv.get("BILI_SESSDATA", "")
  bili_jct = api_kv.get("BILI_JCT", "")
  buvid3 = api_kv.get("BILI_BUVID3", "")
  ac_time_value = api_kv.get("BILI_AC_TIME_VALUE", "")

  if not sessdata or not bili_jct:
    return {"error": "Google 表格 api 页未配置 BILI_SESSDATA / BILI_JCT"}

  cred = BiliCredential(
      sessdata=sessdata,
      bili_jct=bili_jct,
      buvid3=buvid3,
      ac_time_value=ac_time_value or None,
  )

  # 按需检测：若临期则顺手刷新并回写 api 表格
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

  self_info = await bili_user.get_self_info(cred)
  uid = self_info.get("mid")
  uname = self_info.get("name", "我的 B站账号")
  fans = self_info.get("follower", 0)

  u_obj = bili_user.User(uid=uid, credential=cred)
  videos_data = await u_obj.get_videos(pn=1, ps=min(50, max_videos))
  vlist = videos_data.get("list", {}).get("vlist", [])

  video_rows = []
  total_play = 0
  total_danmaku = 0
  total_comment = 0

  for item in vlist:
    play_cnt = int(item.get("play", 0) or 0)
    dm_cnt = int(item.get("video_review", 0) or 0)
    cmt_cnt = int(item.get("comment", 0) or 0)
    total_play += play_cnt
    total_danmaku += dm_cnt
    total_comment += cmt_cnt

    created_ts = item.get("created", 0)
    pub_time = (
        datetime.datetime.fromtimestamp(created_ts, tz=BJ_TZ).strftime(
            "%Y-%m-%d %H:%M"
        )
        if created_ts
        else ""
    )

    bvid = item.get("bvid", "")
    pic = item.get("pic", "")
    if pic.startswith("//"):
      pic = "https:" + pic
    # 绕过 B站图床防盗链（Referer 限制），服务端转为 Base64 内嵌显示
    if pic:
      try:
        img_resp = requests.get(
            pic, headers={"User-Agent": "Mozilla/5.0"}, timeout=5
        )
        if img_resp.status_code == 200:
          b64_str = base64.b64encode(img_resp.content).decode("utf-8")
          pic = f"data:image/jpeg;base64,{b64_str}"
      except Exception:
        pass

    video_rows.append({
        "封面": pic,
        "视频标题": item.get("title", ""),
        "BV号": bvid,
        "投稿时间": pub_time,
        "播放量": play_cnt,
        "弹幕数": dm_cnt,
        "评论数": cmt_cnt,
        "视频链接": f"https://www.bilibili.com/video/{bvid}",
    })

  return {
      "summary": {
          "name": uname,
          "uid": uid,
          "fans": fans,
          "video_count": len(video_rows),
          "total_play": total_play,
          "total_danmaku": total_danmaku,
          "total_comment": total_comment,
      },
      "videos": video_rows,
  }


@st.cache_data(ttl=300, show_spinner=False)
def fetch_bilibili_full_analytics(max_videos: int = 50) -> dict:
  return asyncio.run(_fetch_bili_async(max_videos))

# ==============================================================================
# 📈 4. 近 30 天每日累计总数量折线图 & 单个视频独立小表格组件
# ==============================================================================
def render_30d_cumulative_chart(
    videos: list[dict],
    time_key: str,
    view_key: str,
    col_b_key: str,
    col_c_key: str,
    label_view: str,
    label_b: str,
    label_c: str,
):
  """绘制近 30 天（连续每一天）账号每日累计总数量的总体折线图"""
  st.subheader("📈 近 30 天账号每日累计总量趋势")
  if not videos:
    st.info("暂无视频数据，无法生成趋势折线图。")
    return

  df = pd.DataFrame(videos)
  df["发布日期"] = df[time_key].astype(str).str.slice(0, 10)
  valid_df = df[df["发布日期"].str.len() == 10].copy()
  if valid_df.empty:
    st.info("暂无有效日期数据。")
    return

  # 按发布日期汇总当天发布视频的指标
  grouped = valid_df.groupby("发布日期", as_index=False).agg(
      v_sum=(view_key, "sum"),
      b_sum=(col_b_key, "sum"),
      c_sum=(col_c_key, "sum"),
  )

  # 构造最近 30 天连续自然日历（每一天都显示，不跳日期）
  today_bj = datetime.datetime.now(BJ_TZ).date()
  start_day = today_bj - datetime.timedelta(days=29)
  start_str = start_day.strftime("%Y-%m-%d")

  # 30 天之前的历史累计底数
  before_df = grouped[grouped["发布日期"] < start_str]
  base_v = int(before_df["v_sum"].sum()) if not before_df.empty else 0
  base_b = int(before_df["b_sum"].sum()) if not before_df.empty else 0
  base_c = int(before_df["c_sum"].sum()) if not before_df.empty else 0

  full_dates = pd.DataFrame(
      {
          "日期": pd.date_range(start=start_day, end=today_bj, freq="D").strftime(
              "%Y-%m-%d"
          )
      }
  )
  daily_df = (
      full_dates.merge(
          grouped, left_on="日期", right_on="发布日期", how="left"
      )
      .drop(columns=["发布日期"])
      .fillna(0)
  )

  # 计算每天截至当日的累计总数量
  daily_df[label_view] = base_v + daily_df["v_sum"].astype(int).cumsum()
  daily_df[label_b] = base_b + daily_df["b_sum"].astype(int).cumsum()
  daily_df[label_c] = base_c + daily_df["c_sum"].astype(int).cumsum()

  c_chart, c_table = st.columns([1.5, 1])
  with c_chart:
    st.line_chart(
        daily_df.set_index("日期")[[label_view, label_b, label_c]],
        use_container_width=True,
    )
  with c_table:
    st.dataframe(
        daily_df[["日期", label_view, label_b, label_c]].sort_values(
            "日期", ascending=False
        ),
        use_container_width=True,
        hide_index=True,
        height=310,
    )


def render_individual_video_cards(videos: list[dict], platform: str):
  """每个视频独立卡片 + 专属小表格展示单条视频数据"""
  st.subheader(f"🎬 单个视频独立数据明细（共 {len(videos)} 条）")
  for idx, v in enumerate(videos, start=1):
    with st.container(border=True):
      col_cover, col_detail = st.columns([1, 3.2])
      with col_cover:
        if v.get("封面"):
          st.image(v["封面"], use_container_width=True)
        else:
          st.caption("暂无封面")

      with col_detail:
        title_txt = v.get("视频标题", "未命名视频")
        link_url = v.get("视频链接", "")
        if platform == "YouTube":
          meta_line = (
              f"**#{idx} {title_txt}**  ｜  状态：`{v.get('状态', '')}`  ｜ "
              f" 发布时间：`{v.get('发布时间', '')}`  ｜ "
              f" [打开视频]({link_url})"
          )
          mini_df = pd.DataFrame([
              {
                  "观看量 (Views)": f"{v.get('观看量', 0):,}",
                  "点赞数 (Likes)": f"{v.get('点赞数', 0):,}",
                  "评论数 (Comments)": f"{v.get('评论数', 0):,}",
                  "互动率": (
                      f"{((v.get('点赞数', 0) + v.get('评论数', 0)) / max(1, v.get('观看量', 0)) * 100):.2f}%"
                  ),
              }
          ])
        else:
          meta_line = (
              f"**#{idx} {title_txt}**  ｜  BV号：`{v.get('BV号', '')}`  ｜ "
              f" 投稿时间：`{v.get('投稿时间', '')}`  ｜ "
              f" [前往B站]({link_url})"
          )
          mini_df = pd.DataFrame([
              {
                  "播放量 (Views)": f"{v.get('播放量', 0):,}",
                  "弹幕数 (Danmaku)": f"{v.get('弹幕数', 0):,}",
                  "评论数 (Comments)": f"{v.get('评论数', 0):,}",
                  "互动率": (
                      f"{((v.get('弹幕数', 0) + v.get('评论数', 0)) / max(1, v.get('播放量', 0)) * 100):.2f}%"
                  ),
              }
          ])

        st.markdown(meta_line)
        st.dataframe(mini_df, use_container_width=True, hide_index=True)


# ==============================================================================
# 📊 5. 页面渲染：双平台总览 + 每日累计总量折线图 + 单个视频小表格
# ==============================================================================
tab_yt, tab_bili = st.tabs(
    ["📺 YouTube 频道全部数据", "🅱️ Bilibili 账号全部数据"]
)

# -------------------- YouTube 标签页 --------------------
with tab_yt:
  with st.spinner("正在从 api 配置表连接并拉取 YouTube 频道数据..."):
    try:
      yt_data = fetch_youtube_full_analytics(50)
    except Exception as e:
      yt_data = {"error": str(e)}

  if "error" in yt_data:
    st.error(f"YouTube 数据获取失败：{yt_data['error']}")
  else:
    s_yt = yt_data["summary"]
    v_yt = yt_data["videos"]
    total_likes_yt = sum(x["点赞数"] for x in v_yt)
    total_comments_yt = sum(x["评论数"] for x in v_yt)

    st.subheader(f"频道历史总览：{s_yt['title']}")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("历史总观看量", f"{s_yt['total_views']:,}")
    m2.metric("频道订阅数", f"{s_yt['subscribers']:,}")
    m3.metric("已发布视频数", f"{s_yt['video_count']}")
    m4.metric("视频累计总点赞", f"{total_likes_yt:,}")
    m5.metric("视频累计总评论", f"{total_comments_yt:,}")

    st.divider()
    render_30d_cumulative_chart(
        v_yt,
        time_key="发布时间",
        view_key="观看量",
        col_b_key="点赞数",
        col_c_key="评论数",
        label_view="累计总观看",
        label_b="累计总点赞",
        label_c="累计总评论",
    )

    if v_yt:
      st.divider()
      render_individual_video_cards(v_yt, "YouTube")
    else:
      st.info("该频道暂无已发布视频。")

# -------------------- Bilibili 标签页 --------------------
with tab_bili:
  with st.spinner("正在从 api 配置表连接并拉取 Bilibili 账号数据..."):
    try:
      bili_data = fetch_bilibili_full_analytics(50)
    except Exception as e:
      bili_data = {"error": str(e)}

  if "error" in bili_data:
    st.error(f"Bilibili 数据获取失败：{bili_data['error']}")
  else:
    s_b = bili_data["summary"]
    v_b = bili_data["videos"]

    st.subheader(f"UP主账号历史总览：{s_b['name']}（UID: {s_b['uid']}）")
    bm1, bm2, bm3, bm4, bm5 = st.columns(5)
    bm1.metric("投稿累计总播放", f"{s_b['total_play']:,}")
    bm2.metric("粉丝总数", f"{s_b['fans']:,}")
    bm3.metric("已公开稿件数", f"{s_b['video_count']}")
    bm4.metric("累计总弹幕", f"{s_b['total_danmaku']:,}")
    bm5.metric("累计总评论", f"{s_b['total_comment']:,}")

    st.divider()
    render_30d_cumulative_chart(
        v_b,
        time_key="投稿时间",
        view_key="播放量",
        col_b_key="弹幕数",
        col_c_key="评论数",
        label_view="累计总播放",
        label_b="累计总弹幕",
        label_c="累计总评论",
    )

    if v_b:
      st.divider()
      render_individual_video_cards(v_b, "Bilibili")
    else:
      st.info("当前账号下暂无已公开投稿视频。")
