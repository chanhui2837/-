# -*- coding: utf-8 -*-
"""
찬결 큐브 자동 댓글 봇 (GitHub Actions에서 실행)
- 새 영상이 '공개'되면 config.json 의 댓글을 자동으로 단다
- 고정은 PC의 pc/pin_helper.py 가 켜져 있을 때 처리
"""
import datetime
import json
import os
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "state.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


def log(msg):
    print(f"[{datetime.datetime.utcnow() + datetime.timedelta(hours=9):%Y-%m-%d %H:%M:%S} KST] {msg}", flush=True)


def load_json(path, default):
    if path.exists() and path.read_text(encoding="utf-8").strip():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_youtube():
    raw = os.environ.get("YT_TOKEN_JSON", "").strip()
    if not raw:
        sys.exit("YT_TOKEN_JSON 시크릿이 비어 있어요. README 3단계를 확인하세요.")
    creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
    try:
        creds.refresh(Request())
    except Exception as e:
        sys.exit(f"구글 로그인 갱신 실패 → PC에서 토큰을 다시 만들어 YT_TOKEN_JSON 을 바꿔 주세요. ({e})")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def http_reason(err):
    try:
        return json.loads(err.content.decode("utf-8"))["error"]["errors"][0].get("reason", "")
    except Exception:
        return ""


def main():
    comment_text = load_json(CONFIG_FILE, {}).get("comment_text", "").strip()
    if not comment_text:
        sys.exit("config.json 의 comment_text 가 비어 있어요.")

    yt = get_youtube()
    ch = yt.channels().list(part="contentDetails,snippet", mine=True).execute()["items"][0]
    channel_id = ch["id"]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    log(f"채널: {ch['snippet']['title']}")

    state = load_json(STATE_FILE, {})
    videos = state.setdefault("videos", {})

    first_run = not state.get("initialized")
    res = yt.playlistItems().list(
        part="snippet,contentDetails", playlistId=uploads, maxResults=50 if first_run else 10
    ).execute()
    items = [(it["contentDetails"]["videoId"], it["snippet"].get("title", "")) for it in res.get("items", [])]

    if first_run:
        for vid, title in items:
            videos.setdefault(vid, {"title": title, "skip": "기존 영상"})
        state["initialized"] = True
        save_json(STATE_FILE, state)
        log(f"처음 실행: 기존 영상 {len(items)}개는 건너뛰고, 이제부터 올라오는 영상만 처리해요.")
        return

    pending = [(v, t) for v, t in items if v not in videos]
    if not pending:
        log("새 영상 없음")
        return

    ids = ",".join(v for v, _ in pending)
    status = {
        it["id"]: it["status"].get("privacyStatus")
        for it in yt.videos().list(part="status", id=ids).execute().get("items", [])
    }

    for vid, title in pending:
        if status.get(vid) != "public":
            log(f"아직 공개 전(비공개/예약): {title}")
            continue
        try:
            res = yt.commentThreads().insert(
                part="snippet",
                body={"snippet": {
                    "channelId": channel_id,
                    "videoId": vid,
                    "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                }},
            ).execute()
            videos[vid] = {"title": title, "comment_id": res["id"],
                           "commented_at": datetime.datetime.utcnow().isoformat() + "Z"}
            log(f"💬 댓글 작성 완료: {title} (https://youtu.be/{vid})")
        except HttpError as e:
            reason = http_reason(e)
            if reason in ("commentsDisabled", "forbidden"):
                videos[vid] = {"title": title, "skip": f"댓글 불가({reason})"}
                log(f"댓글이 꺼진 영상이라 건너뜀(아동용 설정 등): {title}")
            else:
                log(f"댓글 작성 실패, 다음 실행 때 다시 시도: {title} / {e}")
        save_json(STATE_FILE, state)


if __name__ == "__main__":
    main()
