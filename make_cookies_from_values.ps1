# make_cookies_from_values.ps1
# Chrome/Edge DevTools-dan kopyalanmis Instagram cookie deyerlerinden duzgun cookies.txt yaradir,
# yoxlayir ve base64 metnini clipboard-a kopyalayir.
#
# Istifade (layihe qovlugunda PowerShell acin):
#   powershell -ExecutionPolicy Bypass -File .\make_cookies_from_values.ps1

$ErrorActionPreference = "Stop"

# Cookie-nin bitme tarixi (2033). 0 yazsaq, Python cookie-ni etibarsiz sayir.
$expiry = "2000000000"

function Read-Value([string]$Name, [bool]$Required) {
    while ($true) {
        $v = (Read-Host $Name).Trim()
        if ($v -match '\s') {
            Write-Host "XETA: deyerde bosluq ve ya yeni setir ola bilmez. Yeniden kopyalayin." -ForegroundColor Red
            continue
        }
        if ($Required -and $v -eq "") {
            Write-Host "XETA: $Name mutlaqdir." -ForegroundColor Red
            continue
        }
        return $v
    }
}

function New-CookieLine([string]$Name, [string]$Value, [string]$Prefix) {
    return $Prefix + ".instagram.com" + "`t" + "TRUE" + "`t" + "/" + "`t" + "TRUE" + "`t" + $expiry + "`t" + $Name + "`t" + $Value
}

Write-Host "Chrome/Edge-de instagram.com-a daxil olun, F12 -> Application -> Cookies -> https://www.instagram.com" -ForegroundColor Cyan
Write-Host "Asagidaki deyerleri Value sutunundan kopyalayib buraya yapisdirin (sag klik = yapisdir)." -ForegroundColor Cyan
Write-Host ""

$sessionId = Read-Value "sessionid" $true
$csrfToken = Read-Value "csrftoken" $true
$dsUserId  = Read-Value "ds_user_id" $true
$mid       = Read-Value "mid (bos buraxmaq olar)" $false
$igDid     = Read-Value "ig_did (bos buraxmaq olar)" $false

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add("# Netscape HTTP Cookie File")
$lines.Add((New-CookieLine "sessionid" $sessionId "#HttpOnly_"))
$lines.Add((New-CookieLine "csrftoken" $csrfToken ""))
$lines.Add((New-CookieLine "ds_user_id" $dsUserId ""))
if ($mid -ne "")   { $lines.Add((New-CookieLine "mid" $mid "")) }
if ($igDid -ne "") { $lines.Add((New-CookieLine "ig_did" $igDid "")) }

$outPath = Join-Path (Get-Location).Path "cookies.txt"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText($outPath, (($lines -join "`n") + "`n"), $utf8NoBom)

# Yaradilan fayli yoxlayiriq
$bytes = [IO.File]::ReadAllBytes($outPath)
$text = [Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF)
$entries = New-Object System.Collections.Generic.List[string]
foreach ($ln in ($text -split "`r?`n")) {
    if ($ln.StartsWith("#HttpOnly_")) {
        $entries.Add($ln.Substring(10))
    }
    elseif ($ln.Trim() -ne "" -and -not $ln.StartsWith("#")) {
        $entries.Add($ln)
    }
}

$bad = 0
$hasSession = $false
foreach ($e in $entries) {
    $f = $e -split "`t"
    if ($f.Count -ne 7) {
        $bad++
    }
    elseif ($f[5] -eq "sessionid") {
        $hasSession = $true
    }
}

Write-Host ""
Write-Host "Cookie setirleri : $($entries.Count)"
Write-Host "Format sehv      : $bad"
Write-Host "sessionid var    : $hasSession"

if ($entries.Count -eq 0 -or $bad -gt 0 -or -not $hasSession) {
    Write-Host "XETA: yaradilan fayl duzgun deyil. Deyerleri yeniden yoxlayin." -ForegroundColor Red
    exit 1
}

$b64 = [Convert]::ToBase64String($bytes)
Set-Clipboard -Value $b64
Write-Host "OK: cookies.txt yaradildi ve base64 clipboard-a kopyalandi." -ForegroundColor Green
Write-Host "Render-de IG_COOKIES_B64 deyerine yapisdirin (Ctrl+V)." -ForegroundColor Green
