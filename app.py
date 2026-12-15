import os
import re
import time
import shutil
import hashlib
import tempfile
import subprocess
from urllib.parse import urlparse, parse_qs, unquote
from http.cookiejar import MozillaCookieJar
import yt_dlp
import requests
import imageio_ffmpeg
from flask import Flask, render_template, request, jsonify, send_file

app = Flask(__name__)

SYSTEM_FFMPEG = shutil.which("ffmpeg")
FFMPEG_PATH = SYSTEM_FFMPEG or imageio_ffmpeg.get_ffmpeg_exe()
IG_PATTERN = re.compile(r"/(p|reel|reels|tv)/([A-Za-z0-9_-]+)")

CACHE_DIR = os.path.join(tempfile.gettempdir(), "ig_video_cache")
CACHE_TTL_SECONDS = 900  # 15 dəqiqə
os.makedirs(CACHE_DIR, exist_ok=True)


def cleanup_old_cache():
    now = time.time()
    try:
        for name in os.listdir(CACHE_DIR):
            path = os.path.join(CACHE_DIR, name)
            if os.path.isfile(path) and (now - os.path.getmtime(path)) > CACHE_TTL_SECONDS:
                os.remove(path)
    except Exception:
        pass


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
            qs = parse_qs(urlparse(r.url).query)
            if "next" in qs:
                clean = extract_clean_ig_url(qs["next"][0])
                if clean:
                    return clean
            clean = extract_clean_ig_url(r.headers.get("Location", ""))
            if clean:
                return clean

        for pattern in (
            r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"',
            r'<meta[^>]+property="og:url"[^>]+content="([^"]+)"',
            r'"canonical_url"\s*:\s*"([^"]+)"',
            r'instagram\.com/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)',
        ):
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
    info = {"has_video": False, "has_audio": False, "vcodec": "", "pix_fmt": "", "acodec": ""}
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
        if v_match:
            info["has_video"] = True
            info["vcodec"] = v_match.group(1).lower()
            info["pix_fmt"] = v_match.group(2).lower()
        else:
            v_simple = re.search(r"Stream #.*?: Video:\s*([a-zA-Z0-9_]+)", stderr)
            if v_simple:
                info["has_video"] = True
                info["vcodec"] = v_simple.group(1).lower()

        a_match = re.search(r"Stream #.*?: Audio:\s*([a-zA-Z0-9_]+)", stderr)
        if a_match:
            info["has_audio"] = True
            info["acodec"] = a_match.group(1).lower()
    except Exception as e:
        app.logger.warning("Probe error: %s", e)
    return info


def build_compatible_mp4(input_path: str, output_path: str) -> tuple[bool, bool]:
    """
    H.264 (yuv420p) + AAC olduqda re-encode etmədən kopyalayır.
    AV1/VP9/HEVC/10-bit olarsa, bütün telefon və sosial şəbəkələrin qəbul etməsi üçün
    standart H.264 (yuv420p) + AAC formatına çevirir.
    """
    info = probe_media(input_path)
    if not info["has_video"]:
        return False, False

    is_h264 = (
        info["vcodec"] in ("h264", "avc1")
        and (not info["pix_fmt"] or info["pix_fmt"].startswith("yuv420p"))
        and "10le" not in info["pix_fmt"]
    )
    is_aac = info["acodec"] in ("aac", "mp3")

    video_args = ["-c:v", "copy"] if is_h264 else [
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "19",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
    ]
    audio_args = (
        ["-c:a", "copy"] if is_aac else ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
    ) if info["has_audio"] else []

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
            return False, False
        ok = os.path.exists(output_path) and os.path.getsize(output_path) > 0
        return ok, info["has_audio"]
    except Exception as e:
        app.logger.exception("FFmpeg exception: %s", e)
        return False, False


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/prepare", methods=["POST"])
def prepare_video():
    cleanup_old_cache()
    data = request.get_json(silent=True) or {}
    raw_url = (data.get("url") or "").strip()
    if not raw_url:
        return jsonify({"ok": False, "error": "Zəhmət olmasa Instagram linkini daxil edin."}), 400

    cookie_file = get_cookie_file()
    temp_dir = tempfile.mkdtemp(prefix="ig_work_")

    try:
        ig_url = raw_url
        if "instagram.com/share" in ig_url or "/share/" in ig_url:
            resolved = resolve_share_url(ig_url, cookie_file)
            if not resolved:
                return jsonify({"ok": False, "error": "Paylaşma linki açıla bilmədi. Linki birbaşa postdan kopyalayın."}), 400
            ig_url = resolved
        else:
            cleaned = extract_clean_ig_url(ig_url)
            if cleaned:
                ig_url = cleaned

        if not is_instagram_url(ig_url):
            return jsonify({"ok": False, "error": "Etibarlı Instagram Reels və ya Post linki daxil edin."}), 400

        media_id = hashlib.sha256(ig_url.encode("utf-8")).hexdigest()[:16]
        cached_mp4 = os.path.join(CACHE_DIR, f"{media_id}.mp4")

        # Əgər keşdə hazırdırsa, dərhal qaytar (0 saniyə gözləmə)
        if os.path.exists(cached_mp4) and os.path.getsize(cached_mp4) > 0:
            os.utime(cached_mp4, None)
            info = probe_media(cached_mp4)
            size_mb = round(os.path.getsize(cached_mp4) / (1024 * 1024), 2)
            return jsonify({
                "ok": True,
                "id": media_id,
                "size_mb": size_mb,
                "has_audio": info["has_audio"],
                "preview_url": f"/media/{media_id}",
                "download_url": f"/media/{media_id}?dl=1",
            })

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "outtmpl": os.path.join(temp_dir, "raw.%(ext)s"),
            "ffmpeg_location": get_ffmpeg_dir(temp_dir),
            "format": "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
            "merge_output_format": "mp4",
            "retries": 3,
            "fragment_retries": 3,
        }
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            yt_info = ydl.extract_info(ig_url, download=True)
            raw_file = ydl.prepare_filename(yt_info)
            if not os.path.exists(raw_file):
                base, _ = os.path.splitext(raw_file)
                for ext in (".mp4", ".mkv", ".webm"):
                    if os.path.exists(base + ext):
                        raw_file = base + ext
                        break

        if not os.path.exists(raw_file):
            return jsonify({"ok": False, "error": "Video tapılmadı. Hesab gizli ola bilər."}), 502

        tmp_out = os.path.join(CACHE_DIR, f"{media_id}.tmp.mp4")
        ok, has_audio = build_compatible_mp4(raw_file, tmp_out)
        if not ok:
            if os.path.exists(tmp_out):
                os.remove(tmp_out)
            return jsonify({"ok": False, "error": "Video emal edilə bilmədi."}), 502

        os.replace(tmp_out, cached_mp4)
        size_mb = round(os.path.getsize(cached_mp4) / (1024 * 1024), 2)

        return jsonify({
            "ok": True,
            "id": media_id,
            "title": yt_info.get("title") or "Instagram Video",
            "thumbnail": yt_info.get("thumbnail"),
            "duration": yt_info.get("duration"),
            "size_mb": size_mb,
            "has_audio": has_audio,
            "preview_url": f"/media/{media_id}",
            "download_url": f"/media/{media_id}?dl=1",
        })

    except Exception:
        app.logger.exception("Prepare error")
        return jsonify({"ok": False, "error": "Video yüklənərkən xəta baş verdi. Bir az sonra yenidən yoxlayın."}), 502
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)


@app.route("/media/<media_id>")
def serve_media(media_id):
    if not re.fullmatch(r"[a-f0-9]{16}", media_id):
        return "Keçərsiz sorğu.", 400
    file_path = os.path.join(CACHE_DIR, f"{media_id}.mp4")
    if not os.path.exists(file_path):
        return "Faylın vaxtı bitib. Linki yenidən daxil edin.", 404

    is_download = request.args.get("dl") == "1"
    return send_file(
        file_path,
        as_attachment=is_download,
        download_name=f"instagram_{media_id[:8]}.mp4",
        mimetype="video/mp4",
        conditional=True,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
