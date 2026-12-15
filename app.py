import os
import re
import shutil
import tempfile
import subprocess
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


def probe_media(file_path: str) -> dict:
    info = {
        "has_video": False,
        "has_audio": False,
        "vcodec": "",
        "pix_fmt": "",
        "acodec": "",
    }
    try:
        r = subprocess.run(
            [FFMPEG_PATH, "-i", file_path],
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=15,
        )
        stderr = r.stderr or ""
        v_match = re.search(r"Stream #.*?: Video:\s*([a-zA-Z0-9_]+).*?,\s*(yuv[a-zA-Z0-9_]+)", stderr)
        if not v_match:
            v_simple = re.search(r"Stream #.*?: Video:\s*([a-zA-Z0-9_]+)", stderr)
            if v_simple:
                info["has_video"] = True
                info["vcodec"] = v_simple.group(1).lower()
        else:
            info["has_video"] = True
            info["vcodec"] = v_match.group(1).lower()
            info["pix_fmt"] = v_match.group(2).lower()

        a_match = re.search(r"Stream #.*?: Audio:\s*([a-zA-Z0-9_]+)", stderr)
        if a_match:
            info["has_audio"] = True
            info["acodec"] = a_match.group(1).lower()
    except Exception as e:
        app.logger.warning("Probe error: %s", e)
    return info


def ensure_compatible_mp4(input_path: str, output_path: str) -> bool:
    """
    H.264 (yuv420p) + AAC olduqda birbaşa kopyalayır (sıfır keyfiyyət itkisi).
    AV1/VP9/HEVC və ya 10-bit olarsa, bütün telefon və sosial şəbəkələrin açması üçün
    standart H.264 (yuv420p) + AAC MP4 formatına çevirir.
    """
    info = probe_media(input_path)
    if not info["has_video"]:
        return False

    is_standard_h264 = (
        info["vcodec"] in ("h264", "avc1")
        and (not info["pix_fmt"] or info["pix_fmt"].startswith("yuv420p"))
        and "10le" not in info["pix_fmt"]
    )
    is_standard_aac = info["acodec"] in ("aac", "mp3")

    video_args = ["-c:v", "copy"] if is_standard_h264 else [
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
    ]

    if info["has_audio"]:
        audio_args = ["-c:a", "copy"] if is_standard_aac else [
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"
        ]
    else:
        audio_args = []

    cmd = [
        FFMPEG_PATH, "-y",
        "-i", input_path,
        "-map", "0:v:0",
        *(["-map", "0:a:0"] if info["has_audio"] else []),
        *video_args,
        *audio_args,
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=180)
        if r.returncode != 0:
            app.logger.error("FFmpeg error: %s", r.stderr.decode(errors="ignore")[:800])
            return False
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        app.logger.exception("FFmpeg exception: %s", e)
        return False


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
    output_template = os.path.join(temp_dir, "raw.%(ext)s")
    final_out = os.path.join(temp_dir, "instagram_video.mp4")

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
            "format": "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
            "merge_output_format": "mp4",
            "retries": 3,
            "fragment_retries": 3,
        }
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(ig_url, download=True)
            raw_file = ydl.prepare_filename(info)
            if not os.path.exists(raw_file):
                base, _ = os.path.splitext(raw_file)
                for ext in (".mp4", ".mkv", ".webm"):
                    if os.path.exists(base + ext):
                        raw_file = base + ext
                        break

        if not os.path.exists(raw_file):
            cleanup_dir()
            return "Video hazırlana bilmədi.", 502

        if not ensure_compatible_mp4(raw_file, final_out):
            cleanup_dir()
            return "Video faylı uyğunlaşdırıla bilmədi.", 502

        @after_this_request
        def cleanup(response):
            cleanup_dir()
            return response

        return send_file(
            final_out,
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
