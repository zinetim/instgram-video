# Instagram Video & Foto Yükləyici

Instagram post, reel və IGTV linklərindən video və foto yükləyən Flask tətbiqi.
Carousel postlarda bütün fayllar ZIP olaraq göndərilir.

## Fayllar

```
ig-downloader/
├── app.py                        # Flask tətbiqi
├── requirements.txt              # flask, gunicorn, gallery-dl
├── render.yaml                   # Render Blueprint (yalnız Blueprint ilə yaradanda işləyir)
├── make_cookies_from_values.ps1  # Tövsiyə olunan: DevTools dəyərlərindən cookies yaradır (Windows)
├── make_cookies_b64.ps1          # Hazır cookies.txt faylını yoxlayır (Windows)
├── .gitignore                    # cookies.txt GitHub-a getmir
└── README.md
```

## 1. Cookies hazırlamaq (Windows)

**Terminal istəmirsinizsə:** `cookies_hazirla.html` faylını brauzerdə açın (ikiklik basın). Dəyərləri xanalara yapışdırın, **Yoxla və hazırla** basın, sonra **Kopyala** basın. Səhifə yalnız öz kompüterinizdə işləyir və heç bir yerə məlumat göndərmir.

Aşağıdakı PowerShell üsulu eyni işi terminal ilə edir.

1. Chrome və ya Edge-də instagram.com açın və hesaba daxil olun (feed görünməlidir).
2. **F12 → Application → Cookies → https://www.instagram.com** bölməsinə keçin.
3. Cədvəldə bu adları tapın və **Value** sütunundan dəyəri kopyalayın:
   - `sessionid` (mütləq)
   - `csrftoken` (mütləq)
   - `ds_user_id` (mütləq)
   - `mid`, `ig_did` (varsa, tövsiyə olunur)
4. Layihə qovluğunda PowerShell açın:

```powershell
powershell -ExecutionPolicy Bypass -File .\make_cookies_from_values.ps1
```

5. Skript soruşduqda dəyərləri yapışdırın. Hamısı düzgündürsə, `cookies.txt` yaradılır və base64 mətni clipboard-a kopyalanır.

Cookies-i heç vaxt chat-ə, GitHub-a və ya screenshot-a qoymayın.

## 2. Render-də quraşdırmaq

1. Servis → **Environment → Environment Variables → Add Environment Variable**
   - **Key:** `IG_COOKIES_B64`
   - **Value:** clipboard-dakı mətn (Ctrl+V)
2. **Save Changes**. Render yenidən deploy edəcək.
3. Köhnə Secret File və `IG_COOKIES_FILE` varsa, silin. `IG_COOKIES_B64` onlardan üstündür.
4. Logda bu sətirləri görməlisiniz:

```
[startup] cookies mənbəyi: IG_COOKIES_B64
[startup] cookies: 5 sətir, formatı səhv 0, sessionid var: True
```

Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 240 --workers 1 --threads 4`

`--threads 4` sayəsində eyni anda bir neçə nəfər yükləyə bilir.

## 3. Lokal işlətmək (Render 401 verərsə)

Instagram bəzən Render-in serverini bloklayır. Cookies düzgündürsə (logda `formatı səhv 0`, `sessionid var: True`), bu halda kodu öz kompüterinizdə işlədin:

```powershell
pip install -r requirements.txt
python app.py
```

Brauzerdə `http://127.0.0.1:5000` açın. Tətbiq layihə qovluğundakı `cookies.txt`-i avtomatik tapır.

## Problemlər

| Log və ya mesaj | Səbəb və həll |
|---|---|
| `cookies mənbəyi: /etc/secrets/cookies.txt` | `IG_COOKIES_B64` Render-də təyin olunmayıb. 2-ci bölməni təkrarlayın. |
| `sessionid var: False` | Cookies-də Instagram sessiyası yoxdur. Daxil olub dəyərləri yenidən kopyalayın. |
| `formatı səhv` 0-dan böyükdür | Dəyərlər səhv kopyalanıb. Skripti yenidən işlədin. |
| 503 `cookies hazır deyil` | Yuxarıdakı sətirlərdən biri var. Logda `[startup]` sətirlərinə baxın. |
| 401 `Instagram bu cookies ilə girişi qəbul etmədi` | Sessiya bitib və ya Render IP-si bloklanıb. Dəyərləri yenidən kopyalayın, olmasa lokal işlədin. |

## Hamı üçün açıq istifadə

Linki hamıya paylaşmaq üçün bunları edin:

1. **Şəxsi hesabınızı istifadə etməyin.** Instagram-da ayrıca, ehtiyat hesab açın və cookies-i yalnız o hesabdan alın. Çünki hər istifadəçinin sorğusu həmin hesab üzərindən gedir və hesab bloklana bilər.
2. Ehtiyat hesaba **Incognito / InPrivate** pəncərəsində daxil olun, F12 ilə dəyərləri kopyalayın, `cookies_hazirla.html` ilə `IG_COOKIES_B64`-ü hazırlayın, sonra pəncərəni bağlayın.
3. Render-də Start Command-ın `--threads 4` ilə olduğunu yoxlayın.
4. Linki paylaşın.

Tətbiqdə artıq var:
- **Limit:** hər IP üçün 15 dəqiqədə 10 sorğu (`RATE_LIMIT`, `RATE_WINDOW` dəyişənləri ilə dəyişdirilə bilər).
- **Fayllar serverdə saxlanılmır:** yükləmədən sonra müvəqqəti fayllar silinir.
- **Yalnız Instagram linkləri** qəbul olunur.

Məhdudiyyətlər:
- Free plan 15 dəqiqə istifadə olunmasa yuxuya gedir, ilk sorğu bir dəqiqəyə qədər gecikə bilər.
- Instagram Render serverinin IP-sini bloklaya bilər. Bu halda ya tətbiqi kompüterdə işlətmək, ya da ödənişli yükləmə API-si istifadə etmək lazım gələcək.
- Heç bir pulsuz həll tam zəmanətli deyil. Instagram qaydaları dəyişdikcə tətbiq dayana bilər.

## Təhlükəsizlik

- `cookies.txt` və `IG_COOKIES_B64` dəyəri hesaba giriş açarıdır. Heç vaxt GitHub-a, chat-ə və ya screenshot-a qoymayın.
- Yanlış paylaşdınızsa, həmin Instagram hesabından çıxın, şifrəni dəyişin və yenidən daxil olub dəyərləri alın.
- Yalnız öz məzmununuzu və ya şəxsi istifadə üçün məzmunu yükləyin.
