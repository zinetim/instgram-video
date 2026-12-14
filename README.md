# Instagram Video & Foto Yükləyici

Instagram post, reel və IGTV linklərindən video və foto yükləyən sadə Flask tətbiqi.
Carousel (bir neçə fayl) postları avtomatik ZIP olaraq göndərilir.

## Strukturu

```
ig-downloader/
├── app.py            # Flask tətbiqi və yükləmə məntiqi
├── requirements.txt  # Python asılılıqları
├── render.yaml       # Render üçün konfiqurasiya
├── .gitignore        # Gizli faylları GitHub-a göndərmir
└── README.md
```

## Lokal işlətmə

```bash
pip install -r requirements.txt
python app.py
```

Brauzerdə `http://127.0.0.1:5000` açın.

## GitHub-a yükləmə

```bash
git clone https://github.com/zinetim/instgram-video.git
cd instgram-video
# bu ZIP-in içindəki faylları buraya kopyalayın
git add .
git commit -m "ilk versiya"
git push origin main
```

## Render-də deploy

1. [render.com](https://render.com) → **New → Web Service** → GitHub repozitoriyanızı seçin.
2. Repo kökündə `render.yaml` olduğu üçün ayarlar avtomatik gələcək.
   Əl ilə yazmaq istəsəniz:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 240`
3. **Create Web Service** basın.

`--timeout 240` vacibdir, əks halda uzun yükləmələr 30 saniyədə kəsilir.

## Instagram login tələb edərsə (cookies)

1. Brauzerdə ikinci (əsas olmayan) Instagram hesabına daxil olun.
2. "Get cookies.txt LOCALLY" kimi extension ilə `cookies.txt` faylını export edin.
3. Render → **Environment → Secret Files** bölməsində fayl adı `cookies.txt` olsun.
4. `IG_COOKIES_FILE` = `/etc/secrets/cookies.txt` (render.yaml-da artıq təyin olunub).
5. Servisi yenidən deploy edin.

`cookies.txt` heç vaxt GitHub-a commit edilməməlidir (`.gitignore`-da var).

## Problemlər

- **Yükləmə işləmir:** Render → **Manual Deploy → Clear build cache & deploy** edin.
  Instagram tez-tez dəyişdiyi üçün `gallery-dl` yeniləməsi lazım ola bilər.
- **İlk sorğu yavaşdır:** Free plan 15 dəqiqə istifadə olunmadıqda yuxuya gedir.
- **Açıq servis riski:** Linki olan hər kəs istifadə edə bilər. Şəxsi istifadə üçün parol və ya rate limit əlavə edin.

## Hüquqi qeyd

Yalnız öz məzmununuzu və ya şəxsi istifadə üçün məzmunu yükləyin.
Instagram-ın İstifadə Şərtləri başqalarının məzmununun yenidən paylaşılmasını məhdudlaşdırır.
