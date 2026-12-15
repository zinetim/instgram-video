import os
import re
import shutil
import tempfile
from urllib.parse import urlparse, parse_qs, unquote, quote
from http.cookiejar import MozillaCookieJar
import yt_dlp
import requests
import imageio_ffmpeg
from flask import Flask, render_template, request, after_this_request, send_file

app = Flask(__name__)

SYSTEM_FFMPEG = shutil.which("ffmpeg")
FFMPEG_PATH = SYSTEM_FFMPEG or imageio_ffmpeg.get_ffmpeg_exe()
IG_PATTERN = re.compile(r"/(p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def is_instagram_url(url: str) -> bool:
    return "instagram.com" in url and bool(IG_PATTERN.search(url))


def extract_clean_ig_url(raw_url: str):
    if not raw_url:
        return None
    decoded = unquote(raw_url).replace("\\/", "/")
    match = IG_PATTERN.search(decoded)
    if match:
        kind, shortcode = match.group(1), match.group(2)
        if kind == "reels":
            kind = "reel"
        return f"https://www.instagram.com/{kind}/{shortcode}/"
    return None


def get_cookie_file():
    cookie_content = os.environ.get("IG_COOKIES", "").strip()
    if not cookie_content:
        return None
    fd, path = tempfile.mkstemp(suffix=".txt", prefix="ig_cookies_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(cookie_content)
    return path


def resolve_share_url(url: str, cookie_file=None):
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    if cookie_file and os.path.exists(cookie_file):
        try:
            jar = MozillaCookieJar(cookie_file)
            jar.load(ignore_discard=True, ignore_expires=True)
            session.cookies.update(jar)
        except Exception:
            pass
    try:
        resp = session.get(url, allow_redirects=True, timeout=12)
        for r in resp.history + [resp]:
            clean = extract_clean_ig_url(r.url)
            if clean:
                return clean
            parsed = urlparse(r.url)
            qs = parse_qs(parsed.query)
            if "next" in qs:
                clean = extract_clean_ig_url(qs["next"][0])
                if clean:
                    return clean
            loc = r.headers.get("Location", "")
            clean = extract_clean_ig_url(loc)
            if clean:
                return clean
        html_patterns = [
            r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"',
            r'<meta[^>]+property="og:url"[^>]+content="([^"]+)"',
            r'"canonical_url"\s*:\s*"([^"]+)"',
            r'instagram\.com/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)',
        ]
        for pattern in html_patterns:
            match = re.search(pattern, resp.text)
            if match:
                found = match.group(1)
                if not found.startswith("http"):
                    return f"https://www.instagram.com/reel/{found}/"
                clean = extract_clean_ig_url(found)
                if clean:
                    return clean
        return None
    except Exception:
        return None


def get_ffmpeg_dir(temp_dir: str) -> str:
    if SYSTEM_FFMPEG:
        return os.path.dirname(SYSTEM_FFMPEG)
    target = os.path.join(temp_dir, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not os.path.exists(target):
        try:
            os.symlink(FFMPEG_PATH, target)
        except OSError:
            shutil.copy2(FFMPEG_PATH, target)
    return temp_dir


def get_preview_info(url: str, cookie_file):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None, None
            thumbnail = info.get("thumbnail")
            if info.get("formats") or info.get("url"):
                return f"/download?url={quote(url)}&preview=1", thumbnail
            return None, None
    except Exception:
        return None, None


@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    video_url = None
    thumbnail = None
    submitted_url = ""
    if request.method == "POST":
        submitted_url = request.form.get("url", "").strip()
        cookie_file = get_cookie_file()
        try:
            if "instagram.com/share" in submitted_url or "/share/" in submitted_url:
                resolved = resolve_share_url(submitted_url, cookie_file)
                if not resolved:
                    error = (
                        "Paylaşma linki açıla bilmədi. Zəhmət olmasa Instagram-da videonu açıb "
                        "linki yenidən kopyalayın."
                    )
                else:
                    submitted_url = resolved
            if not error:
                if not submitted_url or not is_instagram_url(submitted_url):
                    error = "Zəhmət olmasa etibarlı Instagram Reels və ya Post linki daxil edin."
                else:
                    video_url, thumbnail = get_preview_info(submitted_url, cookie_file)
                    if not video_url:
                        error = "Video tapılmadı. Hesab gizli ola bilər və ya Instagram giriş tələb edir."
        finally:
            if cookie_file and os.path.exists(cookie_file):
                os.remove(cookie_file)
    return render_template(
        "index.html",
        error=error,
        video_url=video_url,
        thumbnail=thumbnail,
        submitted_url=submitted_url,
    )


@app.route("/download")
def download_video():
    ig_url = request.args.get("url", "").strip()
    is_preview = request.args.get("preview") == "1"
    cookie_file = get_cookie_file()
    temp_dir = tempfile.mkdtemp(prefix="ig_dl_")
    output_template = os.path.join(temp_dir, "video.%(ext)s")

    def cleanup_dir():
        try:
            for f in os.listdir(temp_dir):
                os.remove(os.path.join(temp_dir, f))
            os.rmdir(temp_dir)
        except Exception:
            pass

    try:
        if "instagram.com/share" in ig_url or "/share/" in ig_url:
            resolved = resolve_share_url(ig_url, cookie_file)
            if not resolved:
                cleanup_dir()
                return "Paylaşma linki etibarsızdır.", 400
            ig_url = resolved

        if not ig_url or not is_instagram_url(ig_url):
            cleanup_dir()
            return "Keçərsiz link.", 400

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "outtmpl": output_template,
            "ffmpeg_location": get_ffmpeg_dir(temp_dir),
            "format": "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/b",
            "merge_output_format": "mp4",
            "retries": 3,
            "fragment_retries": 3,
        }
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(ig_url, download=True)
            video_file = ydl.prepare_filename(info)
            if not os.path.exists(video_file):
                base, _ = os.path.splitext(video_file)
                for ext in (".mp4", ".mkv", ".webm"):
                    if os.path.exists(base + ext):
                        video_file = base + ext
                        break

        if not os.path.exists(video_file):
            cleanup_dir()
            return "Video hazırlana bilmədi.", 502

        @after_this_request
        def cleanup(response):
            cleanup_dir()
            return response

        return send_file(
            video_file,
            as_attachment=not is_preview,
            download_name="instagram_video.mp4",
            mimetype="video/mp4",
            conditional=True,
        )

    except Exception:
        app.logger.exception("Download error")
        cleanup_dir()
        return "Fayl endirilərkən xəta baş verdi.", 502
    finally:
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
