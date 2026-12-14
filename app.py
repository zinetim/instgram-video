import os
import tempfile
from flask import Flask, render_template, request
import yt_dlp

app = Flask(__name__)

@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    video_url = None
    thumbnail = None

    if request.method == "POST":
        url = request.form.get("url", "").strip()
        if not url or "instagram.com" not in url:
            error = "Zəhmət olmasa düzgün Instagram linki daxil edin."
            return render_template("index.html", error=error)

        cookie_path = None
        ig_cookies = os.environ.get("IG_COOKIES")
        if ig_cookies:
            fd, cookie_path = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(ig_cookies)

        ydl_opts = {
            "format": "best[ext=mp4]/best",
            "quiet": True,
            "no_warnings": True,
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        }

        if cookie_path:
            ydl_opts["cookiefile"] = cookie_path

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                # download=False edirik ki, serveri yormadan birbaşa linki götürsün
                info = ydl.extract_info(url, download=False)
                video_url = info.get("url")
                thumbnail = info.get("thumbnail")

        except Exception:
            error = "Video tapılmadı. Hesab gizli ola bilər və ya link düzgün deyil."
        finally:
            if cookie_path and os.path.exists(cookie_path):
                os.remove(cookie_path)

    return render_template("index.html", error=error, video_url=video_url, thumbnail=thumbnail)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
