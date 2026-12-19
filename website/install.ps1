# Pluto for Windows, with one line in Terminal or PowerShell:
#   irm https://main.dawsg4yjdurrr.amplifyapp.com/install.ps1 | iex
#
# It does what you'd do by hand: downloads PlutoSetup.exe from Pluto's GitHub page, checks that it's exactly the file that was
# published (its SHA-256 fingerprint, read from Pluto's website), and opens it. Nothing is installed before you press Install in
# its window. No administrator rights.
# (Why there's no "Windows protected your PC" this way: Windows asks that about files a web browser downloaded.)
& {
    $ErrorActionPreference = "Stop"
    $site = if ($env:PLUTO_SITE) { $env:PLUTO_SITE } else { "https://main.dawsg4yjdurrr.amplifyapp.com" }
    try {
        if ($env:OS -ne "Windows_NT") { throw "this line is for Windows. For a Mac, see $site" }
        if (-not [Environment]::Is64BitOperatingSystem) { throw "it needs 64-bit Windows 10 or 11." }
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = "SilentlyContinue"   # (its bar makes the download many times slower)

        Write-Host "Getting Pluto..."
        $list = (New-Object Net.WebClient).DownloadString("$site/latest.txt")
        $version = if ($list -match '(?m)^version (\d+(?:\.\d+)+)\s*$') { $Matches[1] } else { "" }
        $want = if ($list -match '(?m)^PlutoSetup\.exe ([0-9a-f]{64})\s*$') { $Matches[1] } else { "" }
        if (-not $version -or -not $want) { throw "the website didn't say which version is the newest. Please try again later." }

        $from = if ($env:PLUTO_FROM) { $env:PLUTO_FROM } else { "https://github.com/vedanth-raj/Pluto/releases/download/v$version" }
        $dir = Join-Path ([IO.Path]::GetTempPath()) ("pluto-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
        New-Item -ItemType Directory -Force $dir | Out-Null
        $file = Join-Path $dir "PlutoSetup.exe"
        Invoke-WebRequest -UseBasicParsing -Uri "$from/PlutoSetup.exe" -OutFile $file
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $want) {
            throw "the download isn't the file that was published, so it wasn't opened. Please try again."
        }
        Write-Host "Pluto $version is here, and checked. Opening its installer..."
        Start-Process -FilePath $file
        Write-Host "Go on in its window. You can close this one."
    } catch {
        Write-Host "Pluto: $($_.Exception.Message)" -ForegroundColor Red
    }
}
