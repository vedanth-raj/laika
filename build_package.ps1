<#
.SYNOPSIS
  Builds dist\Pluto-Setup.zip, the installer you can share.

.DESCRIPTION
  Only a fixed list of files goes in (code, icon, extension, installer). Then every file is scanned for private
  data (API keys, email addresses, phone numbers, personal names) and the build fails if anything is found.
  Never shipped: me.md, jobs.json, gemini_key.txt, cache\, logs\, chrome-profile\, tests\, pluto-bridge-extension\config.js.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\build_package.ps1
#>
param(
    [string]$Version = "",
    [string]$Compiled = "$env:USERPROFILE\.nk\build",
    [switch]$Source
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Version) {  # the release number lives in VERSION (also the GitHub release tag: v<VERSION>)
    $vf = Join-Path $Root "VERSION"
    $Version = if (Test-Path $vf) { (Get-Content $vf -Raw).Trim() } else { Get-Date -Format "yyyy.MM.dd" }
}
$Inst = Join-Path $Root "installer"
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $Dist "Pluto-Setup"
$Zip = Join-Path $Dist "Pluto-Setup.zip"

$AppFiles = "assistant.py", "voice.py", "micguard.py", "apps.py", "overlay.py", "agent.py", "desktop.py",
            "bridge.py", "cdp.py", "control.py", "control.html", "sessions.py", "builder.py", "uia.py", "quick.py",
            "local_agent.py", "fastjobs.py", "chatsend.py", "ocr.py", "report.py", "timers.py", "routines.py", "tongues.py", "phone.py", "addons.py", "docs.py", "otherai.py",
            "research.py", "resume.py", "connectors.py", "onmac.py", "mac_desktop.py", "mac_system.py", "mac_parts.py", "mac_ui.py", "deskagent.py", "hands.py", "usage.py", "jobhunt.py", "checks.py", "eyes.py", "names.py", "place.py", "permits.py", "brains.py", "vault.py", "modelpick.py", "paths.py", "account.py", "onboard.html",
            "pluto.ico"
$ExtFiles = "manifest.json", "bg.js"
$InstAppFiles = "mac_app\launcher", "requirements.txt", "uninstall.ps1", "me.template.md", "pluto.icns"
$TopFiles = "setup.ps1", "Setup Pluto.cmd", "README.txt", "setup_mac.sh", "Setup Pluto (Mac).command"

# 1. Fresh staging folder (build output only)
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
if (Test-Path $Zip) { Remove-Item $Zip -Force }
New-Item -ItemType Directory -Force (Join-Path $Stage "app\pluto-bridge-extension") | Out-Null
foreach ($f in $AppFiles) { Copy-Item (Join-Path $Root $f) (Join-Path $Stage "app") }
foreach ($f in $ExtFiles) { Copy-Item (Join-Path $Root "pluto-bridge-extension\$f") (Join-Path $Stage "app\pluto-bridge-extension") }
foreach ($f in $InstAppFiles) { Copy-Item (Join-Path $Inst $f) (Join-Path $Stage "app") }
foreach ($f in $TopFiles) { Copy-Item (Join-Path $Inst $f) $Stage }
foreach ($to in $Stage, (Join-Path $Stage "app")) { Copy-Item (Join-Path $Root "LICENSE") (Join-Path $to "LICENSE.txt") }
[IO.File]::WriteAllText((Join-Path $Stage "app\VERSION"), $Version, (New-Object Text.UTF8Encoding $false))

# 2. Privacy check: private files must not be there, and no file may contain secrets or personal data
$problems = @()
$privateNames = "me.md", "gemini_key.txt", "config.js", "control_token.txt", "pluto_settings.json", "apps.json", "phone.json", "addons.json", "other_ai.json", "connectors.json", "jobs.json", "account.json", "pluto-cloud.yaml"
$files = Get-ChildItem $Stage -Recurse -File
foreach ($f in $files) {
    if ($privateNames -contains $f.Name) { $problems += "private file: $($f.FullName)" }
    if ($f.FullName -match '\\(logs|cache|chrome-profile|__pycache__|tests|history)\\') { $problems += "private folder: $($f.FullName)" }
}
$personal = 'C:\\Users\\[A-Za-z]'
$wordsFile = Join-Path $Root "private_words.txt"  # optional and git-ignored: your own names and words (one regex per line)
if (Test-Path $wordsFile) {
    $extra = @(Get-Content $wordsFile | Where-Object { $_.Trim() -and -not $_.StartsWith("#") } | ForEach-Object { $_.Trim() })
    if ($extra.Count) { $personal += "|" + ($extra -join "|") }
}
$patterns = [ordered]@{
    "API key"        = 'AQ\.[A-Za-z0-9_\-]{20,}|AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9]{20,}'
    "email address"  = '[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+\.[A-Za-z0-9.\-]*[A-Za-z]{2,}'
    "phone number"   = '\+91[\s\-]?\d{5}|\b[6-9]\d{9}\b'
    "personal data"  = $personal
}
foreach ($f in $files | Where-Object { $_.Extension -notin ".ico", ".icns", ".pyd", ".so" -and $_.Name -ne "launcher" }) {
    $text = [IO.File]::ReadAllText($f.FullName)
    foreach ($kind in $patterns.Keys) {
        foreach ($m in [regex]::Matches($text, $patterns[$kind])) {
            $problems += "$kind in $($f.Name): '$($m.Value)'"
        }
    }
}
foreach ($f in $files | Where-Object { $_.Extension -eq ".py" }) {
    $raw = [IO.File]::ReadAllBytes($f.FullName)
    if ($raw -contains 8) { $problems += "hidden backspace character in $($f.Name) (a broken \b)" }
    # every module of ours that a shipped file imports must be shipped too (else Pluto crashes on start)
    foreach ($m in [regex]::Matches([IO.File]::ReadAllText($f.FullName), '(?m)^\s*(?:import|from)\s+(\w+)')) {
        $mod = $m.Groups[1].Value + ".py"
        if ((Test-Path (Join-Path $Root $mod)) -and -not (Test-Path (Join-Path $Stage "app\$mod"))) {
            $problems += "$($f.Name) imports $mod, which isn't in the package (add it to `$AppFiles)"
        }
    }
}
if ($problems) {
    Write-Host "Build stopped: the package would contain private data." -ForegroundColor Red
    $problems | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
    exit 1
}

# 3. Zip it (by hand: Compress-Archive in Windows PowerShell 5.1 writes "\" in entry names, which breaks some unzip tools)
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
function Write-Zip([string]$To, $Entries) {  # Entries: name in the zip -> file. Scripts may run on a Mac (rwxr-xr-x)
    $stream = [IO.File]::Open($To, [IO.FileMode]::Create)
    $archive = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in $Entries.Keys) {
            $made = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $Entries[$name], $name, [IO.Compression.CompressionLevel]::Optimal)
            $made.ExternalAttributes = if ($name -match '\.(sh|command)$|/MacOS/[^/]+$') { 0x81ED0000 } else { 0x81A40000 }
        }
    } finally { $archive.Dispose(); $stream.Dispose() }
    # Windows writes "made on DOS" into each entry, and a Mac then ignores who may run what: say "made on Unix" instead
    $b = [IO.File]::ReadAllBytes($To)
    $end = $b.Length - 22
    while ([BitConverter]::ToUInt32($b, $end) -ne 0x06054b50) { $end-- }
    $at = [int][BitConverter]::ToUInt32($b, $end + 16)
    for ($i = [int][BitConverter]::ToUInt16($b, $end + 10); $i -gt 0; $i--) {
        if ([BitConverter]::ToUInt32($b, $at) -ne 0x02014b50) { throw "The zip's list of files isn't where it should be" }
        $b[$at + 5] = 3
        $at += 46 + [BitConverter]::ToUInt16($b, $at + 28) + [BitConverter]::ToUInt16($b, $at + 30) + [BitConverter]::ToUInt16($b, $at + 32)
    }
    [IO.File]::WriteAllBytes($To, $b)
}

# 4. For a Mac: "Install Pluto.app", everything inside it (before Windows .pyd files swap in)
$MacZip = Join-Path $Root "dist\Pluto-Mac.zip"
$plist = Join-Path $env:TEMP "pluto-Info.plist"
$xml = '<?xml version="1.0" encoding="UTF-8"?>' + "`n" + '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' + "`n" +
    '<plist version="1.0"><dict><key>CFBundleName</key><string>Install Pluto</string><key>CFBundleIdentifier</key><string>com.pluto.setup</string>' +
    '<key>CFBundleExecutable</key><string>install</string><key>CFBundleIconFile</key><string>pluto</string><key>CFBundlePackageType</key><string>APPL</string>' +
    "<key>CFBundleShortVersionString</key><string>$Version</string><key>CFBundleVersion</key><string>$Version</string>" +
    '<key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>' +
    '<key>LSMinimumSystemVersion</key><string>12.0</string></dict></plist>' + "`n"
[IO.File]::WriteAllText($plist, $xml, (New-Object Text.UTF8Encoding $false))
$in = "Install Pluto.app/Contents/"
$mac = [ordered]@{}
$mac[$in + "Info.plist"] = $plist
$mac[$in + "MacOS/install"] = Join-Path $Inst "mac_app\install"
$mac[$in + "Resources/pluto.icns"] = Join-Path $Inst "pluto.icns"
$mac[$in + "Resources/setup_mac.sh"] = Join-Path $Stage "setup_mac.sh"
$mac[$in + "Resources/LICENSE.txt"] = Join-Path $Stage "LICENSE.txt"
foreach ($f in $files | Where-Object { $_.FullName.StartsWith((Join-Path $Stage "app\")) }) {
    $mac[$in + "Resources/" + $f.FullName.Substring($Stage.Length + 1).Replace("\", "/")] = $f.FullName
}
Write-Zip $MacZip $mac
Remove-Item $plist -Force
$mkb = [math]::Round((Get-Item $MacZip).Length / 1KB)
Write-Host "Built $MacZip ($mkb KB), for a Mac." -ForegroundColor Green

# 5. For Windows: swap in Nuitka-compiled .pyd modules when available (no readable Python source ships)
$winMods = $AppFiles | Where-Object { $_ -like "*.py" -and $_ -notlike "mac_*.py" }
$allCompiled = (-not $Source) -and $Compiled -and (Test-Path $Compiled) -and
    (@($winMods | Where-Object {
        $pyd = Join-Path $Compiled ($_.Substring(0, $_.Length - 3) + ".cp312-win_amd64.pyd")
        (Test-Path $pyd) -and ((Get-Item $pyd).LastWriteTime -ge (Get-Item (Join-Path $Root $_)).LastWriteTime)
    }).Count -eq $winMods.Count)
if ($allCompiled) {
    Get-ChildItem (Join-Path $Stage "app\*.py") | Remove-Item -Force
    foreach ($m in $winMods) {
        Copy-Item (Join-Path $Compiled ($m.Substring(0, $m.Length - 3) + ".cp312-win_amd64.pyd")) (Join-Path $Stage "app")
    }
    $utf8 = New-Object Text.UTF8Encoding $false
    [IO.File]::WriteAllText((Join-Path $Stage "app\run.py"), "import assistant`r`nassistant.main()`r`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $Stage "app\run_control.py"), "import sys`r`nif '--open' not in sys.argv and '--handoff' not in sys.argv:`r`n    sys.argv.append('--open')`r`nimport control`r`ncontrol.main()`r`n", $utf8)
    Write-Host "Windows package uses $($winMods.Count) compiled .pyd modules (no source .py)." -ForegroundColor Cyan
    $files = Get-ChildItem $Stage -Recurse -File
}

$all = [ordered]@{}
foreach ($f in $files) { $all["Pluto-Setup/" + $f.FullName.Substring($Stage.Length + 1).Replace("\", "/")] = $f.FullName }
Write-Zip $Zip $all
$kb = [math]::Round((Get-Item $Zip).Length / 1KB)
Write-Host "Built $Zip ($kb KB, version $Version). Privacy check passed: $($files.Count) files, no private data." -ForegroundColor Green
$files | ForEach-Object { "  " + $_.FullName.Substring($Stage.Length + 1) }
