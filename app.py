import os
import re
import tempfile
import subprocess
from urllib.parse import urlparse, parse_qs, unquote
from http.cookiejar import MozillaCookieJar
import yt_dlp
import requests
import imageio_ffmpeg
from flask import Flask, render_template, request, after_this_request, send_file

app = Flask(__name__)

FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

IG_PATTERN = re.compile(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def is_instagram_url(url: str) -> bool:
    return "instagram.com" in url and bool(IG_PATTERN.search(url))


def extract_clean_ig_url(raw_url: str):
    if not raw_url:
        return None
    decoded = unquote(raw_url).replace("\\/", "/")
    match = IG_PATTERN.search(decoded)
    if match:
        shortcode = match.group(1)
        return f"https://www.instagram.com/reel/{shortcode}/"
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


def get_preview_info(url: str, cookie_file):
    """Önizləmə üçün birbaşa video linki və şəkil qaytarır — audio ilə birlikdə."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "format": (
            "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
            "best[ext=mp4][acodec!=none]/"
            "best"
        ),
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

            # 1) Əvvəl birləşmiş (video+audio) H.264 mp4 axtar
            combined = [
                f for f in formats
                if f.get("ext") == "mp4"
                and f.get("url")
                and str(f.get("vcodec", "")).startswith("avc1")
                and f.get("acodec") not in (None, "none")
            ]
            if combined:
                best = max(combined, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                return best["url"], thumbnail

            # 2) Birləşmiş hər hansı mp4 (audio ilə)
            combined_any = [
                f for f in formats
                if f.get("ext") == "mp4"
                and f.get("url")
                and f.get("acodec") not in (None, "none")
            ]
            if combined_any:
                best = max(combined_any, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                return best["url"], thumbnail

            # 3) Ən yaxşı video-only (audio ayrıca yüklənəcək, amma preview üçün uyğundur)
            video_only = [
                f for f in formats
                if f.get("ext") == "mp4"
                and f.get("url")
                and f.get("vcodec") not in (None, "none")
            ]
            if video_only:
                best = max(video_only, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
                return best["url"], thumbnail

            return info.get("url"), thumbnail
    except Exception:
        return None, None


def probe_video(input_path: str):
    """ffprobe ilə video/audio kodek məlumatını qaytarır."""
    cmd = [
        FFMPEG_PATH.replace("ffmpeg", "ffprobe"),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate",
        "-of", "default=noprint_wrappers=1",
        input_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        out = result.stdout.decode(errors="ignore")
        info = {}
        for line in out.strip().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
        return info
    except Exception:
        return {}


def has_audio(input_path: str) -> bool:
    """Faylda audio axını olub-olmadığını yoxlayır."""
    cmd = [
        FFMPEG_PATH.replace("ffmpeg", "ffprobe"),
        "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=codec_name",
        "-of", "default=noprint_wrappers=1",
        input_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        return bool(result.stdout.strip())
    except Exception:
        return False


def prepare_for_tiktok(input_path: str, output_path: str) -> bool:
    """
    Ağıllı emal:
    1. Əvvəlcə `-c copy` ilə remux (keyfiyyət itkisi YOXDUR, sürətli) + faststart.
    2. Əgər video kodeki H.264 deyilsə (HEVC/VP9), YALNIZ o halda H.264-ə transkod et.
    """
    if not has_audio(input_path):
        app.logger.error("Input file has NO audio stream: %s", input_path)
        return False

    info = probe_video(input_path)
    vcodec = (info.get("codec_name") or "").lower()

    # Addım 1: copy ilə remux + faststart (sürətli, keyfiyyət itkisi yoxdur)
    cmd_copy = [
        FFMPEG_PATH, "-y",
        "-i", input_path,
        "-c", "copy",
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        r = subprocess.run(cmd_copy, capture_output=True, timeout=120)
        if r.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            if vcodec in ("h264", "avc1", ""):
                return True
    except Exception:
        pass

    # Addım 2: Yalnız H.264 olmayan videolar üçün H.264-ə transkod
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=decrease,"
        "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1,fps=30"
    )
    cmd_transcode = [
        FFMPEG_PATH, "-y",
        "-i", input_path,
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "22",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "48000",
        "-ac", "2",
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        r = subprocess.run(cmd_transcode, capture_output=True, timeout=280)
        if r.returncode != 0:
            app.logger.error(
                "FFmpeg transcode failed (rc=%s): %s",
                r.returncode,
                r.stderr.decode(errors="ignore")[:800],
            )
            return False
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except subprocess.TimeoutExpired:
        app.logger.error("FFmpeg transcode timeout")
        return False
    except Exception as e:
        app.logger.exception("FFmpeg transcode error: %s", e)
        return False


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
    output_template = os.path.join(temp_dir, "raw.%(ext)s")
    ready_out = os.path.join(temp_dir, "tiktok_ready.mp4")

    try:
        if "instagram.com/share" in ig_url or "/share/" in ig_url:
            resolved = resolve_share_url(ig_url, cookie_file)
            if not resolved:
                return "Paylaşma linki etibarsızdır.", 400
            ig_url = resolved

        if not ig_url or not is_instagram_url(ig_url):
            return "Keçərsiz link.", 400

        # ADDIM 1: yt-dlp ilə orijinal videonu endir — audio MƏCBURİ
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "outtmpl": output_template,
            "ffmpeg_location": FFMPEG_PATH,
            "format": (
                "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "best[ext=mp4][acodec!=none]/"
                "best"
            ),
            "merge_output_format": "mp4",
            "postprocessor_args": {
                "merger": [
                    "-c:v", "copy",
                    "-c:a", "aac",
                    "-b:a", "192k",
                    "-ar", "48000",
                    "-ac", "2",
                    "-movflags", "+faststart",
                ]
            },
        }
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(ig_url, download=True)
            raw_file = ydl.prepare_filename(info)
            if not raw_file.endswith(".mp4"):
                base, _ = os.path.splitext(raw_file)
                if os.path.exists(base + ".mp4"):
                    raw_file = base + ".mp4"

        if not os.path.exists(raw_file):
            return "Video hazırlana bilmədi.", 502

        # ADDIM 2: Ağıllı emal (copy remux və ya H.264 transkod) + audio yoxlaması
        ok = prepare_for_tiktok(raw_file, ready_out)
        if not ok:
            return "Video TikTok formatına çevrilə bilmədi (audio yoxdur və ya emal uğursuz).", 502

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
            ready_out,
            as_attachment=True,
            download_name="tiktok_video.mp4",
            mimetype="video/mp4",
        )

    except Exception:
        app.logger.exception("Download error")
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
