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


def choose_preview_url(formats):
    """
    Önizləmə üçün birbaşa link seçir. Səsli (həm video, həm audio olan) formatlar üstün tutulur,
    çünki yalnız video olan format brauzerdə səssiz oynayır.
    Qaytarır: (url, növ) — növ: 'combined' | 'video-only' | None
    """
    def has_video(f):
        return f.get("vcodec") not in (None, "none")

    def has_audio(f):
        return f.get("acodec") not in (None, "none")

    with_url = [f for f in formats if f.get("url")]

    combined = [f for f in with_url if f.get("ext") == "mp4" and has_video(f) and has_audio(f)]
    if combined:
        avc = [f for f in combined if str(f.get("vcodec", "")).startswith("avc1")]
        pool = avc or combined
        best = max(pool, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], "combined"

    video_only = [f for f in with_url if f.get("ext") == "mp4" and has_video(f)]
    if video_only:
        best = max(video_only, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], "video-only"

    return None, None


def get_preview_info(url: str, cookie_file):
    """Önizləmə üçün (video_url, thumbnail, xəta) qaytarır."""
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
    video_url, kind = choose_preview_url(info.get("formats") or [])
    if not video_url and info.get("url"):
        video_url, kind = info["url"], "top-level"
    if not video_url:
        return None, None, "Video tapılmadı. Hesab gizli ola bilər və ya Instagram giriş tələb edir."

    app.logger.info("Preview format kind=%s", kind)
    return video_url, thumbnail, None


# ---------- FFmpeg emalı ----------

def probe_streams(input_path: str):
    """ffmpeg-in stderr çıxışından video kodekini və audio olub-olmadığını oxuyur."""
    try:
        r = subprocess.run(
            [FFMPEG_PATH, "-hide_banner", "-i", input_path],
            capture_output=True,
            timeout=30,
        )
    except Exception:
        return "", True
    text = r.stderr.decode(errors="ignore")
    video = re.search(r"Stream #\S+.*?Video:\s*([A-Za-z0-9_]+)", text)
    has_audio = bool(re.search(r"Stream #\S+.*?Audio:", text))
    return (video.group(1).lower() if video else ""), has_audio


def transcode_to_h264(input_path: str, output_path: str, has_audio: bool = True) -> bool:
    """
    TikTok üçün standart format: H.264 High, yuv420p, sabit 30 kadr/san,
    AAC stereo 48 kHz, 1080x1920 (9:16). Səssiz videoya səssiz audio əlavə olunur.
    """
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=decrease,"
        "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1,fps=30"
    )
    cmd = [FFMPEG_PATH, "-y", "-i", input_path]
    if has_audio:
        cmd += ["-map", "0:v:0", "-map", "0:a:0"]
    else:
        cmd += [
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-map", "0:v:0", "-map", "1:a:0", "-shortest",
        ]
    cmd += [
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
    """
    Həmişə yenidən kodlaşdırırıq. Instagram-ın orijinal parametrləri (dəyişkən kadr sürəti,
    audio ayarları və s.) qalereyada oynasa da TikTok tərəfindən rədd oluna bilir.
    """
    codec, has_audio = probe_streams(input_path)
    app.logger.info("Source video codec=%s audio=%s", codec or "?", has_audio)
    return transcode_to_h264(input_path, output_path, has_audio=has_audio)


# ---------- Yükləmə prosesi ----------

# Əvvəl səs və görüntü ayrı-ayrılıqda birləşdirilir; nəticədə səs yoxdursa, hazır birləşmiş format sınanır
DOWNLOAD_FORMATS = ("bv*+ba/b", "b")


def ydl_download(ig_url: str, cookie_file, temp_dir: str, fmt: str):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "outtmpl": os.path.join(temp_dir, "raw.%(ext)s"),
        "ffmpeg_location": FFMPEG_PATH,
        "format": fmt,
        "merge_output_format": "mp4",
        "playlist_items": "1",
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(ig_url, download=True)
        media = pick_media_info(info)
        if not media:
            return None, None
        raw_file = ydl.prepare_filename(media)

    if not raw_file.endswith(".mp4"):
        base, _ = os.path.splitext(raw_file)
        if os.path.exists(base + ".mp4"):
            raw_file = base + ".mp4"
    return media, raw_file


def run_download(ig_url: str, cookie_file, temp_dir: str):
    if is_share_link(ig_url):
        resolved = resolve_share_url(ig_url, cookie_file)
        if not resolved:
            return "Paylaşma linki etibarsızdır.", 400
        ig_url = resolved

    if not is_instagram_url(ig_url):
        return "Keçərsiz link.", 400

    media, raw_file = None, None
    for attempt, fmt in enumerate(DOWNLOAD_FORMATS):
        if attempt > 0:
            for name in os.listdir(temp_dir):
                os.remove(os.path.join(temp_dir, name))
        media, raw_file = ydl_download(ig_url, cookie_file, temp_dir, fmt)
        if not media:
            return "Video tapılmadı.", 404
        if not raw_file or not os.path.exists(raw_file):
            continue
        _, has_audio = probe_streams(raw_file)
        app.logger.info("Download format=%s has_audio=%s", fmt, has_audio)
        if has_audio:
            break

    if not raw_file or not os.path.exists(raw_file):
        return "Video hazırlana bilmədi.", 502

    duration = media.get("duration") or 0
    if duration > MAX_DURATION_SEC:
        return f"Video çox uzundur. Maksimum {MAX_DURATION_SEC // 60} dəqiqə.", 413
    if os.path.getsize(raw_file) > MAX_FILE_BYTES:
        return f"Fayl çox böyükdür. Maksimum {MAX_FILE_BYTES // (1024 * 1024)} MB.", 413

    ready_out = os.path.join(temp_dir, "tiktok_ready.mp4")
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


@app.route("/formats")
def formats_debug():
    """Diaqnostika: yalnız ENABLE_DEBUG=1 olanda açılır. Format məlumatı göstərir, URL-lər göstərilmir."""
    if os.environ.get("ENABLE_DEBUG") != "1":
        return "Not found", 404
    if is_rate_limited("preview", PREVIEW_LIMIT):
        return jsonify({"error": "Çox sorğu"}), 429

    url = request.args.get("url", "").strip()
    if not is_instagram_url(url):
        return jsonify({"error": "Instagram Reels və ya Post linki daxil edin"}), 400

    cookie_file = get_cookie_file()
    try:
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "playlist_items": "1"}
        if cookie_file:
            opts["cookiefile"] = cookie_file
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = pick_media_info(ydl.extract_info(url, download=False)) or {}
        rows = [
            {
                "format_id": f.get("format_id"),
                "ext": f.get("ext"),
                "vcodec": f.get("vcodec"),
                "acodec": f.get("acodec"),
                "height": f.get("height"),
                "has_url": bool(f.get("url")),
            }
            for f in (info.get("formats") or [])
        ]
        return jsonify({"count": len(rows), "formats": rows})
    except Exception as exc:
        return jsonify({"error": friendly_error(exc)}), 502
    finally:
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)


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
