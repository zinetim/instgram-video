import base64
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict, deque
from http.cookiejar import MozillaCookieJar
from urllib.parse import parse_qs, unquote, urlparse

import imageio_ffmpeg
import requests
import yt_dlp
from flask import Flask, after_this_request, jsonify, render_template, request, send_file

app = Flask(__name__)

FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

IG_PATTERN = re.compile(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")
NETSCAPE_HEADER = "# Netscape HTTP Cookie File"

# ---------- Açıq istifadə üçün limitlər ----------
MAX_DURATION_SEC = 15 * 60            # ən çox 15 dəqiqə
MAX_FILE_BYTES = 150 * 1024 * 1024    # ən çox 150 MB
MAX_CONCURRENT_DOWNLOADS = 2          # eyni anda neçə video emal olunsun
QUEUE_WAIT_SEC = 5                    # növbədə gözləmə müddəti (saniyə)
PREVIEW_LIMIT = (30, 15 * 60)         # hər IP: 15 dəqiqədə 30 önizləmə
DOWNLOAD_LIMIT = (10, 15 * 60)        # hər IP: 15 dəqiqədə 10 yükləmə

_download_slots = threading.BoundedSemaphore(MAX_CONCURRENT_DOWNLOADS)
_rate_hits = defaultdict(deque)
_rate_lock = threading.Lock()


# ---------- Link yoxlamaları ----------

def is_instagram_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not (host == "instagram.com" or host.endswith(".instagram.com")):
        return False
    return bool(IG_PATTERN.search(parsed.path))


def is_share_link(url: str) -> bool:
    return "instagram.com/share" in url or "/share/" in url


def extract_clean_ig_url(raw_url: str):
    if not raw_url:
        return None
    decoded = unquote(raw_url).replace("\\/", "/")
    match = IG_PATTERN.search(decoded)
    if match:
        return f"https://www.instagram.com/reel/{match.group(1)}/"
    return None


# ---------- Cookies ----------

def load_cookie_text() -> str:
    """Cookies mətnini qaytarır. Əvvəl IG_COOKIES_B64 (base64), yoxdursa IG_COOKIES (düz mətn)."""
    b64 = os.environ.get("IG_COOKIES_B64", "").strip()
    if b64:
        try:
            raw = base64.b64decode(b64).decode("utf-8", errors="replace")
        except Exception:
            return ""
    else:
        raw = os.environ.get("IG_COOKIES", "")

    # Windows-dan gələn BOM və CRLF sətir sonlarını təmizləyirik
    raw = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""

    # Netscape başlığı yoxdursa əlavə edirik
    first_line = raw.split("\n", 1)[0]
    if "HTTP Cookie File" not in first_line:
        raw = NETSCAPE_HEADER + "\n" + raw
    return raw + "\n"


def get_cookie_file():
    text = load_cookie_text()
    if not text:
        return None
    fd, path = tempfile.mkstemp(suffix=".txt", prefix="ig_cookies_")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


# ---------- Sorğu limiti ----------

def client_ip() -> str:
    # Render arxasında real IP X-Forwarded-For başlığındadır
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() or (request.remote_addr or "unknown")


def is_rate_limited(name: str, limit_window) -> bool:
    limit, window = limit_window
    key = (name, client_ip())
    now = time.time()
    with _rate_lock:
        q = _rate_hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


# ---------- Xəta mesajları ----------

def friendly_error(exc) -> str:
    text = str(exc).lower()
    if "login" in text or "rate-limit" in text or "rate limit" in text or "http error 429" in text:
        return (
            "Instagram sorğunu rədd etdi (giriş və ya limit). Bir az sonra yenidən cəhd edin. "
            "Problem davam edərsə, cookies yenilənməlidir."
        )
    if "http error 401" in text or "http error 403" in text:
        return "Instagram cookies-i qəbul etmədi. Cookies yenilənməlidir."
    if "private" in text or "not available" in text or "unavailable" in text or "restricted" in text:
        return "Bu video gizlidir və ya mövcud deyil."
    if "unsupported url" in text:
        return "Bu link dəstəklənmir. Reels və ya Post linki daxil edin."
    return "Video tapılmadı və ya yüklənə bilmədi. Linki yoxlayın və bir az sonra yenidən cəhd edin."


# ---------- Instagram məlumatı ----------

def pick_media_info(info):
    """Karusel (playlist) gəlsə, ilk video girişini seçir."""
    if info and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        for e in entries:
            if e.get("vcodec") not in (None, "none") or e.get("ext") == "mp4":
                return e
        return entries[0] if entries else None
    return info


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
            clean = extract_clean_ig_url(r.headers.get("Location", ""))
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
    """Önizləmə üçün birbaşa video linki və şəkil qaytarır: (video_url, thumbnail, xəta)."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "playlist_items": "1",
        "format": "best[ext=mp4][vcodec^=avc1]/best[ext=mp4]/best",
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = pick_media_info(ydl.extract_info(url, download=False))
    except Exception as exc:
        app.logger.warning("Preview failed: %s", exc)
        return None, None, friendly_error(exc)

    if not info:
        return None, None, "Video tapılmadı. Linki yoxlayın."

    thumbnail = info.get("thumbnail")
    formats = info.get("formats") or []

    avc_formats = [
        f for f in formats
        if f.get("ext") == "mp4"
        and f.get("url")
        and str(f.get("vcodec", "")).startswith("avc1")
        and f.get("acodec") != "none"
    ]
    if avc_formats:
        best = max(avc_formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], thumbnail, None

    mp4_formats = [f for f in formats if f.get("ext") == "mp4" and f.get("url")]
    if mp4_formats:
        best = max(mp4_formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], thumbnail, None

    if info.get("url"):
        return info["url"], thumbnail, None

    return None, None, "Video tapılmadı. Hesab gizli ola bilər və ya Instagram giriş tələb edir."


# ---------- FFmpeg emalı ----------

def probe_video_codec(input_path: str) -> str:
    """
    imageio-ffmpeg-də ffprobe yoxdur, ona görə ffmpeg-in stderr çıxışını oxuyuruq.
    Nümunə: 'Stream #0:0(und): Video: h264 (High) ...' -> 'h264'
    """
    try:
        r = subprocess.run(
            [FFMPEG_PATH, "-hide_banner", "-i", input_path],
            capture_output=True,
            timeout=30,
        )
    except Exception:
        return ""
    text = r.stderr.decode(errors="ignore")
    match = re.search(r"Stream #\S+.*?Video:\s*([A-Za-z0-9_]+)", text)
    return match.group(1).lower() if match else ""


def remux_copy(input_path: str, output_path: str) -> bool:
    """Keyfiyyət itkisi olmadan konteyneri dəyişir (H.264 videolar üçün)."""
    cmd = [
        FFMPEG_PATH, "-y",
        "-i", input_path,
        "-c", "copy",
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0


def transcode_to_h264(input_path: str, output_path: str) -> bool:
    """H.264 olmayan və ya remux uğursuz olan videolar üçün 1080x1920 H.264 transkod."""
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=decrease,"
        "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1,fps=30"
    )
    cmd = [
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
        r = subprocess.run(cmd, capture_output=True, timeout=280)
    except subprocess.TimeoutExpired:
        app.logger.error("FFmpeg transcode timeout")
        return False
    if r.returncode != 0:
        app.logger.error("FFmpeg transcode failed (rc=%s): %s", r.returncode,
                         r.stderr.decode(errors="ignore")[:800])
        return False
    return os.path.exists(output_path) and os.path.getsize(output_path) > 0


def prepare_for_tiktok(input_path: str, output_path: str) -> bool:
    """H.264 isə yalnız remux (sürətli, keyfiyyət itkisiz); deyilsə transkod."""
    codec = probe_video_codec(input_path)
    if codec in ("h264", "avc1") and remux_copy(input_path, output_path):
        return True
    return transcode_to_h264(input_path, output_path)


# ---------- Yükləmə prosesi ----------

def run_download(ig_url: str, cookie_file, temp_dir: str):
    if is_share_link(ig_url):
        resolved = resolve_share_url(ig_url, cookie_file)
        if not resolved:
            return "Paylaşma linki etibarsızdır.", 400
        ig_url = resolved

    if not is_instagram_url(ig_url):
        return "Keçərsiz link.", 400

    raw_template = os.path.join(temp_dir, "raw.%(ext)s")
    ready_out = os.path.join(temp_dir, "tiktok_ready.mp4")

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "outtmpl": raw_template,
        "ffmpeg_location": FFMPEG_PATH,
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "playlist_items": "1",
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(ig_url, download=True)
        media = pick_media_info(info)
        if not media:
            return "Video tapılmadı.", 404
        raw_file = ydl.prepare_filename(media)

    if not raw_file.endswith(".mp4"):
        base, _ = os.path.splitext(raw_file)
        if os.path.exists(base + ".mp4"):
            raw_file = base + ".mp4"

    if not os.path.exists(raw_file):
        return "Video hazırlana bilmədi.", 502

    duration = media.get("duration") or 0
    if duration > MAX_DURATION_SEC:
        return f"Video çox uzundur. Maksimum {MAX_DURATION_SEC // 60} dəqiqə.", 413
    if os.path.getsize(raw_file) > MAX_FILE_BYTES:
        return f"Fayl çox böyükdür. Maksimum {MAX_FILE_BYTES // (1024 * 1024)} MB.", 413

    if not prepare_for_tiktok(raw_file, ready_out):
        return "Video TikTok formatına çevrilə bilmədi.", 502

    return send_file(
        ready_out,
        as_attachment=True,
        download_name="tiktok_video.mp4",
        mimetype="video/mp4",
    )


# ---------- Routes ----------

@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    video_url = None
    thumbnail = None
    submitted_url = ""

    if request.method == "POST":
        submitted_url = request.form.get("url", "").strip()

        if is_rate_limited("preview", PREVIEW_LIMIT):
            error = "Çox sorğu göndərmisiniz. 15 dəqiqə sonra yenidən cəhd edin."
        else:
            cookie_file = get_cookie_file()
            try:
                if is_share_link(submitted_url):
                    resolved = resolve_share_url(submitted_url, cookie_file)
                    if resolved:
                        submitted_url = resolved
                    else:
                        error = (
                            "Paylaşma linki açıla bilmədi. Zəhmət olmasa Instagram-da videonu açıb "
                            "linki yenidən kopyalayın."
                        )

                if not error:
                    if not is_instagram_url(submitted_url):
                        error = "Zəhmət olmasa etibarlı Instagram Reels və ya Post linki daxil edin."
                    else:
                        video_url, thumbnail, error = get_preview_info(submitted_url, cookie_file)
                        if video_url:
                            error = None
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
    if is_rate_limited("download", DOWNLOAD_LIMIT):
        return "Çox sorğu göndərmisiniz. 15 dəqiqə sonra yenidən cəhd edin.", 429

    if not _download_slots.acquire(timeout=QUEUE_WAIT_SEC):
        return "Server hazırda məşğuldur. Bir az sonra yenidən cəhd edin.", 503

    cookie_file = get_cookie_file()
    temp_dir = tempfile.mkdtemp(prefix="ig_dl_")

    @after_this_request
    def cleanup(response):
        shutil.rmtree(temp_dir, ignore_errors=True)
        return response

    try:
        return run_download(request.args.get("url", "").strip(), cookie_file, temp_dir)
    except Exception as exc:
        app.logger.exception("Download error")
        return friendly_error(exc), 502
    finally:
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)
        _download_slots.release()


@app.route("/health")
def health():
    text = load_cookie_text()
    return jsonify({
        "ok": True,
        "cookies_set": bool(text),
        "sessionid_set": "\tsessionid\t" in text,
        "ffmpeg_ready": os.path.exists(FFMPEG_PATH),
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
