import base64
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

# Render Secret File yolu. Env var təyin olunmayıbsa defolt olaraq bu yol götürülür.
COOKIES_FILE = os.environ.get("IG_COOKIES_FILE") or "/etc/secrets/cookies.txt"

# Alternativ üsul: cookies.txt-in base64 kodlaşdırılmış məzmunu IG_COOKIES_B64 env dəyişənində.
# Varsa, startup zamanı /tmp-də cookies.txt yaradılır və o istifadə olunur.
COOKIES_B64 = os.environ.get("IG_COOKIES_B64", "").strip()
if COOKIES_B64:
    try:
        _runtime_cookies = os.path.join(tempfile.gettempdir(), "ig_cookies.txt")
        with open(_runtime_cookies, "wb") as fh:
            fh.write(base64.b64decode(COOKIES_B64))
        COOKIES_FILE = _runtime_cookies
    except Exception as exc:
        print(f"[startup] IG_COOKIES_B64 decode xətası: {exc}", flush=True)

TIMEOUT_SEC = 240


def cookies_ready():
    return bool(COOKIES_FILE) and os.path.isfile(COOKIES_FILE)


def inspect_cookies(path):
    """Yalnız sayları qaytarır: (cookie sətirləri, formatı səhv olanlar, sessionid var?).
    Cookie dəyərləri heç vaxt loglanmır."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        raw_lines = [ln.rstrip("\r\n") for ln in fh]

    entries = []
    for ln in raw_lines:
        if ln.startswith("#HttpOnly_"):
            ln = ln[len("#HttpOnly_"):]
        elif not ln.strip() or ln.startswith("#"):
            continue
        entries.append(ln)

    bad = [ln for ln in entries if ln.count("\t") != 6]
    has_session = any(
        ln.split("\t")[5] == "sessionid" for ln in entries if ln.count("\t") == 6
    )
    return len(entries), len(bad), has_session


# Startup zamanı Render logunda görünən diaqnostika
print(
    f"[startup] IG_COOKIES_FILE env={os.environ.get('IG_COOKIES_FILE')!r}, "
    f"istifadə olunan yol={COOKIES_FILE}",
    flush=True,
)
if os.path.isdir("/etc/secrets"):
    print(f"[startup] /etc/secrets məzmunu: {os.listdir('/etc/secrets')}", flush=True)
else:
    print("[startup] /etc/secrets qovluğu yoxdur. Secret File əlavə olunmayıb.", flush=True)

if cookies_ready():
    print("[startup] Instagram cookies tapıldı.", flush=True)
    try:
        total, bad, has_session = inspect_cookies(COOKIES_FILE)
        print(
            f"[startup] cookies: {total} sətir, formatı səhv {bad}, "
            f"sessionid var: {has_session}",
            flush=True,
        )
    except Exception as exc:
        print(f"[startup] cookies faylı oxunmadı: {exc}", flush=True)
else:
    print("[startup] DİQQƏT: cookies faylı tapılmadı. Instagram 401 verə bilər.", flush=True)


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
    cookie_dir = tempfile.mkdtemp(prefix="igck_")

    @after_this_request
    def cleanup(response):
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(cookie_dir, ignore_errors=True)
        return response

    cmd = [sys.executable, "-m", "gallery_dl", "-d", workdir]

    if cookies_ready():
        # Secret File-ı olduğu kimi saxlamaq üçün nüsxəsi ilə işləyirik
        cookie_copy = os.path.join(cookie_dir, "cookies.txt")
        shutil.copyfile(COOKIES_FILE, cookie_copy)
        cmd += ["--cookies", cookie_copy]

    cmd.append(url)

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return "Vaxt bitdi. Yenidən cəhd edin.", 504

    log = (proc.stderr or proc.stdout or "").strip()
    print(f"[download] url={url} returncode={proc.returncode}", flush=True)
    if log:
        print(f"[download] log: {log[-800:]}", flush=True)

    files = [
        os.path.join(root, name)
        for root, _, names in os.walk(workdir)
        for name in names
        if not name.endswith(".part")
    ]

    if not files:
        if "401" in log or "403" in log or "login" in log.lower():
            if cookies_ready():
                msg = (
                    "Instagram cookies-i qəbul etmədi. Sessiya bitmiş ola bilər "
                    "və ya Instagram bu serveri bloklamış ola bilər. "
                    "cookies.txt faylını yenidən export edib Render-də yeniləyin."
                )
            else:
                msg = (
                    "Instagram giriş tələb edir, amma cookies faylı tapılmadı. "
                    "Render → Environment → Secret Files-da cookies.txt olduğunu "
                    "və IG_COOKIES_FILE = /etc/secrets/cookies.txt olduğunu yoxlayın."
                )
            return msg, 401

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

    return send_file(path, as_attachment=True, download_name=filename)


if __name__ == "__main__":
    app.run(debug=True)
