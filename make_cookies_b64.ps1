# make_cookies_b64.ps1
# cookies.txt faylini yoxlayir. Duzgundursa, base64 metnini clipboard-a kopyalayir.
#
# Istifade:
#   powershell -ExecutionPolicy Bypass -File .\make_cookies_b64.ps1 -Path "C:\Users\ADINIZ\Downloads\cookies.txt"

param(
    [Parameter(Mandatory = $true)]
    [string]$Path
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    Write-Host "XETA: fayl tapilmadi: $Path" -ForegroundColor Red
    exit 1
}

$fullPath = (Resolve-Path -LiteralPath $Path).Path
$bytes = [IO.File]::ReadAllBytes($fullPath)
$text = [Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF)
$lines = $text -split "`r?`n"

$entries = New-Object System.Collections.Generic.List[string]
foreach ($ln in $lines) {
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

Write-Host "Cookie setirleri : $($entries.Count)"
Write-Host "Format sehv      : $bad"
Write-Host "sessionid var    : $hasSession"

if ($entries.Count -eq 0 -or $bad -gt 0 -or -not $hasSession) {
    Write-Host "XETA: cookies fayli duzgun deyil. Instagram-a daxil olub fayli yeniden export edin." -ForegroundColor Red
    exit 1
}

$b64 = [Convert]::ToBase64String($bytes)
Set-Clipboard -Value $b64
Write-Host "OK: base64 clipboard-a kopyalandi. Render-de IG_COOKIES_B64 deyerine yapisdirin." -ForegroundColor Green
