<#
.SYNOPSIS
  Builds Pluto's Microsoft Store package (Pluto.msix) from the compiled modules.

  Everything the app needs is inside: its own Python, its packages, the compiled code and the two launchers. Nothing is
  downloaded while it installs. The voice, the speech models and the offline brain still come afterwards, from Pluto
  itself, which is what makes installing quick.

  The Store signs the package, so no certificate is bought. -SelfSign makes a test copy for this PC only.

.EXAMPLE
  .\build_msix.ps1                 # the Store package (unsigned: the Store signs it)
  .\build_msix.ps1 -SelfSign       # also a signed copy, to install and try here
#>
param(
    [string]$Identity = "$PSScriptRoot\identity.json",
    [string]$Compiled = "$env:USERPROFILE\.nk\build",
    [string]$Runtime  = "$env:USERPROFILE\.nk\py",
    [string]$Out      = "$PSScriptRoot\..\..\dist",
    [switch]$SelfSign,
    [switch]$TestIdentity
)
$ErrorActionPreference = "Stop"
$App = Resolve-Path "$PSScriptRoot\..\.."          # the LOCAL OPERATOR folder
$Stage = Join-Path $env:TEMP "pluto-msix-$(Get-Random)"
$Kit = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Directory |
       Where-Object { Test-Path "$($_.FullName)\x64\makeappx.exe" } | Sort-Object Name | Select-Object -Last 1
if (-not $Kit) { throw "Windows SDK not found: makeappx.exe is missing. Install the Windows 10 SDK." }
$MakeAppx = "$($Kit.FullName)\x64\makeappx.exe"
$SignTool = "$($Kit.FullName)\x64\signtool.exe"

# ---- who this package belongs to (from your Partner Center account) ----
if ($TestIdentity -and -not (Test-Path $Identity)) {
    $v = (Get-Content (Join-Path $App "VERSION") -Raw).Trim()
    $me = [pscustomobject]@{ name = "Pluto.Test"; publisher = "CN=PlutoTest"; display = "Pluto Test"; app_display = "Pluto"; version = "$v.0" }
} elseif (-not (Test-Path $Identity)) {
    throw "Fill in $Identity first. Partner Center > your product > Product identity gives you the three lines."
} else {
    $me = Get-Content $Identity -Raw | ConvertFrom-Json
}
foreach ($k in "name", "publisher", "display", "version") {
    if (-not $me.$k) { throw "identity.json is missing '$k'." }
}
if ($me.version -notmatch '^\d+\.\d+\.\d+\.0$') { throw "The Store needs a version like 1.3.1.0, ending in 0." }

Write-Host "Building Pluto $($me.version) for the Microsoft Store" -ForegroundColor Magenta

# ---- 1. Pluto itself: compiled, with no readable source ----
New-Item -ItemType Directory -Force "$Stage\app", "$Stage\python", "$Stage\images" | Out-Null
$pyd = Get-ChildItem "$Compiled\*.pyd" -ErrorAction SilentlyContinue
if ($pyd.Count -lt 40) { throw "Only $($pyd.Count) compiled modules in $Compiled. Run compile_all.py first." }
Copy-Item $pyd "$Stage\app"
# The pages, the icon, the licence and the Chrome extension are read as they are, so they are copied whole.
foreach ($f in "control.html", "onboard.html", "pluto.ico", "VERSION") { Copy-Item "$App\$f" "$Stage\app" }
Copy-Item "$App\LICENSE" "$Stage\app\LICENSE.txt"
New-Item -ItemType Directory -Force "$Stage\app\pluto-bridge-extension" | Out-Null
foreach ($f in "manifest.json", "bg.js") { Copy-Item "$App\pluto-bridge-extension\$f" "$Stage\app\pluto-bridge-extension" }
Copy-Item "$App\installer\me.template.md" "$Stage\app"
# Two small files to start the compiled modules, since a .pyd can't be run directly (UTF-8 without BOM).
$Utf8 = New-Object Text.UTF8Encoding $false
[IO.File]::WriteAllText("$Stage\app\run.py", "import assistant`r`nassistant.main()`r`n", $Utf8)
[IO.File]::WriteAllText("$Stage\app\run_control.py", "import sys`r`nif '--open' not in sys.argv and '--handoff' not in sys.argv:`r`n    sys.argv.append('--open')`r`nimport control`r`ncontrol.main()`r`n", $Utf8)

# ---- 2. Its own Python, and the packages it needs ----
Write-Host "Copying Python and its packages (a few minutes the first time)..."
Copy-Item "$Runtime\*" "$Stage\python" -Recurse -Force
& "$Stage\python\python.exe" -m pip install --disable-pip-version-check --no-warn-script-location -q -r "$App\installer\requirements.txt" "imageio-ffmpeg>=0.5,<1"
if ($LASTEXITCODE -ne 0) { throw "Pluto's Python packages didn't install." }
# Nothing in the package may be writable at run time, so pip's own caches and notes go.
foreach ($junk in "__pycache__", "RECORD") {
    Get-ChildItem "$Stage\python" -Recurse -Force -Filter $junk -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

# ---- 3. The two launchers ----
if (-not (Test-Path "$PSScriptRoot\launcher.exe")) { throw "launcher.exe is missing. Build it from launcher.c first." }
Copy-Item "$PSScriptRoot\launcher.exe" "$Stage\Pluto.exe"
Copy-Item "$PSScriptRoot\launcher.exe" "$Stage\PlutoControl.exe"
[IO.File]::WriteAllText("$Stage\Pluto.run", "python\pythonw.exe`r`napp\run.py`r`n--supervise`r`n", $Utf8)
[IO.File]::WriteAllText("$Stage\PlutoControl.run", "python\pythonw.exe`r`napp\run_control.py`r`n--open`r`n", $Utf8)
Copy-Item "$PSScriptRoot\images\*.png" "$Stage\images"

# ---- 4. What the Store reads ----
$appDisplay = if ($me.app_display) { $me.app_display } else { "Pluto" }
$manifest = Get-Content "$PSScriptRoot\AppxManifest.xml" -Raw
$manifest = $manifest.Replace("__IDENTITY_NAME__", $me.name).Replace("__PUBLISHER__", $me.publisher).
                      Replace("__PUBLISHER_DISPLAY__", $me.display).Replace("__APP_DISPLAY_NAME__", $appDisplay).
                      Replace("__VERSION__", $me.version)
[IO.File]::WriteAllText("$Stage\AppxManifest.xml", $manifest, $Utf8)

# ---- 5. Pack it ----
New-Item -ItemType Directory -Force $Out | Out-Null
$msix = Join-Path (Resolve-Path $Out) "Pluto.msix"
& $MakeAppx pack /o /d $Stage /p $msix | Where-Object { $_ -match "error|warning|Package" }
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $msix)) { throw "makeappx didn't make the package." }
$mb = [math]::Round((Get-Item $msix).Length / 1MB, 1)

if ($SelfSign) {
    # A certificate for this PC only, so the package can be installed and tried here. The Store uses its own.
    $cert = New-SelfSignedCertificate -Type Custom -Subject $me.publisher -KeyUsage DigitalSignature `
            -CertStoreLocation "Cert:\CurrentUser\My" -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
    $test = Join-Path (Resolve-Path $Out) "Pluto-test.msix"
    Copy-Item $msix $test -Force
    & $SignTool sign /fd SHA256 /sha1 $cert.Thumbprint $test | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "signtool failed." }
    Write-Host "Test copy signed: $test (cert $($cert.Thumbprint))" -ForegroundColor Yellow
    Write-Host "To try it here: trust the certificate once (Manage computer certificates > Trusted People), then double-click it."
}

Remove-Item $Stage -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Built $msix ($mb MB)" -ForegroundColor Green
Write-Host "Upload it in Partner Center > your product > Packages. The Store signs it for you."
