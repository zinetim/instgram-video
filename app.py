import os
import re
import html
import requests
from flask import Flask, render_template, request

app = Flask(__name__)

def extract_shortcode(url):
    match = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else None

def get_instagram_video(url):
    shortcode = extract_shortcode(url)
    if not shortcode:
        return None, None

    # Instagram-ın açıq embed səhifəsinə sorğu göndəririk (IP blokuna daha az düşür)
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    resp = requests.get(embed_url, headers=headers, timeout=15)
    if resp.status_code != 200:
        return None, None

    page_text = resp.text

    # Səhifə kodunun içindən video_url tapırıq
    video_match = re.search(r'"video_url":"([^"]+)"', page_text)
    if not video_match:
        video_match = re.search(r'src="([^"]+\.mp4[^"]*)"', page_text)

    thumb_match = re.search(r'"display_url":"([^"]+)"', page_text)

    if video_match:
        raw_video = video_match.group(1).replace("\\u0026", "&").replace("\\/", "/")
        video_url = html.unescape(raw_video)
        
        thumbnail = None
        if thumb_match:
            raw_thumb = thumb_match.group(1).replace("\\u0026", "&").replace("\\/", "/")
            thumbnail = html.unescape(raw_thumb)
            
        return video_url, thumbnail

    return None, None

@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    video_url = None
    thumbnail = None

    if request.method == "POST":
        url = request.form.get("url", "").strip()
        if not url or "instagram.com" not in url:
            error = "Zəhmət olmasa düzgün Instagram linki daxil edin."
        else:
            try:
                video_url, thumbnail = get_instagram_video(url)
                if not video_url:
                    error = "Video tapılmadı. Hesab gizli ola bilər və ya server müvəqqəti məhdudlaşdırılıb."
            except Exception:
                error = "Bağlantı xətası baş verdi. Yenidən yoxlayın."

    return render_template("index.html", error=error, video_url=video_url, thumbnail=thumbnail)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
