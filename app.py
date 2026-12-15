from flask import Flask, render_template, request, jsonify
import yt_dlp
import requests

app = Flask(__name__)

def resolve_instagram_url(url):
    """Mobil tətbiqdən gələn /share/ linklərini əsl /reel/ və ya /p/ linkinə çevirir."""
    if "/share/" in url:
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
            }
            resp = requests.head(url, allow_redirects=True, headers=headers, timeout=10)
            return resp.url
        except Exception:
            return url
    return url

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/get_video', methods=['POST'])
def get_video():
    data = request.get_json()
    raw_url = data.get('url', '').strip()

    if not raw_url or "instagram.com" not in raw_url:
        return jsonify({"error": "Zəhmət olmasa düzgün Instagram linki daxil edin."}), 400

    # /share/ linkini əsl linkə çeviririk
    url = resolve_instagram_url(raw_url)

    ydl_opts = {
        'format': 'best',
        'quiet': True,
        'no_warnings': True,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        }
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            video_url = info.get('url')
            title = info.get('title', 'Instagram Video')
            thumbnail = info.get('thumbnail')

            if not video_url:
                return jsonify({"error": "Video tapılmadı. Hesab gizli (Private) ola bilər."}), 404

            return jsonify({
                "video_url": video_url,
                "title": title,
                "thumbnail": thumbnail
            })

    except Exception as e:
        error_text = str(e)
        if "login" in error_text.lower() or "rate-limit" in error_text.lower():
            return jsonify({"error": "Instagram server IP-ni blokladı (Login tələb olunur). Cookies əlavə edilməlidir."}), 403
        return jsonify({"error": f"Texniki xəta: {error_text[:120]}"}), 500

if __name__ == '__main__':
    app.run(debug=True)
