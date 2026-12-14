import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from flask import Flask, after_this_request, request, send_file

app = Flask(__name__)

# Yalnız Instagram post / reel / tv linkləri qəbul olunur
INSTAGRAM_URL = re.compile(
    r"^https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv)/[\w-]+/?(?:\?.*)?$"
)

# Ixtiyari: Instagram login tələb etdikdə cookies faylının yolu (Render Secret File)
COOKIES_FILE = os.environ.get("IG_COOKIES_FILE", "")

TIMEOUT_SEC = 240

PAGE = """<!doctype html>
<html lang="az">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instagram Yükləyici</title>
<style>
  body { font-family: system-ui, sans-serif; background: #fafafa; display: flex;
         justify-content: center; padding: 40px 16px; margin: 0; }
  .card { background: #fff; border: 1px solid #ddd; border-radius: 12px;
          padding: 24px; width: 100%; max-width: 520px; }
  input { width: 100%; padding: 12px; border: 1px solid #ccc; border-radius: 8px;
          font-size: 16px; box-sizing: border-box; }
  button { margin-top: 12px; width: 100%; padding: 12px; border: 0; border-radius: 8px;
           background: #e1306c; color: #fff; font-size: 16px; cursor: pointer; }
  button:disabled { opacity: .6; cursor: default; }
  #msg { margin-top: 12px; color: #555; font-size: 14px; white-space: pre-wrap; }
</style>
</head>
<body>
<div class="card">
  <h2>Instagram video və foto yüklə</h2>
  <form id="f">
    <input name="url" type="url" placeholder="https://www.instagram.com/reel/..." required>
    <button id="btn">Yüklə</button>
  </form>
  <div id="msg"></div>
</div>
<script>
const f = document.getElementById('f');
const btn = document.getElementById('btn');
const msg = document.getElementById('msg');

f.addEventListener('submit', async (e) => {
  e.preventDefault();
  btn.disabled = true;
  msg.textContent = 'Yüklənir, bir az gözləyin...';
  try {
    const res = await fetch('/download', { method: 'POST', body: new FormData(f) });
    if (!res.ok) throw new Error(await res.text());
    const blob = await res.blob();
    const cd = res.headers.get('Content-Disposition') || '';
    const m = cd.match(/filename="?([^";]+)"?/);
    const name = m ? m[1] : 'instagram_media';
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
    msg.textContent = 'Hazırdır!';
  } catch (err) {
    msg.textContent = 'Xəta: ' + err.message;
  } finally {
    btn.disabled = false;
  }
});
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return PAGE


@app.route("/download", methods=["POST"])
def download():
    url = request.form.get("url", "").strip()
    if not INSTAGRAM_URL.match(url):
        return "Yalnız instagram.com/p/, /reel/ və ya /tv/ linkləri qəbul olunur.", 400

    workdir = tempfile.mkdtemp(prefix="igdl_")

    cmd = [sys.executable, "-m", "gallery_dl", "-d", workdir]
    if COOKIES_FILE and os.path.isfile(COOKIES_FILE):
        cmd += ["--cookies", COOKIES_FILE]
    cmd.append(url)

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        shutil.rmtree(workdir, ignore_errors=True)
        return "Vaxt bitdi. Yenidən cəhd edin.", 504

    files = [
        os.path.join(root, name)
        for root, _, names in os.walk(workdir)
        for name in names
        if not name.endswith(".part")
    ]

    if not files:
        shutil.rmtree(workdir, ignore_errors=True)
        log = (proc.stderr or proc.stdout or "").strip()
        return f"Media yüklənmədi. Log: {log[-400:]}", 422

    if len(files) == 1:
        path, filename = files[0], os.path.basename(files[0])
    else:
        # Carousel: bir neçə fayl varsa ZIP-ə yığırıq
        path = os.path.join(workdir, "instagram_media.zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
            for f in files:
                zf.write(f, arcname=os.path.basename(f))
        filename = "instagram_media.zip"

    @after_this_request
    def cleanup(response):
        shutil.rmtree(workdir, ignore_errors=True)
        return response

    return send_file(path, as_attachment=True, download_name=filename)


if __name__ == "__main__":
    app.run(debug=True)
