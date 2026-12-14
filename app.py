import os
import re
import html
import requests
from flask import Flask, render_template, request, Response, stream_with_context

app = Flask(__name__)

MOBILE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-Mode": "navigate",
}

DESKTOP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def extract_shortcode(url):
    match = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else None


def clean_url(raw_url):
    cleaned = raw_url.replace("\\u0026", "&").replace("\\/", "/")
    return html.unescape(cleaned)


def parse_media_from_html(page_text):
    video_patterns = [
        r'"video_url":"([^"]+)"',
        r'property="og:video"\s+content="([^"]+)"',
        r'property="og:video:secure_url"\s+content="([^"]+)"',
        r'src="([^"]+\.mp4[^"]*)"',
    ]
    thumb_patterns = [
        r'"display_url":"([^"]+)"',
        r'property="og:image"\s+content="([^"]+)"',
    ]

    video_url = None
    for pattern in video_patterns:
        match = re.search(pattern, page_text)
        if match:
            video_url = clean_url(match.group(1))
            break

    thumbnail = None
    for pattern in thumb_patterns:
        match = re.search(pattern, page_text)
        if match:
            thumbnail = clean_url(match.group(1))
            break

    return video_url, thumbnail


def fetch_instagram_video(url):
    shortcode = extract_shortcode(url)
    if not shortcode:
        return None, None, "Link formatı düzgün deyil. Reels və ya Post linki daxil edin."

    # 3 fərqli rəsmi Instagram görünüşünü növbə ilə yoxlayırıq
    endpoints = [
        (f"https://www.instagram.com/p/{shortcode}/embed/captioned/", MOBILE_HEADERS),
        (f"https://www.instagram.com/p/{shortcode}/embed/", DESKTOP_HEADERS),
        (f"https://www.instagram.com/reel/{shortcode}/", MOBILE_HEADERS),
    ]

    last_status = None
    for target_url, headers in endpoints:
        try:
            resp = requests.get(target_url, headers=headers, timeout=12)
            last_status = resp.status_code
            if resp.status_code == 200:
                video_url, thumbnail = parse_media_from_html(resp.text)
                if video_url:
                    return video_url, thumbnail, None
        except requests.RequestException:
            continue

    if last_status == 429:
        return None, None, "Instagram server sorğularını müvəqqəti məhdudlaşdırıb (429). Bir az sonra yenidən yoxlayın."

    return None, None, "Video tapılmadı. Hesab gizli ola bilər və ya paylaşımda video yoxdur."


@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    video_url = None
    thumbnail = None
    submitted_url = ""

    if request.method == "POST":
        submitted_url = request.form.get("url", "").strip()
        if not submitted_url or "instagram.com" not in submitted_url:
            error = "Zəhmət olmasa etibarlı Instagram linki daxil edin."
        else:
            video_url, thumbnail, error = fetch_instagram_video(submitted_url)

    return render_template(
        "index.html",
        error=error,
        video_url=video_url,
        thumbnail=thumbnail,
        submitted_url=submitted_url,
    )


@app.route("/download")
def download_video():
    video_url = request.args.get("url", "").strip()
    if not video_url or not video_url.startswith("https://"):
        return "Keçərsiz yükləmə linki.", 400

    try:
        upstream = requests.get(video_url, headers=DESKTOP_HEADERS, stream=True, timeout=20)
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
        return "Fayl endirilərkən xəta baş verdi. Videonun üzərindəki üç nöqtədən yükləyin.", 502


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
