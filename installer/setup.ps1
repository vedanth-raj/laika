<#
.SYNOPSIS
  Installs Pluto, the always-on voice assistant for Windows.

.DESCRIPTION
  1. Checks this PC (RAM, graphics memory, free disk) and picks the best offline brain for it.
  2. Gets a small Python just for Pluto (and Microsoft's Visual C++ runtime, if this PC doesn't have it).
  3. Copies Pluto into its own folder (default %LOCALAPPDATA%\Pluto) with its own Python environment.
  4. Downloads the voice (Kokoro) and the speech models (Whisper). The offline brain comes later, from Pluto itself, if you want it.
  5. Adds Desktop and Start menu shortcuts (Pluto, Pluto Control) and, if you want, starts Pluto with Windows.

  Run it again at any time to repair or update; your settings are kept.

.EXAMPLE
  .\setup.ps1 -DryRun            # only show what would happen on this PC
  .\setup.ps1 -Model qwen3.5:2b  # also get this offline brain now
#>
param(
    [switch]$DryRun,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Pluto"),
    [ValidateSet("", "qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b")][string]$Model = "",
    [string]$Name = "",
    [switch]$Yes,          # no questions: accept the defaults
    [switch]$NoShortcuts,
    [switch]$NoStartup,
    [switch]$NoLaunch,
    [switch]$SkipModel,    # do not download the offline brain now
    [switch]$Ui,           # run by PlutoSetup.exe, which shows a window: no questions, and progress as lines for it to read
    [switch]$Simulate      # with -Ui: only pretend (to look at the window; nothing is installed)
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppSrc = Join-Path $Here "app"
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
$App = Join-Path $InstallDir "app"
$Venv = Join-Path $InstallDir "venv"
$Kokoro = Join-Path $InstallDir "models\kokoro"
$KokoroUrl = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
$Sizes = [ordered]@{ "qwen3.5:0.8b" = 1.4; "qwen3.5:2b" = 2.7; "qwen3.5:4b" = 3.4; "qwen3.5:9b" = 6.6 }  # download, GB
$BaseNeedGB = 2.5  # Python packages + speech models + voice
$LogFile = Join-Path $env:TEMP "pluto-setup.log"
# Pluto's speech packages exist for ordinary 64-bit (x64) Python only: not for 32-bit, nor for ARM (there x64 runs too)
$IsX64 = "import sys, sysconfig; print(sys.executable if sysconfig.get_platform() == 'win-amd64' else '')"
$VcName = "the Microsoft Visual C++ runtime"
$VcLink = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

if ($Ui) {  # the answers come from the window
    $Yes = $true
    if (-not $Name -and $env:PLUTO_NAME) { $Name = $env:PLUTO_NAME }
    try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}
}

# ---------------------------------------------------------------- helpers
function Send-Ui($What) {
    # One line for the window: {"step": "voice"}, {"pct": 40}, {"watch": file, "total": bytes}, {"info": ...}, {"error": ...}
    if ($Ui) { [Console]::Out.WriteLine("@@PLUTO " + ($What | ConvertTo-Json -Compress -Depth 4)); [Console]::Out.Flush() }
}
function Write-Info([string]$Text, [string]$Color = "Gray") { Write-Host $Text -ForegroundColor $Color }
function Write-Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }

function Read-YesNo([string]$Question, [string]$Default = "Y") {
    if ($Yes -or $DryRun) { return ($Default -eq "Y") }
    $hint = if ($Default -eq "Y") { "Y/n" } else { "y/N" }
    $a = Read-Host "$Question ($hint)"
    if ([string]::IsNullOrWhiteSpace($a)) { $a = $Default }
    return $a.Trim().ToLower().StartsWith("y")
}

function Write-Utf8File([string]$Path, [string]$Text) {
    # UTF-8 without BOM: Python's json reader rejects the BOM that Windows PowerShell adds.
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding $false))
}

function Update-SessionPath {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Invoke-Tool([string]$Exe, [string[]]$ArgList, [string]$What) {
    # Native tools print progress on stderr; that must not count as a failure. The exit code decides.
    $ErrorActionPreference = "Continue"
    & $Exe @ArgList
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE). Details: $LogFile" }
}

function Get-PcSpec {
    $cs = Get-CimInstance Win32_ComputerSystem
    $ram = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    $vram = 0.0
    $gpu = "no dedicated graphics card found"
    try {  # nvidia-smi gives the real size (Win32_VideoController stops counting at 4 GB)
        $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
        if ($smi) {
            $ErrorActionPreference = "Continue"
            $line = & $smi.Source --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1
            $ErrorActionPreference = "Stop"
            if ($line -and $line.Contains(",")) {
                $parts = $line.Split(",")
                $gpu = $parts[0].Trim()
                $vram = [math]::Round([double]$parts[1].Trim() / 1024, 1)
            }
        }
    } catch { $ErrorActionPreference = "Stop" }
    if ($vram -eq 0) {  # other cards: the display driver records its memory size in the registry
        $class = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        foreach ($k in (Get-ChildItem $class -ErrorAction SilentlyContinue)) {
            try {
                $p = Get-ItemProperty $k.PSPath -ErrorAction Stop
                $bytes = $p."HardwareInformation.qwMemorySize"
                if ($bytes -is [long] -or $bytes -is [int] -or $bytes -is [uint64]) {
                    $gb = [math]::Round([double]$bytes / 1GB, 1)
                    if ($gb -gt $vram) { $vram = $gb; $gpu = $p.DriverDesc }
                }
            } catch {}
        }
    }
    $root = [IO.Path]::GetPathRoot($InstallDir)
    $free = [math]::Round((New-Object IO.DriveInfo $root).AvailableFreeSpace / 1GB, 1)
    [pscustomobject]@{ RamGB = $ram; VramGB = $vram; Gpu = $gpu; FreeGB = $free; Drive = $root }
}

function Test-HaveModel([string]$Model) {
    # Is this offline brain on the PC already? (Ollama's own list of what it has downloaded)
    $dirs = @($env:OLLAMA_MODELS, (Join-Path $env:USERPROFILE ".ollama\models")) | Where-Object { $_ }
    if ($old -and $old.ollama_models) { $dirs += [string]$old.ollama_models }
    $name, $tag = $Model.Split(":")
    foreach ($d in $dirs) { if (Test-Path (Join-Path $d "manifests\registry.ollama.ai\library\$name\$tag")) { return $true } }
    return $false
}

function Get-BaseNeed([bool]$GpuEars) {
    # The disk space everything but the offline brain still needs: what an earlier setup already downloaded isn't counted
    # again (an update is only a few MB)
    $need = 0.5
    if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\faster_whisper")) -or -not (Test-Path (Join-Path $Kokoro "kokoro-v1.0.onnx"))) { $need = $BaseNeedGB }
    $turbo = Get-ChildItem (Join-Path $env:USERPROFILE ".cache\huggingface\hub") -Filter "models--*faster-whisper-large-v3-turbo" -Directory -ErrorAction SilentlyContinue
    if ($GpuEars -and -not $turbo) { $need += 1.7 }  # the accurate speech model for the graphics card (Pluto gets it later, by itself)
    return $need
}

function Select-BestModel($Spec) {
    # Speed matters for a voice assistant: pick the biggest brain this PC runs at a comfortable speed.
    if ($Spec.VramGB -ge 7.5 -and $Spec.RamGB -ge 15) {
        $pick = "qwen3.5:9b"; $why = "graphics card with $($Spec.VramGB) GB"
    } elseif (($Spec.VramGB -ge 3.5 -and $Spec.RamGB -ge 7.5) -or $Spec.RamGB -ge 11.5) {
        $pick = "qwen3.5:4b"; $why = "$($Spec.RamGB) GB RAM" + $(if ($Spec.VramGB -ge 3.5) { " and a $($Spec.VramGB) GB graphics card" } else { "" })
    } elseif ($Spec.RamGB -ge 7.5) {
        $pick = "qwen3.5:2b"; $why = "$($Spec.RamGB) GB RAM"
    } else {
        $pick = "qwen3.5:0.8b"; $why = "$($Spec.RamGB) GB RAM (small and fast)"
    }
    $names = @($Sizes.Keys)
    $i = [array]::IndexOf($names, $pick)
    while ($i -gt 0 -and -not (Test-HaveModel $names[$i]) -and $Spec.FreeGB -lt ($Sizes[$names[$i]] + $BaseNeedGB + 1)) { $i-- }
    if ($names[$i] -ne $pick) { $why += ", made smaller to fit the $($Spec.FreeGB) GB free disk" }
    [pscustomobject]@{ Model = $names[$i]; Why = $why; SizeGB = $Sizes[$names[$i]] }
}

function Test-VcRuntime {
    # Whisper (Pluto's ears) and the voice are built with Microsoft's Visual C++, and neither they nor Python bring its
    # runtime along. Most PCs have it from another program, a fresh one may not; versions before 14.40 are too old.
    foreach ($k in "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64", "HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64") {
        $r = Get-ItemProperty $k -ErrorAction SilentlyContinue
        if ($r -and $r.Installed -eq 1 -and ($r.Major -gt 14 -or ($r.Major -eq 14 -and $r.Minor -ge 40))) { return $true }
    }
    return $false
}

function Test-Speech {
    # Do the speech libraries load on this PC?
    $ErrorActionPreference = "Continue"
    & $vpy -c "import ctranslate2, onnxruntime" 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Find-Ffmpeg {
    $c = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $links = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\ffmpeg.exe"
    if (Test-Path $links) { return $links }
    $pkg = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Filter "Gyan.FFmpeg*" -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ChildItem $_.FullName -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue } | Select-Object -First 1
    if ($pkg) { return $pkg.FullName }
    return $null
}

function Find-Ollama {
    $exe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $exe) { return $exe }
    $c = Get-Command ollama -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    return $null
}

function Test-OllamaUp {
    try { Invoke-WebRequest "http://127.0.0.1:11434/api/version" -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

function Receive-Model([string]$Model) {
    # The offline brain through Ollama's own service, which says how far it is (for the window). False: use "ollama pull".
    try {
        $req = [Net.HttpWebRequest]::Create("http://127.0.0.1:11434/api/pull")
        $req.Method = "POST"; $req.ContentType = "application/json"; $req.Timeout = 60000; $req.ReadWriteTimeout = 300000
        $body = [Text.Encoding]::UTF8.GetBytes((@{ model = $Model; stream = $true } | ConvertTo-Json -Compress))
        $s = $req.GetRequestStream(); $s.Write($body, 0, $body.Length); $s.Close()
        $read = New-Object IO.StreamReader($req.GetResponse().GetResponseStream())
        $parts = @{}; $last = -1; $ok = $false
        while ($null -ne ($line = $read.ReadLine())) {
            $m = $line | ConvertFrom-Json
            if ($m.error) { return $false }
            if ($m.status -eq "success") { $ok = $true }
            if ($m.digest -and $m.total) {
                $parts[$m.digest] = @([double]$m.completed, [double]$m.total)
                $done = 0.0; $all = 0.0
                foreach ($p in $parts.Values) { $done += $p[0]; $all += $p[1] }
                $pct = [math]::Floor(100 * $done / [math]::Max(1, $all))
                if ($pct -ne $last) { $last = $pct; Send-Ui @{ pct = $pct; note = ("{0:N1} of {1:N1} GB" -f ($done / 1e9), ($all / 1e9)) } }
            }
        }
        return $ok
    } catch { return $false }
}

function Install-WithWinget([string]$Id, [string]$Label, [string[]]$Extra = @()) {
    # One try with Windows' own installer service. It can fail for a moment (no connection, a new version its list doesn't know
    # yet), so every caller looks whether the tool is there afterwards, and has a second way.
    if ("$env:PLUTO_SETUP_TRY" -match "nowinget") { Write-Info "(test: winget left out)"; return }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Write-Info "winget (App Installer) isn't on this PC." "Yellow"; return }
    Write-Info "Installing $Label (winget)..."
    $ErrorActionPreference = "Continue"
    & winget install --id $Id -e --silent --accept-package-agreements --accept-source-agreements @Extra | Out-Host  # (not into the answer of the function that asked)
    if ($LASTEXITCODE -ne 0) { Write-Info ("winget: code 0x{0:X8}" -f $LASTEXITCODE) "Yellow" }
    $ErrorActionPreference = "Stop"
    Update-SessionPath
}

function Save-FromMaker([string]$Url, [string]$To, [string]$Sha = "", [string]$Signer = "") {
    # Straight from its maker, and only kept if it's really theirs: the expected fingerprint, or their valid signature
    $ErrorActionPreference = "Continue"
    & curl.exe -L --fail --retry 3 --retry-delay 2 -sS -o $To $Url
    $ok = ($LASTEXITCODE -eq 0 -and (Test-Path $To))
    $ErrorActionPreference = "Stop"
    if ($ok -and $Sha) { $ok = ((Get-FileHash $To -Algorithm SHA256).Hash -eq $Sha) }
    if ($ok -and $Signer) {
        $sig = Get-AuthenticodeSignature $To
        $ok = ($sig.Status -eq "Valid" -and $sig.SignerCertificate.Subject -like "CN=$Signer,*")
    }
    if (-not $ok) { Write-Info "That download didn't work, or wasn't what it should be, so it isn't used." "Yellow"; Remove-Item $To -Force -ErrorAction SilentlyContinue }
    return $ok
}

function Install-OwnPython {
    # A Python just for Pluto, in Pluto's folder (the same version a Mac gets). Its python.exe, or $null
    $exe = Join-Path $InstallDir "python\python.exe"
    if (-not (Test-Path $exe)) {
        Write-Info "Downloading a copy of Python just for Pluto..."
        New-Item -ItemType Directory -Force $InstallDir | Out-Null
        $tar = Join-Path $InstallDir "python.tar.gz"
        $url = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz"
        if (-not (Save-FromMaker $url $tar "b5bd28026facbca690b9bd546d98e638a1fa9351298de0896f0d31073c4e7a81")) { return $null }
        $ErrorActionPreference = "Continue"
        & (Join-Path $env:SystemRoot "System32\tar.exe") -xzf $tar -C $InstallDir
        $ErrorActionPreference = "Stop"
        Remove-Item $tar -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path $exe) { return $exe }
    return $null
}

function Install-Ollama {
    # The offline brain's program: winget, winget once more, then Ollama's own signed installer. $null if none of them worked
    foreach ($try in 1, 2) {
        Install-WithWinget "Ollama.Ollama" "Ollama"
        $exe = Find-Ollama
        if ($exe) { return $exe }
    }
    Write-Info "Getting Ollama from ollama.com instead..."
    $setup = Join-Path $env:TEMP "OllamaSetup-Pluto.exe"
    if (Save-FromMaker "https://ollama.com/download/OllamaSetup.exe" $setup "" "Ollama Inc.") {
        # (not -Wait: that also waits for Ollama itself, which the installer starts and which never ends)
        $p = Start-Process $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -PassThru
        if (-not $p.WaitForExit(900000)) { try { $p.Kill() } catch {} }
        Remove-Item $setup -Force -ErrorAction SilentlyContinue
        Update-SessionPath
    }
    return (Find-Ollama)
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Icon, [string]$Description) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($Path)
    $s.TargetPath = $Target
    $s.Arguments = $Arguments
    $s.WorkingDirectory = $App
    $s.IconLocation = "$Icon,0"
    $s.Description = $Description
    $s.Save()
}

function Add-ToInstalledApps([string]$Icon) {
    # Settings > Apps > Installed apps: Pluto is listed there like any other app, with an Uninstall button
    try {
        $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Pluto"
        New-Item -Path $key -Force | Out-Null
        $v = if (Test-Path (Join-Path $App "VERSION")) { (Get-Content (Join-Path $App "VERSION") -Raw).Trim() } else { "1" }
        $un = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$App\uninstall.ps1`""
        foreach ($p in @{ DisplayName = "Pluto"; DisplayVersion = $v; Publisher = "Pluto"; DisplayIcon = $Icon; InstallLocation = $InstallDir; UninstallString = $un }.GetEnumerator()) {
            New-ItemProperty -Path $key -Name $p.Key -Value $p.Value -PropertyType String -Force | Out-Null
        }
        foreach ($n in "NoModify", "NoRepair") { New-ItemProperty -Path $key -Name $n -Value 1 -PropertyType DWord -Force | Out-Null }
    } catch { Write-Info "Pluto couldn't be added to Windows' list of installed apps: $($_.Exception.Message)" "Yellow" }
}

# ---------------------------------------------------------------- main
try { Start-Transcript -Path $LogFile -Force | Out-Null } catch {}
try {
    Write-Host ""
    Write-Host "  PLUTO  -  your voice assistant for Windows" -ForegroundColor Magenta
    if ($DryRun) { Write-Host "  (dry run: nothing will be installed or changed)" -ForegroundColor Yellow }

    if (-not [Environment]::Is64BitOperatingSystem) { throw "Pluto needs 64-bit Windows 10 or 11." }
    if (-not (Test-Path (Join-Path $AppSrc "assistant.py")) -and -not (Test-Path (Join-Path $AppSrc "run.py"))) {
        throw "Can't find Pluto's files next to this script. Extract the whole Pluto-Setup.zip first, then run 'Setup Pluto.cmd' from that folder."
    }

    # 1. This PC
    Write-Step "Checking this PC"
    Send-Ui @{ step = "check" }
    $spec = Get-PcSpec
    $gpuEars = ($spec.Gpu -match "NVIDIA" -and $spec.VramGB -ge 3.5)
    $BaseNeedGB = Get-BaseNeed $gpuEars
    Write-Info ("RAM {0} GB | graphics: {1} ({2} GB) | free on {3} {4} GB" -f $spec.RamGB, $spec.Gpu, $spec.VramGB, $spec.Drive, $spec.FreeGB)
    $best = Select-BestModel $spec
    # An update: keep what you chose before (your name, and the offline brain you picked in Pluto Control)
    $old = $null
    $oldSettings = Join-Path $App "cache\pluto_settings.json"
    if (Test-Path $oldSettings) { try { $old = Get-Content $oldSettings -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $old = $null } }
    if ($old) {
        Write-Info "Updating your Pluto: your name, key, settings and history stay." "Green"
        if (-not $Name -and $old.user_name) { $Name = [string]$old.user_name }
        if (-not $Model -and $old.offline_model -and $Sizes.Contains([string]$old.offline_model)) {
            $best = [pscustomobject]@{ Model = [string]$old.offline_model; Why = "the one you use now"; SizeGB = $Sizes[[string]$old.offline_model] }
        }
    }
    if ($Model) { $best = [pscustomobject]@{ Model = $Model; Why = "chosen by you"; SizeGB = $Sizes[$Model] } }
    else { $SkipModel = $true }  # (Pluto offers one that suits this PC once it's running)
    if (-not $SkipModel) { Write-Info ("Offline brain: {0} ({1} GB download) - {2}" -f $best.Model, $best.SizeGB, $best.Why) "Green" }
    $need = $BaseNeedGB + $(if ($SkipModel -or (Test-HaveModel $best.Model)) { 0 } else { $best.SizeGB })
    if ($spec.FreeGB -lt $need) { throw "Not enough free disk: about $need GB is needed on $($spec.Drive), $($spec.FreeGB) GB is free." }

    $ffmpeg = Find-Ffmpeg
    $ollama = Find-Ollama
    $missing = @()
    if (-not $ollama -and -not $SkipModel) { $missing += "Ollama" }
    $vcOk = Test-VcRuntime
    if (-not $vcOk) { $missing += $VcName }
    Write-Info ("ffmpeg: {0}" -f $(if ($ffmpeg) { $ffmpeg } else { "comes with Pluto's own packages" }))
    if (-not $SkipModel) { Write-Info ("Ollama: {0}" -f $(if ($ollama) { $ollama } else { "missing" })) }
    Write-Info ("Visual C++ runtime: {0}" -f $(if ($vcOk) { "installed" } else { "missing or too old" }))
    Write-Info "Install folder: $InstallDir"
    if ($Ui) {
        $link = Join-Path ([Environment]::GetFolderPath("Startup")) "Pluto.lnk"
        Send-Ui @{ info = @{ name = $(if ($Name) { $Name } else { "" }); update = [bool]$old; gb = [math]::Round($need, 1); missing = @($missing)
                             startup = $(if ($old) { Test-Path $link } else { $true }) } }
        if ($DryRun) { return }
        if ($Simulate) {
            foreach ($s in "check", "tools", "files", "packages", "voice", "ears", "finish") {
                Send-Ui @{ step = $s }
                if ($s -eq "voice") { foreach ($p in 0, 25, 50, 75, 100) { Send-Ui @{ pct = $p }; Start-Sleep -Milliseconds 300 } }
                else { Start-Sleep -Milliseconds 900 }
            }
            if ($env:PLUTO_SIMULATE_ERROR) { throw $env:PLUTO_SIMULATE_ERROR }
            return
        }
    }

    if ($DryRun) {
        Write-Step "Setup would now"
        if ($missing) { Write-Info ("- install with winget: " + ($missing -join ", ")) }
        Write-Info "- copy Pluto to $App and create its Python environment in $Venv"
        Write-Info "- download the speech models (about 0.6 GB) and the Kokoro voice (about 0.35 GB) into $Kokoro"
        Write-Info "- get a Python just for Pluto (43 MB), in Pluto's own folder"
        if (-not $SkipModel) { Write-Info "- download the offline brain: ollama pull $($best.Model)" }
        if ($old) { Write-Info "- keep your name, key, settings and history, and ask whether Pluto starts with Windows" }
        else { Write-Info "- ask your name, an optional free Gemini key, and whether Pluto starts with Windows" }
        if (-not $NoShortcuts) { Write-Info "- add 'Pluto' and 'Pluto Control' to the Desktop and the Start menu's apps, plus 'Uninstall Pluto'" }
        if (-not $NoLaunch) { Write-Info "- start Pluto and open Pluto Control" }
        Write-Host ""
        Write-Info "Dry run finished. Nothing was changed." "Yellow"
        return
    }

    # Questions first, so the long downloads can run unattended.
    Write-Step "A few questions"
    Write-Info "Pluto is free for personal, school and other noncommercial use. By continuing you agree to its license"
    Write-Info "(LICENSE.txt, next to this setup): please don't copy it on, change it or sell it."
    if (-not $Name) {
        $Name = if ($Yes) { $env:USERNAME } else { Read-Host "What should Pluto call you? (Enter = $env:USERNAME)" }
        if ([string]::IsNullOrWhiteSpace($Name)) { $Name = $env:USERNAME }
    }
    $Name = $Name.Trim()
    if ($Name.Length -gt 40) { $Name = $Name.Substring(0, 40) }
    $geminiKey = ""
    $keyFile = Join-Path $App "gemini_key.txt"
    if (-not $Yes -and -not (Test-Path $keyFile)) {
        Write-Info "Optional: a free Google AI Studio key makes Pluto faster and smarter when online, and lets it do"
        Write-Info "tasks in websites and on your screen. Get one at https://aistudio.google.com/apikey"
        $sec = Read-Host "Paste your Gemini key (or just press Enter to skip)" -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try { $geminiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    }
    $startup = (-not $NoStartup) -and (Read-YesNo "Start Pluto automatically when Windows starts?" "Y")
    if ($missing) {
        Write-Info ("Setup will install: " + ($missing -join ", ") + " (free, from winget). Their licence terms are accepted for you.")
        if (-not (Read-YesNo "Continue?" "Y")) { throw "Stopped. Nothing was installed." }
    }

    # Pluto must not be running while its files are replaced.
    $running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($InstallDir.ToLower()) }
    if ($running) {
        if (Read-YesNo "Pluto is running. Close it so it can be updated?" "Y") {
            $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
            Start-Sleep -Seconds 1
        } else { throw "Close Pluto first (Pluto Control > Settings > Turn Pluto off), then run setup again." }
    }

    # 2. Tools
    $installed = @()
    Write-Step "Getting Pluto's own Python"
    Send-Ui @{ step = "tools" }
    # Always the same Python, in Pluto's own folder: quick, no questions from Windows, and nothing else on this PC changes
    $python = Install-OwnPython
    if (-not $python) { throw "Python couldn't be downloaded. Is the internet on? Some college and office networks block downloads: try another Wi-Fi." }
    if (-not $ollama -and -not $SkipModel) {
        Send-Ui @{ note = "Ollama" }
        $ollama = Install-Ollama
        if ($ollama) {
            $installed += "Ollama"
            # Ollama's installer opens its own welcome window, on top of Pluto's. Pluto only needs its service (started below, out of sight)
            for ($i = 0; $i -lt 16; $i++) {
                $win = Get-Process -Name "ollama app" -ErrorAction SilentlyContinue
                if ($win) { Start-Sleep -Milliseconds 700; $win | Stop-Process -Force -ErrorAction SilentlyContinue; break }
                Start-Sleep -Milliseconds 500
            }
        } else {
            Write-Info "Ollama didn't install, so Pluto has no offline brain yet. Everything online works. Run setup again later to add it." "Yellow"
        }
    }
    if (-not $vcOk) {  # (not listed for the uninstaller: other programs use it too)
        Write-Info "Windows may ask for permission to install $VcName." "Yellow"
        Send-Ui @{ note = "Windows may ask for your permission now" }
        Install-WithWinget "Microsoft.VCRedist.2015+.x64" $VcName
    }

    # 3. Pluto's files and Python environment
    Write-Step "Installing Pluto into $InstallDir"
    Send-Ui @{ step = "files" }
    New-Item -ItemType Directory -Force $App | Out-Null
    $ErrorActionPreference = "Continue"
    & robocopy $AppSrc $App /E /NFL /NDL /NJH /NJS /NP | Out-Null
    $rc = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($rc -ge 8) { throw "Copying Pluto's files failed (robocopy code $rc)." }
    Get-ChildItem $App -Filter "*.pyd" -ErrorAction SilentlyContinue | ForEach-Object {
        $oldPy = Join-Path $App (($_.Name.Split('.')[0]) + ".py")
        if (Test-Path -LiteralPath $oldPy) { Remove-Item -LiteralPath $oldPy -Force -ErrorAction SilentlyContinue }
    }
    Get-ChildItem $App -Recurse -File | Unblock-File
    $me = Join-Path $App "me.md"
    if (-not (Test-Path $me)) { Copy-Item (Join-Path $App "me.template.md") $me }
    $vpy = Join-Path $Venv "Scripts\python.exe"
    $vpyw = Join-Path $Venv "Scripts\pythonw.exe"
    $venvOk = $false
    if (Test-Path $vpy) {  # (one left half made, or made with a Python that's gone, is made again)
        # (and one from an older Pluto, made with another Python: Pluto's own parts are built for 3.12)
        try { $ErrorActionPreference = "Continue"; & $vpy -c "import pip, sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null | Out-Null; $venvOk = ($LASTEXITCODE -eq 0) } catch { $venvOk = $false }
        $ErrorActionPreference = "Stop"
    }
    if (-not $venvOk) {
        Write-Info "Creating Pluto's Python environment..."
        Send-Ui @{ step = "packages" }
        Invoke-Tool $python @("-m", "venv", "--clear", $Venv) "Creating the Python environment"
    }
    Write-Info "Installing Python packages (a few minutes)..."
    Send-Ui @{ step = "packages" }
    Invoke-Tool $vpy @("-m", "pip", "install", "--disable-pip-version-check", "-r", (Join-Path $App "requirements.txt")) "Installing Python packages"
    if (-not $ffmpeg) {
        Write-Info "Adding ffmpeg to Pluto's own packages..."
        Invoke-Tool $vpy @("-m", "pip", "install", "--disable-pip-version-check", "-q", "imageio-ffmpeg>=0.5,<1") "Installing ffmpeg"
    }
    if (-not (Test-Speech)) {
        Write-Info "Pluto's speech libraries don't load yet: installing the newest $VcName." "Yellow"
        Install-WithWinget "Microsoft.VCRedist.2015+.x64" $VcName
        if (-not (Test-Speech)) {
            throw "Pluto's speech libraries don't load on this PC. Install $VcName from $VcLink, restart the PC, then run setup again."
        }
    }

    # 4. Voice, ears and brain
    Write-Step "Downloading Pluto's voice and speech models"
    Send-Ui @{ step = "voice" }
    New-Item -ItemType Directory -Force $Kokoro | Out-Null
    foreach ($f in "kokoro-v1.0.onnx", "voices-v1.0.bin") {
        $dest = Join-Path $Kokoro $f
        if ((Test-Path $dest) -and (Get-Item $dest).Length -gt 1MB) { Write-Info "$f already here"; continue }
        if ($f -like "*.onnx") { Send-Ui @{ watch = "$dest.part"; total = 325532387 } }
        Invoke-Tool "curl.exe" @("-L", "--fail", "--retry", "3", "-o", "$dest.part", "$KokoroUrl/$f") "Downloading $f"
        Move-Item "$dest.part" $dest -Force
    }
    Send-Ui @{ step = "ears" }
    Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
    Invoke-Tool $vpy @("-c", "from faster_whisper import WhisperModel as W; [W(m, device='cpu', compute_type='int8') for m in ('base.en', 'small.en')]; print('speech models ready')") "Downloading the speech models"
    $pulledModel = $null  # only a model Pluto itself downloaded is offered for removal by the uninstaller
    if (-not $SkipModel -and $ollama) {
        Write-Step "Downloading the offline brain: $($best.Model)"
        Send-Ui @{ step = "brain" }
        try {  # (Pluto works online without it: a download that breaks off must not stop everything else)
            if (-not (Test-OllamaUp)) {
                Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden
                for ($i = 0; $i -lt 30 -and -not (Test-OllamaUp); $i++) { Start-Sleep -Seconds 1 }
            }
            $had = $false
            $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
            try { $had = ((& $ollama list 2>$null) | Out-String) -match [regex]::Escape($best.Model) } catch { $had = $false }
            $ErrorActionPreference = $eap
            if (-not ($Ui -and (Receive-Model $best.Model))) { Invoke-Tool $ollama @("pull", $best.Model) "Downloading $($best.Model)" }
            if (-not $had) { $pulledModel = $best.Model }
        } catch {
            $ErrorActionPreference = "Stop"
            Write-Info "The offline brain didn't finish downloading ($($_.Exception.Message)). Everything online works. Run setup again later to add it." "Yellow"
        }
    }

    # 5. Settings
    Write-Step "Saving your settings"
    Send-Ui @{ step = "finish" }
    $cache = Join-Path $App "cache"
    New-Item -ItemType Directory -Force $cache | Out-Null
    $settingsFile = Join-Path $cache "pluto_settings.json"
    $settings = [ordered]@{ mode = "auto" }
    if (Test-Path $settingsFile) {
        try { (Get-Content $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $settings[$_.Name] = $_.Value } } catch {}
    }
    $settings["user_name"] = $Name
    if (-not $SkipModel) { $settings["offline_model"] = $best.Model }
    if (-not $settings.Contains("eyes")) { $settings["eyes"] = $false }  # closed until you say yes in the first steps
    Write-Utf8File $settingsFile ($settings | ConvertTo-Json -Compress)
    if ($geminiKey) { Write-Utf8File $keyFile $geminiKey; Write-Info "Gemini key saved (only on this PC)." }
    Push-Location $App
    try { Invoke-Tool $vpy @("-c", "import bridge; bridge.token()") "Preparing the Chrome extension" } finally { Pop-Location }

    # 6. Shortcuts
    $shortcuts = @()
    $icon = Join-Path $App "pluto.ico"
    $runEntry = if (Test-Path (Join-Path $App "assistant.py")) { "$App\assistant.py" } else { "$App\run.py" }
    $ctlEntry = if (Test-Path (Join-Path $App "control.py")) { "$App\control.py" } else { "$App\run_control.py" }
    if (-not $NoShortcuts) {
        Write-Step "Adding shortcuts"
        $desk = [Environment]::GetFolderPath("Desktop")
        $programs = [Environment]::GetFolderPath("Programs")   # the Start menu's list of apps
        $menu = Join-Path $programs "Pluto"
        New-Item -ItemType Directory -Force $menu | Out-Null
        $run = "`"$runEntry`" --supervise"
        $panel = "`"$ctlEntry`" --open"
        # On the desktop, and as apps of their own in the Start menu's list (not inside a folder there), so they're easy to find
        foreach ($old in "Pluto.lnk", "Pluto Control.lnk") { Remove-Item -LiteralPath (Join-Path $menu $old) -Force -ErrorAction SilentlyContinue }
        foreach ($dir in $desk, $programs) {
            New-Shortcut (Join-Path $dir "Pluto.lnk") $vpyw $run $icon "Start Pluto (say 'Hey Pluto')"
            New-Shortcut (Join-Path $dir "Pluto Control.lnk") $vpyw $panel $icon "Chat with Pluto and control it"
            $shortcuts += (Join-Path $dir "Pluto.lnk"), (Join-Path $dir "Pluto Control.lnk")
        }
        $un = Join-Path $menu "Uninstall Pluto.lnk"
        New-Shortcut $un "powershell.exe" "-NoProfile -ExecutionPolicy Bypass -File `"$App\uninstall.ps1`"" $icon "Remove Pluto from this PC"
        $shortcuts += $un
        Write-Info "Desktop and Start menu: Pluto, Pluto Control. To find them: Windows key, then type Pluto."
    }
    Add-ToInstalledApps $icon
    $startLink = Join-Path ([Environment]::GetFolderPath("Startup")) "Pluto.lnk"
    if ($startup) {
        New-Shortcut $startLink $vpyw "`"$runEntry`" --supervise --delay 20" $icon "Start Pluto with Windows"
        $shortcuts += $startLink
        Write-Info "Pluto will start with Windows."
    } elseif (Test-Path $startLink) {
        # Only this install's own link: another Pluto folder on this PC keeps starting with Windows
        $l = (New-Object -ComObject WScript.Shell).CreateShortcut($startLink)
        if (("$($l.TargetPath) $($l.Arguments)").ToLower().Contains($InstallDir.ToLower())) { Remove-Item $startLink -Force }
    }

    $version = if (Test-Path (Join-Path $App "VERSION")) { (Get-Content (Join-Path $App "VERSION") -Raw).Trim() } else { "dev" }
    $info = [ordered]@{ version = $version; installed = (Get-Date -Format s); model = $pulledModel; installed_tools = $installed; shortcuts = $shortcuts }
    Write-Utf8File (Join-Path $InstallDir "install.json") ($info | ConvertTo-Json -Compress)

    # 7. Done
    Write-Step "Pluto is installed"
    Write-Info "Say 'Hey Pluto', or press Ctrl+Alt+R, then talk. Say 'bye' to dismiss it." "Green"
    Write-Info "Pluto Control (Desktop) is the chat panel: type tasks, switch online/offline, settings."
    Write-Host ""
    Write-Info "Optional - let Pluto use your own Chrome (your logins) for web tasks:"
    Write-Info "  1. Open chrome://extensions and switch on 'Developer mode' (top right)."
    Write-Info "  2. Click 'Load unpacked' and choose: $App\pluto-bridge-extension"
    if (-not $NoLaunch) {
        Start-Process $vpyw -ArgumentList "`"$ctlEntry`" --open" -WorkingDirectory $App
        Write-Info "Starting Pluto now (the first start takes up to a minute)..."
    }
} catch {
    Write-Host ""
    Write-Host "Setup stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Log: $LogFile" -ForegroundColor DarkGray
    Send-Ui @{ error = [string]$_.Exception.Message }
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}
try { Stop-Transcript | Out-Null } catch {}
