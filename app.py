import os
import re
import html
import json
import requests
from flask import Flask, render_template, request, Response, stream_with_context

app = Flask(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "X-IG-App-ID": "936619743392459",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.instagram.com/",
}


def extract_shortcode(url):
    match = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else None


def clean_url(raw_url):
    if not raw_url:
        return None
    cleaned = raw_url.replace("\\u0026", "&").replace("\\/", "/")
    return html.unescape(cleaned)


def fetch_via_graphql(shortcode):
    """Instagram-ın daxili ictimai GraphQL endpoint-indən videonu çəkir"""
    gql_url = "https://www.instagram.com/graphql/query"
    variables = json.dumps({
        "shortcode": shortcode,
        "fetch_tagged_user_count": None,
        "hoisted_comment_id": None,
        "hoisted_reply_id": None,
    })
    params = {
        "doc_id": "8845758582119845",
        "variables": variables,
    }
    try:
        resp = requests.get(gql_url, headers=HEADERS, params=params, timeout=12)
        if resp.status_code == 200:
            data = resp.json()
            media = data.get("data", {}).get("xdt_shortcode_media", {})
            if media:
                video_url = media.get("video_url")
                thumbnail = media.get("display_url")
                if video_url:
                    return clean_url(video_url), clean_url(thumbnail)
    except Exception:
        pass
    return None, None


def fetch_via_embed(shortcode):
    """Embed səhifəsinin içindəki yeni və köhnə JSON strukturlarını axtarır"""
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    embed_headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        resp = requests.get(embed_url, headers=embed_headers, timeout=12)
        if resp.status_code != 200:
            return None, None

        text = resp.text

        # 1. Müasir video_versions və ya video_url axtarışı (escape olunmuş və olunmamış)
        patterns = [
            r'"video_url"\s*:\s*"([^"]+)"',
            r'\\"video_url\\"\s*:\s*\\"([^\\"]+)\\"',
            r'"url"\s*:\s*"(https:[^"]+\.mp4[^"]*)"',
            r'\\"url\\"\s*:\s*\\"(https:[^\\"]+\.mp4[^\\"]*)\\"',
            r'src="([^"]+\.mp4[^"]*)"',
        ]

        video_url = None
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                raw = match.group(1).replace("\\\\/", "/").replace("\\\\u0026", "&")
                video_url = clean_url(raw)
                if video_url and "http" in video_url:
                    break

        thumb_patterns = [
            r'"display_url"\s*:\s*"([^"]+)"',
            r'\\"display_url\\"\s*:\s*\\"([^\\"]+)\\"',
            r'<img[^>]+class="EmbeddedMediaImage"[^>]+src="([^"]+)"',
        ]
        thumbnail = None
        for pattern in thumb_patterns:
            match = re.search(pattern, text)
            if match:
                raw = match.group(1).replace("\\\\/", "/").replace("\\\\u0026", "&")
                thumbnail = clean_url(raw)
                break

        return video_url, thumbnail
    except Exception:
        return None, None


def get_instagram_video(url):
    shortcode = extract_shortcode(url)
    if not shortcode:
        return None, None, "Link formatı düzgün deyil. Reels və ya Post linki daxil edin."

    # 1-ci üsul: Rəsmi ictimai GraphQL sorğusu
    video_url, thumbnail = fetch_via_graphql(shortcode)
    if video_url:
        return video_url, thumbnail, None

    # 2-ci üsul: Embed səhifəsindən çıxarma
    video_url, thumbnail = fetch_via_embed(shortcode)
    if video_url:
        return video_url, thumbnail, None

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
            video_url, thumbnail, error = get_instagram_video(submitted_url)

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
        upstream = requests.get(
            video_url,
            headers={"User-Agent": HEADERS["User-Agent"]},
            stream=True,
            timeout=20,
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
        return "Fayl endirilərkən xəta baş verdi. Videonun üzərindəki üç nöqtədən yükləyin.", 502


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
