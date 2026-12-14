import argparse
import base64
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from render_engine import GH_JOB_BRANCH, render_full_video


def _gh_api_bytes(url: str, token: str, method: str = "GET", payload: dict | None = None) -> bytes:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Toonflow-Actions-Renderer",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _download_repo_file(repo: str, branch: str, path: str, token: str) -> bytes:
    api_url = f"https://api.github.com/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(branch)}"
    meta = json.loads(_gh_api_bytes(api_url, token).decode("utf-8"))
    if meta.get("encoding") == "base64" and meta.get("content"):
        return base64.b64decode(meta["content"])
    sha = meta.get("sha")
    if not sha:
        raise RuntimeError(f"无法获取文件 SHA：{path}")
    blob_url = f"https://api.github.com/repos/{repo}/git/blobs/{sha}"
    blob = json.loads(_gh_api_bytes(blob_url, token).decode("utf-8"))
    return base64.b64decode(blob["content"])


def _cleanup_job_folder(repo: str, branch: str, job_prefix: str, token: str):
    """渲染完成后清理 render-jobs 分支下的临时素材目录，防止仓库体积膨胀。"""
    try:
        ref_url = f"https://api.github.com/repos/{repo}/git/ref/heads/{urllib.parse.quote(branch)}"
        ref_data = json.loads(_gh_api_bytes(ref_url, token).decode("utf-8"))
        latest_commit_sha = ref_data["object"]["sha"]

        commit_url = f"https://api.github.com/repos/{repo}/git/commits/{latest_commit_sha}"
        commit_data = json.loads(_gh_api_bytes(commit_url, token).decode("utf-8"))
        base_tree_sha = commit_data["tree"]["sha"]

        tree_url = f"https://api.github.com/repos/{repo}/git/trees/{base_tree_sha}?recursive=1"
        tree_data = json.loads(_gh_api_bytes(tree_url, token).decode("utf-8"))
        delete_entries = [
            {"path": item["path"], "mode": item["mode"], "type": "blob", "sha": None}
            for item in tree_data.get("tree", [])
            if item.get("type") == "blob" and item.get("path", "").startswith(job_prefix)
        ]
        if not delete_entries:
            return

        new_tree_url = f"https://api.github.com/repos/{repo}/git/trees"
        new_tree = json.loads(_gh_api_bytes(new_tree_url, token, "POST", {
            "base_tree": base_tree_sha,
            "tree": delete_entries,
        }).decode("utf-8"))

        new_commit_url = f"https://api.github.com/repos/{repo}/git/commits"
        new_commit = json.loads(_gh_api_bytes(new_commit_url, token, "POST", {
            "message": f"Clean up finished render job {job_prefix}",
            "tree": new_tree["sha"],
            "parents": [latest_commit_sha],
        }).decode("utf-8"))

        _gh_api_bytes(ref_url, token, "PATCH", {"sha": new_commit["sha"], "force": True})
        print(f"🧹 已清理云端临时任务目录：{job_prefix}", flush=True)
    except Exception as e:
        print(f"⚠️ 清理临时任务目录跳过（不影响成片）：{e}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Toonflow GitHub Actions Headless Renderer")
    parser.add_argument("--job-id", required=True, help="Render job ID")
    parser.add_argument("--output", default="final_rendered.mp4", help="Output MP4 path")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        raise RuntimeError("缺少 GITHUB_TOKEN 或 GITHUB_REPOSITORY 环境变量。")

    job_prefix = f"jobs/{args.job_id}/"
    manifest_path = f"{job_prefix}manifest.json"
    print(f"📥 正在从 {repo}@{GH_JOB_BRANCH} 拉取任务配置：{manifest_path}", flush=True)
    manifest = json.loads(_download_repo_file(repo, GH_JOB_BRANCH, manifest_path, token).decode("utf-8"))

    blob_cache: dict[str, bytes] = {}

    def _fetch_blob(rel_path: str | None) -> bytes | None:
        if not rel_path:
            return None
        if rel_path not in blob_cache:
            full_path = f"{job_prefix}{rel_path}"
            print(f"  ⬇️ 下载素材文件：{rel_path}", flush=True)
            blob_cache[rel_path] = _download_repo_file(repo, GH_JOB_BRANCH, full_path, token)
        return blob_cache[rel_path]

    scenes = manifest["scenes"]
    for sc in scenes:
        sc["raw_bg_bytes"] = _fetch_blob(sc.pop("raw_bg_file", None))
        sc["px_video_bytes"] = _fetch_blob(sc.pop("px_video_file", None))
        sc["bg_motion_bytes"] = _fetch_blob(sc.pop("bg_motion_file", None))
        sc["frame_video_bytes"] = _fetch_blob(sc.pop("frame_video_file", None))
        sc["voice_bytes"] = _fetch_blob(sc.pop("voice_file", None))
        sc["voice_source_bytes"] = _fetch_blob(sc.pop("voice_source_file", None))
        sc["sfx_bytes"] = _fetch_blob(sc.pop("sfx_file", None))

    bgm_bytes = _fetch_blob(manifest.get("bgm_file"))
    target_size = (int(manifest["width"]), int(manifest["height"]))

    print(f"🚀 开始渲染全片：共 {len(scenes)} 镜，分辨率 {target_size[0]}x{target_size[1]}...", flush=True)
    out_mp4, final_dur, _ = render_full_video(
        scenes=scenes,
        size=target_size,
        enable_ken_burns=bool(manifest.get("enable_ken_burns", False)),
        enable_subtitles=bool(manifest.get("enable_subtitles", True)),
        sfx_volume=float(manifest.get("sfx_volume", 0.4)),
        bgm_bytes=bgm_bytes,
        bgm_volume=float(manifest.get("bgm_volume", 0.5)),
        progress_bar=None,
        status_box=None,
        make_preview=False,
    )

    os.replace(out_mp4, args.output)
    meta_out = {
        "job_id": args.job_id,
        "duration": final_dur,
        "width": target_size[0],
        "height": target_size[1],
        "scene_count": len(scenes),
    }
    with open("render_result.json", "w", encoding="utf-8") as f:
        json.dump(meta_out, f, ensure_ascii=False, indent=2)

    print(f"✅ 渲染完成！成片路径：{args.output}，总时长：{final_dur:.2f}s", flush=True)
    _cleanup_job_folder(repo, GH_JOB_BRANCH, job_prefix, token)


if __name__ == "__main__":
    main()
