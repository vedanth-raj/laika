<#
.SYNOPSIS
  Builds dist\PlutoSetup.exe: one file people download and double-click. It unpacks Pluto and starts setup by itself.

.DESCRIPTION
  1. build_package.ps1 makes dist\Pluto-Setup.zip (privacy-checked).
  2. Windows' own C# compiler builds installer\setup_ui.cs, with that zip inside, into a single .exe.
  3. Double-clicking the .exe opens Pluto's setup window (onboard.html) and runs setup.ps1 out of sight: no terminal.
  The .exe is not code-signed, so Windows SmartScreen may say "Windows protected your PC": More info > Run anyway.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $env:TEMP "pluto-exe-build"
$Built = Join-Path $Stage "PlutoSetup.exe"
$Exe = Join-Path $Dist "PlutoSetup.exe"

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "build_package.ps1")
if ($LASTEXITCODE -ne 0) { throw "build_package.ps1 failed" }

if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory $Stage | Out-Null

# The window's program, with the package inside it. Its version is Pluto's (in the file's Properties, and for Windows' own checks)
$Version = (Get-Content (Join-Path $Root "VERSION") -Raw).Trim()
$src = [IO.File]::ReadAllText((Join-Path $Root "installer\setup_ui.cs")).Replace("0.0.0.0", "$Version.0")
[IO.File]::WriteAllText((Join-Path $Stage "setup_ui.cs"), $src, (New-Object Text.UTF8Encoding $true))
$csc = Join-Path $env:SystemRoot "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { throw "Windows' C# compiler is missing: $csc" }
& $csc /nologo /target:winexe /platform:anycpu /optimize+ /warn:4 "/out:$Built" "/win32icon:$(Join-Path $Root 'pluto.ico')" `
    "/win32manifest:$(Join-Path $Root 'installer\setup_ui.manifest')" "/resource:$(Join-Path $Dist 'Pluto-Setup.zip'),pluto.zip" `
    /r:System.dll /r:System.Core.dll /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /r:System.IO.Compression.dll `
    /r:System.IO.Compression.FileSystem.dll (Join-Path $Stage "setup_ui.cs")
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Built)) { throw "The setup window couldn't be built (csc exit code $LASTEXITCODE)" }
Copy-Item $Built $Exe -Force
Remove-Item $Stage -Recurse -Force
$kb = [math]::Round((Get-Item $Exe).Length / 1KB)
Write-Host "Built $Exe ($kb KB). Double-click it to install Pluto." -ForegroundColor Green
