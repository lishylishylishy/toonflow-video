import asyncio
import datetime
import json
import os
from bilibili_api import Credential as BiliCredential
from bilibili_api import user as bili_user
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from googleapiclient.discovery import build
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全平台视频数据中心", page_icon="📊", layout="wide")
st.title("📊 全平台账号与视频数据中心（6/6）")
st.caption(
    "直接拉取 YouTube 频道与 Bilibili 账号下的全部已发布视频、实时播放数据及时间趋势折线图。"
)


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


col_top1, col_top2 = st.columns([4, 1])
with col_top2:
  if st.button(
      "🔄 刷新全平台最新数据", type="primary", use_container_width=True
  ):
    st.cache_data.clear()
    st.rerun()


# ==============================================================================
# 📺 1. YouTube 频道总数据 & 所有视频明细拉取
# ==============================================================================
@st.cache_data(ttl=300, show_spinner=False)
def fetch_youtube_full_analytics(max_videos: int = 50) -> dict:
  if "youtube_token" not in st.secrets:
    return {"error": "未配置 youtube_token"}

  token_info = json.loads(st.secrets["youtube_token"])
  creds = UserCredentials.from_authorized_user_info(token_info)
  if creds.expired and creds.refresh_token:
    creds.refresh(Request())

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
              "当前 youtube_token 仅包含上传权限（youtube.upload），缺少读取权限"
              "（youtube.readonly）。请在本地重新运行授权脚本勾选读取权限并更新"
              " Secrets。"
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
      pub_iso = snip.get("publishedAt", "")
      pub_raw = pub_iso[:16].replace("T", " ")
      privacy = status_obj.get("privacyStatus", "")
      pub_at = status_obj.get("publishAt", "")
      state_label = (
          f"定时({pub_at[:16].replace('T', ' ')})"
          if (privacy == "private" and pub_at)
          else privacy
      )
      video_rows.append({
          "封面": snip.get("thumbnails", {}).get("default", {}).get("url", ""),
          "视频标题": snip.get("title", ""),
          "状态": state_label,
          "发布时间": pub_raw,
          "观看量": int(stat.get("viewCount", 0)),
          "点赞数": int(stat.get("likeCount", 0)),
          "评论数": int(stat.get("commentCount", 0)),
          "视频链接": f"https://youtu.be/{v['id']}",
      })

  return {"summary": channel_summary, "videos": video_rows}


# ==============================================================================
# 🅱️ 2. Bilibili 账号总数据 & 所有投稿视频明细拉取
# ==============================================================================
async def _fetch_bili_async(max_videos: int = 50) -> dict:
  sessdata = get_config(["BILI_SESSDATA"])
  bili_jct = get_config(["BILI_JCT"])
  buvid3 = get_config(["BILI_BUVID3"])
  if not sessdata or not bili_jct:
    return {"error": "未配置 BILI_SESSDATA / BILI_JCT"}

  cred = BiliCredential(sessdata=sessdata, bili_jct=bili_jct, buvid3=buvid3)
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
        datetime.datetime.fromtimestamp(
            created_ts, tz=datetime.timezone(datetime.timedelta(hours=8))
        ).strftime("%Y-%m-%d %H:%M")
        if created_ts
        else ""
    )
    bvid = item.get("bvid", "")
    pic = item.get("pic", "")
    if pic.startswith("//"):
      pic = "https:" + pic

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
# 📈 3. 辅助函数：绘制随时间变化的线性折线图
# ==============================================================================
def render_timeline_line_charts(df: pd.DataFrame, time_col: str, metric_col: str):
  chart_df = df[[time_col, "视频标题", metric_col]].copy()
  chart_df = chart_df[chart_df[time_col] != ""].sort_values(by=time_col, ascending=True)
  if chart_df.empty:
    return

  # 若同一分钟内有多条视频，构造带时间标签的横坐标
  chart_df["时间节点"] = pd.to_datetime(chart_df[time_col])
  chart_df["累计总播放"] = chart_df[metric_col].cumsum()

  c_left, c_right = st.columns(2)
  with c_left:
    st.markdown(f"**📈 各期视频{metric_col}走势（按发布时间）**")
    st.line_chart(
        chart_df.set_index("时间节点")[[metric_col]],
        use_container_width=True,
    )
  with c_right:
    st.markdown(f"**📊 账号累计{metric_col}增长曲线**")
    st.line_chart(
        chart_df.set_index("时间节点")[["累计总播放"]],
        use_container_width=True,
    )


# ==============================================================================
# 📊 4. 页面渲染：双平台总览指标 + 时间折线图 + 详细数据表
# ==============================================================================
tab_yt, tab_bili = st.tabs(
    ["📺 YouTube 频道全部数据", "🅱️ Bilibili 账号全部数据"]
)

# -------------------- YouTube 标签页 --------------------
with tab_yt:
  with st.spinner("正在拉取 YouTube 频道及所有视频数据..."):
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

    st.subheader(f"频道总览：{s_yt['title']}")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("频道总观看量", f"{s_yt['total_views']:,}")
    m2.metric("频道订阅数", f"{s_yt['subscribers']:,}")
    m3.metric("已发布视频数", f"{s_yt['video_count']}")
    m4.metric("近期视频总点赞", f"{total_likes_yt:,}")
    m5.metric("近期视频总评论", f"{total_comments_yt:,}")

    if v_yt:
      df_yt = pd.DataFrame(v_yt)
      st.divider()
      render_timeline_line_charts(df_yt, "发布时间", "观看量")

      st.divider()
      st.subheader("所有视频数据明细")
      st.dataframe(
          df_yt,
          use_container_width=True,
          hide_index=True,
          column_config={
              "封面": st.column_config.ImageColumn("封面", width="small"),
              "视频链接": st.column_config.LinkColumn(
                  "视频链接", display_text="打开观看"
              ),
              "观看量": st.column_config.NumberColumn("观看量", format="%d"),
              "点赞数": st.column_config.NumberColumn("点赞数", format="%d"),
              "评论数": st.column_config.NumberColumn("评论数", format="%d"),
          },
      )
    else:
      st.info("该频道暂无已发布视频。")

# -------------------- Bilibili 标签页 --------------------
with tab_bili:
  with st.spinner("正在拉取 Bilibili 账号及所有投稿数据..."):
    try:
      bili_data = fetch_bilibili_full_analytics(50)
    except Exception as e:
      bili_data = {"error": str(e)}

  if "error" in bili_data:
    st.error(f"Bilibili 数据获取失败：{bili_data['error']}")
  else:
    s_b = bili_data["summary"]
    v_b = bili_data["videos"]

    st.subheader(f"UP主账号：{s_b['name']}（UID: {s_b['uid']}）")
    bm1, bm2, bm3, bm4, bm5 = st.columns(5)
    bm1.metric("投稿总播放量", f"{s_b['total_play']:,}")
    bm2.metric("粉丝总数", f"{s_b['fans']:,}")
    bm3.metric("已公开稿件数", f"{s_b['video_count']}")
    bm4.metric("总弹幕数", f"{s_b['total_danmaku']:,}")
    bm5.metric("总评论数", f"{s_b['total_comment']:,}")

    if v_b:
      df_bili = pd.DataFrame(v_b)
      st.divider()
      render_timeline_line_charts(df_bili, "投稿时间", "播放量")

      st.divider()
      st.subheader("所有投稿视频明细")
      st.dataframe(
          df_bili,
          use_container_width=True,
          hide_index=True,
          column_config={
              "封面": st.column_config.ImageColumn("封面", width="small"),
              "视频链接": st.column_config.LinkColumn(
                  "视频链接", display_text="前往B站"
              ),
              "播放量": st.column_config.NumberColumn("播放量", format="%d"),
              "弹幕数": st.column_config.NumberColumn("弹幕数", format="%d"),
              "评论数": st.column_config.NumberColumn("评论数", format="%d"),
          },
      )
    else:
      st.info(
          "当前账号下暂无已公开投稿视频（注：正在审核中或未到定时发布时间的稿件需审核通过公开后才会出现在列表中）。"
      )
