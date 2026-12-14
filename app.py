import os
import requests
from flask import Flask, render_template, request

app = Flask(__name__)

RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY")
RAPIDAPI_HOST = os.environ.get("RAPIDAPI_HOST")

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

        try:
            api_url = f"https://{RAPIDAPI_HOST}/index"  # Seçdiyiniz API-nin URL yolu
            headers = {
                "x-rapidapi-key": RAPIDAPI_KEY,
                "x-rapidapi-host": RAPIDAPI_HOST
            }
            querystring = {"url": url}

            response = requests.get(api_url, headers=headers, params=querystring, timeout=15)
            data = response.json()

            # API-dən gələn cavaba uyğun video linkini götürürük
            video_url = data.get("media") or data.get("video_url") or (data.get("data", [{}])[0].get("url"))
            thumbnail = data.get("thumbnail")

            if not video_url:
                error = "Video tapılmadı. Hesab gizli ola bilər."

        except Exception:
            error = "Xəta baş verdi. Zəhmət olmasa bir az sonra yenidən yoxlayın."

    return render_template("index.html", error=error, video_url=video_url, thumbnail=thumbnail)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
