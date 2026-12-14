# Instagram Video & Foto Yükləyici

Instagram post, reel və IGTV linklərindən video və foto yükləyən Flask tətbiqi.
Carousel postlarda bütün fayllar ZIP olaraq göndərilir.

## Fayllar

```
ig-downloader/
├── app.py                  # Flask tətbiqi
├── requirements.txt        # flask, gunicorn, gallery-dl
├── render.yaml             # Render Blueprint (yalnız Blueprint ilə yaradanda işləyir)
├── make_cookies_b64.ps1    # cookies.txt-i yoxlayır və base64 yaradır (Windows)
├── .gitignore              # cookies.txt və s. GitHub-a getmir
└── README.md
```

## 1. Cookies hazırlamaq (Windows)

1. Chrome və ya Edge-də Instagram-a daxil olun. Feed-iniz görünməlidir.
2. **"Get cookies.txt LOCALLY"** extension ilə instagram.com üçün **Export** edin və faylı yükləyin (kopyalamayın).
3. Həmin brauzerdə Instagram-dan çıxmayın.
4. Layihə qovluğunda PowerShell açın:

```powershell
powershell -ExecutionPolicy Bypass -File .\make_cookies_b64.ps1 -Path "C:\Users\SİZİN_ADINIZ\Downloads\cookies.txt"
```

Skript faylı yoxlayır. Hamısı düzgündürsə, base64 mətni clipboard-a kopyalanır. Səhv varsa, Render-ə heç nə göndərilmir və səbəb göstərilir.

## 2. Render-də quraşdırmaq

1. Servisi açın → **Environment → Environment Variables → Add Environment Variable**.
   - **Key:** `IG_COOKIES_B64`
   - **Value:** clipboard-dakı mətn (Ctrl+V)
2. **Save Changes**. Render yenidən deploy edəcək.
3. Logda bu sətirləri görməlisiniz:

```
[startup] cookies mənbəyi: IG_COOKIES_B64
[startup] cookies: N sətir, formatı səhv 0, sessionid var: True
```

Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 240`

## 3. Lokal işlətmək (Render 401 verərsə)

Instagram bəzən Render-in serverini bloklayır. Bu halda kodu öz kompüterinizdə işlədin:

```powershell
pip install -r requirements.txt
copy "C:\Users\SİZİN_ADINIZ\Downloads\cookies.txt" .\cookies.txt
python app.py
```

Brauzerdə `http://127.0.0.1:5000` açın. Tətbiq layihə qovluğundakı `cookies.txt`-i avtomatik tapır.

## Problemlər

| Mesaj | Səbəb və həll |
|---|---|
| `cookies mənbəyi tapılmadı` | `IG_COOKIES_B64` təyin olunmayıb. 1-ci bölməni təkrarlayın. |
| `sessionid var: False` | Cookies-də Instagram sessiyası yoxdur. Daxil olub yenidən export edin. |
| `formatı səhv` 0-dan böyükdür | Fayl səhv export olunub. Yenidən export edin və skripti işlədin. |
| 401 `Instagram bu cookies ilə girişi qəbul etmədi` | Sessiya bitib və ya Render IP-si bloklanıb. Yenidən export edin, olmasa lokal işlədin. |

## Təhlükəsizlik

- `cookies.txt` və `IG_COOKIES_B64` dəyəri hesaba giriş açarıdır. Heç vaxt GitHub-a, chat-ə və ya screenshot-a qoymayın.
- Yanlış paylaşdınızsa, həmin Instagram hesabından çıxın, şifrəni dəyişin və yenidən export edin.
- Yalnız öz məzmununuzu və ya şəxsi istifadə üçün məzmunu yükləyin.
