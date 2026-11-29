# -*- coding: utf-8 -*-
"""
찬결 큐브 고정 도우미 (내 PC에서 실행)
- 댓글은 GitHub Actions가 자동으로 달아 줌
- 이 프로그램은 PC가 켜져 있을 때, 봇이 단 댓글 중 아직 고정 안 된 것을 찾아서 고정해 줌
  (PC를 며칠 꺼 놨어도 켜면 밀린 것까지 한꺼번에 처리)

  python pin_helper.py --token   # 처음 한 번: GitHub에 넣을 토큰 만들기
  python pin_helper.py --login   # 처음 한 번: 고정용 브라우저에 유튜브 로그인
  python pin_helper.py           # 실행(10분마다 확인)
  python pin_helper.py --once    # 한 번만 확인
"""
import argparse
import datetime
import json
import re
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
SECRET_FILE = BASE / "client_secret.json"
TOKEN_FILE = BASE / "token.json"
STATE_FILE = BASE / "pin_state.json"
LOG_FILE = BASE / "log.txt"
BROWSER_PROFILE = BASE / "browser_profile"
REPO_CONFIG = BASE.parent / "config.json"   # 봇이 다는 댓글 내용(저장소 루트)
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]
INTERVAL_MIN = 10
MAX_PIN_TRIES = 3
GIVE_UP_DAYS = 7   # 이만큼 지나도 봇 댓글이 없는 영상은 더 안 봄


def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(s):
    STATE_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def keyify(text):
    """이모지·기호·공백 빼고 글자만 남겨서 비교용으로"""
    return re.sub(r"[^\w]", "", text or "")


# ---------------------------------------------------------------- 구글 로그인
def get_creds(force_new=False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    if TOKEN_FILE.exists() and not force_new:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
    if not creds or not creds.valid:
        if not SECRET_FILE.exists():
            sys.exit("pc 폴더에 client_secret.json 이 없어요. README 1단계를 확인하세요.")
        flow = InstalledAppFlow.from_client_secrets_file(str(SECRET_FILE), SCOPES)
        print("브라우저가 열리면 '찬결 큐브' 채널 계정으로 로그인하고 허용을 눌러 주세요.")
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


def make_token():
    creds = get_creds(force_new=True)
    if not creds.refresh_token:
        sys.exit("refresh_token 이 안 나왔어요. token.json 지우고 다시 해 보세요.")
    out = BASE / "GitHub에_넣을_토큰.txt"
    out.write_text(creds.to_json(), encoding="utf-8")
    print("\n✅ 완료! 'GitHub에_넣을_토큰.txt' 파일 내용 전체를 복사해서")
    print("   GitHub 저장소 → Settings → Secrets and variables → Actions → New repository secret")
    print("   이름: YT_TOKEN_JSON  /  값: 복사한 내용  으로 저장하세요.")
    print("   ⚠️ 저장한 뒤에는 이 txt 파일을 지워 주세요. (남한테 보여 주면 안 됨)")


def get_youtube():
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=get_creds(), cache_discovery=False)


# ---------------------------------------------------------------- 브라우저(고정)
def open_browser(p, headless):
    kwargs = dict(
        user_data_dir=str(BROWSER_PROFILE),
        headless=headless,
        locale="ko-KR",
        viewport={"width": 1280, "height": 900},
        ignore_default_args=["--enable-automation"],
        args=["--disable-blink-features=AutomationControlled"],
    )
    try:
        return p.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:
        return p.chromium.launch_persistent_context(**kwargs)


def browser_login():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = open_browser(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com/")
        print("\n열린 창에서 '찬결 큐브' 채널 계정으로 로그인하세요.")
        print("유튜브 오른쪽 위에 채널 프사가 보이면, 이 검은 창으로 돌아와 Enter 를 누르세요.")
        input()
        ctx.close()
    log("고정용 브라우저 로그인 저장 완료.")


def _open_comments(page):
    if "/shorts/" in page.url:
        for sel in ["#comments-button button", "#comments-button", "button[aria-label*='댓글']"]:
            b = page.locator(sel).first
            if b.count():
                try:
                    b.click(timeout=3000)
                    break
                except Exception:
                    pass
        page.wait_for_timeout(3000)
        return
    for _ in range(10):
        if page.locator("ytd-comment-thread-renderer").count():
            break
        page.mouse.wheel(0, 900)
        page.wait_for_timeout(900)
    page.wait_for_timeout(1500)


def pin_in_browser(video_id, comment_text, headless=True):
    """브라우저로 해당 댓글을 찾아 고정. 성공 True"""
    from playwright.sync_api import sync_playwright

    first_line = next((l for l in comment_text.splitlines() if l.strip()), comment_text)
    key = keyify(first_line)[:15]

    with sync_playwright() as p:
        ctx = open_browser(p, headless=headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for attempt in range(3):
                page.goto(f"https://www.youtube.com/watch?v={video_id}&hl=ko", wait_until="domcontentloaded")
                page.wait_for_timeout(5000)
                _open_comments(page)

                target = None
                threads = page.locator("ytd-comment-thread-renderer")
                for i in range(min(threads.count(), 40)):
                    t = threads.nth(i)
                    try:
                        txt = t.locator("#content-text").first.inner_text(timeout=2000)
                    except Exception:
                        continue
                    if key and key in keyify(txt):
                        target = t
                        break
                if target is None:
                    page.wait_for_timeout(5000)
                    continue

                badge = target.locator("ytd-pinned-comment-badge-renderer")
                if badge.count() and badge.first.is_visible():
                    return True

                target.scroll_into_view_if_needed()
                target.hover()
                page.wait_for_timeout(500)
                target.locator("#action-menu button, #action-menu yt-icon-button").first.click(timeout=5000)
                page.wait_for_timeout(1000)
                item = page.locator(
                    "ytd-menu-popup-renderer ytd-menu-service-item-renderer, "
                    "ytd-menu-popup-renderer tp-yt-paper-item"
                ).filter(has_text=re.compile(r"^\s*(고정|Pin)\s*$"))
                if not item.count():
                    log("  메뉴에 '고정'이 없어요 → login.bat 으로 채널 계정 로그인을 다시 해 주세요.")
                    return False
                item.first.click(timeout=5000)
                page.wait_for_timeout(1000)
                confirm = page.locator("yt-confirm-dialog-renderer #confirm-button, #confirm-button").first
                if confirm.count():
                    confirm.click(timeout=5000)
                page.wait_for_timeout(2500)
                return True
            return False
        finally:
            ctx.close()


# ---------------------------------------------------------------- 메인
def bot_key():
    try:
        text = json.loads(REPO_CONFIG.read_text(encoding="utf-8")).get("comment_text", "")
    except Exception:
        return ""
    first = next((l for l in text.splitlines() if l.strip()), text)
    return keyify(first)[:15]


def find_bot_comment(yt, channel_id, video_id):
    """영상에서 봇이 단 댓글(내 채널 댓글 중 config 문구와 같은 것) 텍스트. 없으면 None"""
    res = yt.commentThreads().list(
        part="snippet", videoId=video_id, maxResults=100, order="time", textFormat="plainText"
    ).execute()
    mine = [
        it["snippet"]["topLevelComment"]["snippet"]
        for it in res.get("items", [])
        if it["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value") == channel_id
    ]
    if not mine:
        return None
    key = bot_key()
    if key:
        mine = [m for m in mine if key in keyify(m.get("textOriginal") or m.get("textDisplay"))]
        if not mine:
            return None
    mine.sort(key=lambda m: m.get("publishedAt", ""))   # 가장 먼저 단 것 = 봇 댓글
    return mine[0].get("textOriginal") or mine[0].get("textDisplay")


def check_once(yt, channel_id, uploads, state):
    done = state.setdefault("done", {})
    tries = state.setdefault("tries", {})
    res = yt.playlistItems().list(part="snippet,contentDetails", playlistId=uploads, maxResults=10).execute()
    now = datetime.datetime.now(datetime.timezone.utc)
    if "since" not in state:
        # 처음 실행: 지금 있는 영상은 건드리지 않음 (내가 직접 단 옛 댓글을 고정하지 않도록)
        for it in res.get("items", []):
            done.setdefault(it["contentDetails"]["videoId"], "기존 영상")
        state["since"] = now.isoformat()
        save_state(state)
        log("처음 실행: 기존 영상은 건너뛰고, 앞으로 올라오는 영상만 고정해요.")
        return

    for it in res.get("items", []):
        vid = it["contentDetails"]["videoId"]
        title = it["snippet"].get("title", "")
        if vid in done:
            continue
        try:
            text = find_bot_comment(yt, channel_id, vid)
        except Exception as e:
            if "commentsDisabled" in str(e) or "403" in str(e):
                done[vid] = "댓글 불가"
                save_state(state)
            continue

        if not text:
            published = it["contentDetails"].get("videoPublishedAt") or it["snippet"].get("publishedAt")
            try:
                age = now - datetime.datetime.fromisoformat(published.replace("Z", "+00:00"))
                if age.days >= GIVE_UP_DAYS:
                    done[vid] = "봇 댓글 없음"
                    save_state(state)
            except Exception:
                pass
            continue

        log(f"고정 시도: {title}")
        try:
            ok = pin_in_browser(vid, text)
        except Exception as e:
            log(f"  오류: {e}")
            ok = False
        if ok:
            done[vid] = "고정 완료"
            log("  📌 고정 완료!")
        else:
            tries[vid] = tries.get(vid, 0) + 1
            if tries[vid] >= MAX_PIN_TRIES:
                done[vid] = "고정 실패"
                log(f"  {MAX_PIN_TRIES}번 실패 → 직접 고정해 주세요: https://www.youtube.com/watch?v={vid}")
        save_state(state)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", action="store_true")
    ap.add_argument("--login", action="store_true")
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    if args.token:
        make_token()
        return
    if args.login:
        browser_login()
        return

    yt = get_youtube()
    ch = yt.channels().list(part="contentDetails,snippet", mine=True).execute()["items"][0]
    channel_id = ch["id"]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    log(f"고정 도우미 시작 — 채널: {ch['snippet']['title']}")
    state = load_state()

    while True:
        try:
            check_once(yt, channel_id, uploads, state)
        except Exception as e:
            log(f"확인 중 오류: {e}")
        if args.once:
            break
        time.sleep(INTERVAL_MIN * 60)


if __name__ == "__main__":
    main()
