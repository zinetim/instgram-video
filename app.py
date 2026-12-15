import os
import re
import hmac
import hashlib
from urllib.parse import urlparse, parse_qs, unquote, quote
import requests
from flask import Flask, render_template, request, jsonify, Response, stream_with_context

app = Flask(__name__)
SIGN_SECRET = os.environ.get("SIGN_SECRET", os.urandom(24).hex()).encode("utf-8")

RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()
RAPIDAPI_HOST = os.environ.get("RAPIDAPI_HOST", "").strip()
# Seçdiyiniz RapidAPI endpoint URL-i (məs: https://host.p.rapidapi.com/get-info)
RAPIDAPI_URL = os.environ.get("RAPIDAPI_URL", "").strip()
# Endpointin qəbul etdiyi parametr adı (adətən "url")
RAPIDAPI_PARAM = os.environ.get("RAPIDAPI_PARAM", "url").strip()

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


def resolve_share_url(url: str):
    try:
        resp = requests.get(
            url,
            allow_redirects=True,
            timeout=10,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
                )
            },
        )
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
    except Exception:
        pass
    return None


def sign_url(url: str) -> str:
    return hmac.new(SIGN_SECRET, url.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_media_from_rapidapi(payload) -> tuple[str | None, str | None]:
    """
    Müxtəlif RapidAPI Instagram Downloader cavab strukturlarından
    video URL və thumbnail-i avtomatik çıxarır.
    """
    video_url = None
    thumbnail = None

    def walk(obj):
        nonlocal video_url, thumbnail
        if isinstance(obj, dict):
            # Birbaşa video açarları
            for k in ("video_url", "download_url", "media", "url", "hd", "sd", "src"):
                val = obj.get(k)
                if isinstance(val, str) and val.startswith("http"):
                    if any(x in val for x in (".mp4", "mime_type=video", "video")) or k in ("video_url", "download_url", "hd", "sd"):
                        if not video_url:
                            video_url = val
            # Thumbnail açarları
            for k in ("thumbnail", "thumbnail_url", "thumb", "cover", "image", "display_url"):
                val = obj.get(k)
                if isinstance(val, str) and val.startswith("http") and not thumbnail:
                    thumbnail = val
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(payload)
    return video_url, thumbnail


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/prepare", methods=["POST"])
def prepare_video():
    if not RAPIDAPI_KEY or not RAPIDAPI_HOST or not RAPIDAPI_URL:
        return jsonify({
            "ok": False,
            "error": "Serverdə RAPIDAPI_KEY, RAPIDAPI_HOST və RAPIDAPI_URL dəyişənləri təyin edilməyib.",
        }), 500

    data = request.get_json(silent=True) or {}
    raw_url = (data.get("url") or "").strip()
    if not raw_url:
        return jsonify({"ok": False, "error": "Zəhmət olmasa Instagram linkini daxil edin."}), 400

    ig_url = raw_url
    if "instagram.com/share" in ig_url or "/share/" in ig_url:
        resolved = resolve_share_url(ig_url)
        if not resolved:
            return jsonify({"ok": False, "error": "Paylaşma linki açıla bilmədi."}), 400
        ig_url = resolved
    else:
        cleaned = extract_clean_ig_url(ig_url)
        if cleaned:
            ig_url = cleaned

    if not is_instagram_url(ig_url):
        return jsonify({"ok": False, "error": "Etibarlı Instagram Reels və ya Post linki daxil edin."}), 400

    try:
        resp = requests.get(
            RAPIDAPI_URL,
            params={RAPIDAPI_PARAM: ig_url},
            headers={
                "x-rapidapi-key": RAPIDAPI_KEY,
                "x-rapidapi-host": RAPIDAPI_HOST,
            },
            timeout=15,
        )
        if resp.status_code != 200:
            return jsonify({"ok": False, "error": f"API xətası (HTTP {resp.status_code})."}), 502

        payload = resp.json()
        video_url, thumbnail = extract_media_from_rapidapi(payload)
        if not video_url:
            return jsonify({"ok": False, "error": "Video tapılmadı. Hesab gizli ola bilər və ya linkdə video yoxdur."}), 404

        sig = sign_url(video_url)
        return jsonify({
            "ok": True,
            "preview_url": video_url,
            "download_url": f"/download?u={quote(video_url, safe='')}&s={sig}",
            "thumbnail": thumbnail,
        })
    except Exception:
        app.logger.exception("RapidAPI error")
        return jsonify({"ok": False, "error": "Sorğu zamanı xəta baş verdi."}), 502


@app.route("/download")
def proxy_download():
    video_url = request.args.get("u", "")
    sig = request.args.get("s", "")
    if not video_url or not hmac.compare_digest(sign_url(video_url), sig):
        return "Keçərsiz və ya vaxtı bitmiş link.", 403

    r = requests.get(video_url, stream=True, timeout=30)
    if r.status_code != 200:
        return "Video endirilə bilmədi.", 502

    headers = {
        "Content-Disposition": 'attachment; filename="instagram_video.mp4"',
        "Content-Type": r.headers.get("Content-Type", "video/mp4"),
    }
    if r.headers.get("Content-Length"):
        headers["Content-Length"] = r.headers["Content-Length"]

    return Response(
        stream_with_context(r.iter_content(chunk_size=65536)),
        headers=headers,
        status=200,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
