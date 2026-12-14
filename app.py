import os
import re
import tempfile
import yt_dlp
from flask import Flask, render_template, request, Response, stream_with_context

app = Flask(__name__)

# Instagram video linklərini tanımaq üçün regex
IG_PATTERN = re.compile(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def is_instagram_url(url: str) -> bool:
    return "instagram.com" in url and bool(IG_PATTERN.search(url))


def get_cookie_file() -> str | None:
    """
    Render Environment-də IG_COOKIES adlı mühit dəyişəni varsa,
    onu müvəqqəti cookie faylına yazır və yolunu qaytarır.
    Format: Netscape cookie formatı (brauzerdən export edilmiş cookies.txt).
    """
    cookie_content = os.environ.get("IG_COOKIES", "").strip()
    if not cookie_content:
        return None

    fd, path = tempfile.mkstemp(suffix=".txt", prefix="ig_cookies_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(cookie_content)
    return path


def download_video_direct(url: str, cookie_file: str | None) -> tuple[str | None, str | None]:
    """
    yt-dlp ilə birbaşa video URL-i və thumbnail URL-i çıxarır.
    Fayl diskə yazılmır, yalnız metadata çıxarılır.
    """
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,          # Yalnız məlumat çıxar, faylı yükləmə
        "format": "best[ext=mp4]/best", # Ən yaxşı mp4 və ya ən yaxşı mövcud
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None, None

            # Ən yaxşı formatı seç
            formats = info.get("formats") or []
            video_url = None
            thumbnail = info.get("thumbnail")

            # Əvvəlcə mp4 formatlı ən yaxşı keyfiyyəti axtar
            mp4_formats = [f for f in formats if f.get("ext") == "mp4" and f.get("url")]
            if mp4_formats:
                # Ən yüksək bitrate/quality olanı seç
                best = max(mp4_formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                video_url = best["url"]
            else:
                # mp4 yoxdursa, ən yaxşı birbaşa URL-i götür
                for f in formats:
                    if f.get("url"):
                        video_url = f["url"]
                        break

            return video_url, thumbnail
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

        if not submitted_url or not is_instagram_url(submitted_url):
            error = "Zəhmət olmasa etibarlı Instagram Reels və ya Post linki daxil edin."
        else:
            cookie_file = get_cookie_file()
            try:
                video_url, thumbnail = download_video_direct(submitted_url, cookie_file)
            finally:
                if cookie_file and os.path.exists(cookie_file):
                    os.remove(cookie_file)

            if not video_url:
                error = (
                    "Video tapılmadı. Bu, adətən Instagram-ın giriş tələb etməsi ilə əlaqədardır. "
                    "Zəhmət olmasa sayt administratorindən IG_COOKIES konfiqurasiyasını yoxlamasını xahiş edin."
                )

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
    if not ig_url or not is_instagram_url(ig_url):
        return "Keçərsiz link.", 400

    cookie_file = get_cookie_file()
    try:
        # Hər dəfə yenidən çıxar, CDN linkinin ən son olmasını təmin et
        video_url, _ = download_video_direct(ig_url, cookie_file)
    finally:
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)

    if not video_url:
        return "Video linki əldə edilə bilmədi.", 502

    try:
        upstream = requests.get(
            video_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://www.instagram.com/",  # Əlavə Referer
            },
            stream=True,
            timeout=30,
        )
        upstream.raise_for_status()

        headers = {
            "Content-Disposition": 'attachment; filename="instagram_video.mp4"',
            "Content-Type": upstream.headers.get("Content-Type", "video/mp4"),
        }
        if "Content-Length" in upstream.headers:
            headers["Content-Length"] = upstream.headers["Content-Length"]

        return Response(
            stream_with_context(upstream.iter_content(chunk_size=1024 * 64)),
            headers=headers,
        )
    except Exception:
        return "Fayl endirilərkən xəta baş verdi.", 502


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
