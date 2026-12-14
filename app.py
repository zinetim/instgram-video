import os
import tempfile
from flask import Flask, render_template, request, send_file, after_this_request
import yt_dlp

app = Flask(__name__)

@app.route("/", methods=["GET", "POST"])
def index():
    error = None
    if request.method == "POST":
        url = request.form.get("url", "").strip()
        if not url or "instagram.com" not in url:
            error = "Zəhmət olmasa düzgün Instagram linki daxil edin."
            return render_template("index.html", error=error)

        temp_dir = tempfile.mkdtemp()
        output_path = os.path.join(temp_dir, "video.%(ext)s")
        cookie_path = None

        # Render Environment dəyişənindən cookie məlumatını yoxlayırıq
        ig_cookies = os.environ.get("IG_COOKIES")
        if ig_cookies:
            cookie_path = os.path.join(temp_dir, "cookies.txt")
            with open(cookie_path, "w", encoding="utf-8") as f:
                f.write(ig_cookies)

        ydl_opts = {
            "format": "best[ext=mp4]/best",
            "outtmpl": output_path,
            "quiet": True,
            "no_warnings": True,
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        }

        if cookie_path:
            ydl_opts["cookiefile"] = cookie_path

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                filename = ydl.prepare_filename(info)

            @after_this_request
            def cleanup(response):
                try:
                    if os.path.exists(filename):
                        os.remove(filename)
                    if cookie_path and os.path.exists(cookie_path):
                        os.remove(cookie_path)
                    os.rmdir(temp_dir)
                except Exception:
                    pass
                return response

            return send_file(
                filename,
                as_attachment=True,
                download_name="instagram_video.mp4"
            )

        except Exception as e:
            error = f"Video yüklənə bilmədi. ({str(e)})"

    return render_template("index.html", error=error)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
