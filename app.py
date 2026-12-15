from flask import Flask, render_template, request, jsonify
import yt_dlp

app = Flask(__name__)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/get_video', methods=['POST'])
def get_video():
    data = request.get_json()
    url = data.get('url')

    if not url or "instagram.com" not in url:
        return jsonify({"error": "Zəhmət olmasa düzgün Instagram linki daxil edin."}), 400

    ydl_opts = {
        'format': 'best',
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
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
        return jsonify({"error": f"Xəta baş verdi: Link etibarsızdır və ya bloklanıb."}), 500

if __name__ == '__main__':
    app.run(debug=True)
