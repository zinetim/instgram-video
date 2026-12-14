import os
import re
import tempfile
from urllib.parse import urlparse, parse_qs, unquote
from http.cookiejar import MozillaCookieJar
import yt_dlp
import requests
import imageio_ffmpeg
from flask import Flask, render_template, request, Response, stream_with_context, after_this_request, send_file

app = Flask(__name__)

# FFmpeg yolunu avtomatik təyin edirik (TikTok üçün H.264/AAC birləşdirilməsi üçün)
FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

IG_PATTERN = re.compile(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def is_instagram_url(url: str) -> bool:
    return "instagram.com" in url and bool(IG_PATTERN.search(url))


def extract_clean_ig_url(raw_url: str) -> str | None:
    if not raw_url:
        return None
    decoded = unquote(raw_url).replace("\\/", "/")
    match = IG_PATTERN.search(decoded)
    if match:
        shortcode = match.group(1)
        return f"https://www.instagram.com/reel/{shortcode}/"
    return None


def get_cookie_file() -> str | None:
    cookie_content = os.environ.get("IG_COOKIES", "").strip()
    if not cookie_content:
        return None

    fd, path = tempfile.mkstemp(suffix=".txt", prefix="ig_cookies_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(cookie_content)
    return path


def resolve_share_url(url: str, cookie_file: str | None = None) -> str | None:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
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
            r'instagram\.com/(?:p|reel|reels)/([A-Za-z0-9_-]+)',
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


def get_preview_info(url: str, cookie_file: str | None) -> tuple[str | None, str | None]:
    """Önizləmə üçün H.264 uyğun birbaşa video linki və şəkli qaytarır."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "format": "best[ext=mp4][vcodec^=avc1]/best[ext=mp4]/best",
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None, None

            formats = info.get("formats") or []
            thumbnail = info.get("thumbnail")

            # Əvvəlcə TikTok və brauzerlərə 100% uyğun H.264 (avc1) + səsli mp4 axtarırıq
            avc_formats = [
                f for f in formats
                if f.get("ext") == "mp4"
                and f.get("url")
                and str(f.get("vcodec", "")).startswith("avc1")
                and f.get("acodec") != "none"
            ]
            if avc_formats:
                best = max(avc_formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                return best["url"], thumbnail

            # Əgər birləşmiş yoxdursa, istənilən mp4 formatını götürürük
            mp4_formats = [f for f in formats if f.get("ext") == "mp4" and f.get("url")]
            if mp4_formats:
                best = max(mp4_formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                return best["url"], thumbnail

            return info.get("url"), thumbnail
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
    cookie_file = get_cookie_file()
    temp_dir = tempfile.mkdtemp(prefix="ig_dl_")
    output_template = os.path.join(temp_dir, "tiktok_ready.%(ext)s")

    try:
        if "instagram.com/share" in ig_url or "/share/" in ig_url:
            resolved = resolve_share_url(ig_url, cookie_file)
            if not resolved:
                return "Paylaşma linki etibarsızdır.", 400
            ig_url = resolved

        if not ig_url or not is_instagram_url(ig_url):
            return "Keçərsiz link.", 400

        # TikTok-un qəbul etdiyi H.264 (avc1) video + AAC (mp4a) audio formatını yükləyib birləşdiririk
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "outtmpl": output_template,
            "ffmpeg_location": FFMPEG_PATH,
            "format": (
                "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
                "best[ext=mp4][vcodec^=avc1]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "best[ext=mp4]/best"
            ),
            "merge_output_format": "mp4",
            "postprocessor_args": {
                "merger": ["-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart"]
            },
        }
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(ig_url, download=True)
            final_file = ydl.prepare_filename(info)
            if not final_file.endswith(".mp4"):
                base, _ = os.path.splitext(final_file)
                if os.path.exists(base + ".mp4"):
                    final_file = base + ".mp4"

        if not os.path.exists(final_file):
            return "Video hazırlana bilmədi.", 502

        @after_this_request
        def cleanup(response):
            try:
                for f in os.listdir(temp_dir):
                    os.remove(os.path.join(temp_dir, f))
                os.rmdir(temp_dir)
            except Exception:
                pass
            return response

        return send_file(
            final_file,
            as_attachment=True,
            download_name="instagram_video.mp4",
            mimetype="video/mp4",
        )

    except Exception:
        try:
            for f in os.listdir(temp_dir):
                os.remove(os.path.join(temp_dir, f))
            os.rmdir(temp_dir)
        except Exception:
            pass
        return "Fayl endirilərkən xəta baş verdi.", 502
    finally:
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
