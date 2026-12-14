import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections import defaultdict, deque

from flask import Flask, after_this_request, request, send_file

app = Flask(__name__)

# Yalnız Instagram post / reel / tv linkləri qəbul olunur
INSTAGRAM_URL = re.compile(
    r"^https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv)/[\w-]+/?(?:\?.*)?$"
)

TIMEOUT_SEC = 240

# Açıq istifadə üçün sadə limit: hər IP üçün RATE_WINDOW saniyə ərzində ən çox RATE_LIMIT sorğu
RATE_LIMIT = 10
RATE_WINDOW = 15 * 60
_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def client_ip():
    # Render arxasında real IP X-Forwarded-For başlığındadır
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() or (request.remote_addr or "unknown")


def is_rate_limited(ip):
    now = time.time()
    with _hits_lock:
        q = _hits[ip]
        while q and now - q[0] > RATE_WINDOW:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return True
        q.append(now)
        return False
APP_DIR = os.path.dirname(os.path.abspath(__file__))


def read_cookie_text(path):
    """Faylı oxuyur, UTF-8 BOM-u silir, sətir sonlarını \\n-ə çevirir."""
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8", errors="replace")
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def inspect_cookie_text(text):
    """Yalnız sayları qaytarır: (cookie sətirləri, formatı səhv olanlar, sessionid var?).
    Cookie dəyərləri heç vaxt loglanmır."""
    entries = []
    for ln in text.split("\n"):
        if ln.startswith("#HttpOnly_"):
            entries.append(ln[len("#HttpOnly_"):])
        elif ln.strip() and not ln.startswith("#"):
            entries.append(ln)

    bad = 0
    has_session = False
    for entry in entries:
        fields = entry.split("\t")
        if len(fields) != 7:
            bad += 1
        elif fields[5] == "sessionid":
            has_session = True
    return len(entries), bad, has_session


def find_cookie_source():
    """Cookies mənbəyini tapır. Sıra:
    1) IG_COOKIES_B64 (base64 mətn, ən etibarlı üsul)
    2) IG_COOKIES_FILE və ya /etc/secrets/cookies.txt (Render Secret File)
    3) layihə qovluğunda cookies.txt (lokal işlətmə üçün)
    """
    b64 = os.environ.get("IG_COOKIES_B64", "").strip()
    if b64:
        try:
            path = os.path.join(tempfile.gettempdir(), "ig_cookies_source.txt")
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(b64))
            return path, "IG_COOKIES_B64"
        except Exception as exc:
            print(f"[startup] IG_COOKIES_B64 decode xətası: {exc}", flush=True)

    candidates = [
        os.environ.get("IG_COOKIES_FILE", ""),
        "/etc/secrets/cookies.txt",
        os.path.join(APP_DIR, "cookies.txt"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path, path
    return None, None


# Startup: cookies yoxlanışı (yalnız saylar loglanır)
COOKIE_SRC, COOKIE_LABEL = find_cookie_source()
COOKIES_OK = False

if COOKIE_SRC:
    try:
        total, bad, has_session = inspect_cookie_text(read_cookie_text(COOKIE_SRC))
        COOKIES_OK = total > 0 and bad == 0 and has_session
        print(f"[startup] cookies mənbəyi: {COOKIE_LABEL}", flush=True)
        print(
            f"[startup] cookies: {total} sətir, formatı səhv {bad}, "
            f"sessionid var: {has_session}",
            flush=True,
        )
    except Exception as exc:
        print(f"[startup] cookies faylı oxunmadı: {exc}", flush=True)
else:
    print(
        "[startup] DİQQƏT: cookies mənbəyi tapılmadı "
        "(IG_COOKIES_B64 / Secret File / cookies.txt).",
        flush=True,
    )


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
  <p style="font-size:13px;color:#666;margin-top:0">Yalnız öz məzmununuzu və ya icazə verilən məzmunu yükləyin. Limit: 15 dəqiqədə 10 link.</p>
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

    if is_rate_limited(client_ip()):
        return "Çox sorğu göndərmisiniz. 15 dəqiqə sonra yenidən cəhd edin.", 429

    if not COOKIES_OK:
        return (
            "Instagram cookies hazır deyil. Render-də IG_COOKIES_B64 dəyişənini yoxlayın "
            "və logda [startup] sətirlərinə baxın.",
            503,
        )

    workdir = tempfile.mkdtemp(prefix="igdl_")
    cookie_dir = tempfile.mkdtemp(prefix="igck_")

    @after_this_request
    def cleanup(response):
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(cookie_dir, ignore_errors=True)
        return response

    # gallery-dl orijinal faylı dəyişə bilməsin deyə işçi nüsxə ilə işləyirik
    cookie_copy = os.path.join(cookie_dir, "cookies.txt")
    with open(cookie_copy, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(read_cookie_text(COOKIE_SRC))

    cmd = [
        sys.executable, "-m", "gallery_dl",
        "-d", workdir,
        "--cookies", cookie_copy,
        url,
    ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return "Vaxt bitdi. Yenidən cəhd edin.", 504

    log = f"{proc.stderr or ''}\n{proc.stdout or ''}".strip()
    print(f"[download] returncode={proc.returncode} url={url}", flush=True)
    if log:
        print(f"[download] log: {log[-800:]}", flush=True)

    files = [
        os.path.join(root, name)
        for root, _, names in os.walk(workdir)
        for name in names
        if not name.endswith(".part")
    ]

    if not files:
        if re.search(r"\b40[13]\b", log) or "login" in log.lower():
            return (
                "Instagram bu cookies ilə girişi qəbul etmədi. Sessiya bitmiş ola bilər "
                "və ya Instagram Render serverini bloklamış ola bilər. "
                "Yeni cookies export edin, və ya kodu öz kompüterinizdə işlədin.",
                401,
            )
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
