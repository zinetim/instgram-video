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

        try:
            temp_dir = tempfile.mkdtemp()
            output_path = os.path.join(temp_dir, "video.%(ext)s")

            ydl_opts = {
                "format": "best[ext=mp4]/best",
                "outtmpl": output_path,
                "quiet": True,
                "no_warnings": True,
            }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                filename = ydl.prepare_filename(info)

            @after_this_request
            def cleanup(response):
                try:
                    if os.path.exists(filename):
                        os.remove(filename)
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
            error = f"Video yüklənə bilmədi. Hesab gizli ola bilər və ya link səhvdir. ({str(e)})"

    return render_template("index.html", error=error)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
