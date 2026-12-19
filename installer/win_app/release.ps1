<#
.SYNOPSIS
  Sends Pluto's latest code to the Microsoft Store by itself: test, raise the version, compile, package, submit.

  It does nothing when nothing changed since the last release, and stops (shipping nothing) when a test fails, a
  compile fails, or a submission is still waiting for Microsoft's check. Microsoft then certifies the update (hours to
  about 3 business days) and the Store delivers it to everyone automatically.

  Run every night by the "Pluto Store release" task (see -Install). To pause it, create a file named HOLD next to this
  script; delete it to carry on.

  Needs, once: the Microsoft Store Developer CLI (msstore) signed in with your Partner Center app's IDs
  (`msstore reconfigure`). Those IDs stay on this PC; this script never reads or prints them.

.EXAMPLE
  .\release.ps1              # release now if the code changed
  .\release.ps1 -BuildOnly   # test and build dist\Pluto.msix to upload by hand (nothing sent)
  .\release.ps1 -DryRun      # show what would happen; change, build and send nothing
  .\release.ps1 -Install     # run it every night at 2 am
  .\release.ps1 -Uninstall   # stop the nightly run
#>
param([switch]$BuildOnly, [switch]$DryRun, [switch]$Force, [switch]$Install, [switch]$Uninstall, [string]$At = "02:00")
$ErrorActionPreference = "Stop"
$AppId = "9MXX4L93VKB2"                                    # Pluto ai assistant in Partner Center
$Here = $PSScriptRoot
$App = (Resolve-Path "$Here\..\..").Path                 # LOCAL OPERATOR
$IdFile = "$Here\identity.json"
$State = "$Here\last_release.json"                       # what was last sent (never packaged)
$Log = "$App\logs\release.log"
$TestPy = "$env:USERPROFILE\.faceless-shorts\venv\Scripts\python.exe"
$NkPy = "$env:USERPROFILE\.nk\v\Scripts\python.exe"
$TaskName = "Pluto Store release"
$Utf8 = New-Object Text.UTF8Encoding $false

function Say($m, $c = "Gray") {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm') $m"
    Write-Host $line -ForegroundColor $c
    New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null
    Add-Content -Path $Log -Value $line -Encoding utf8
}

function Set-Version($four) {
    $id = Get-Content $IdFile -Raw | ConvertFrom-Json
    $id.version = $four
    [IO.File]::WriteAllText($IdFile, ($id | ConvertTo-Json), $Utf8)
    [IO.File]::WriteAllText("$App\VERSION", ($four -replace '\.0$', '') + "`n", $Utf8)
}

if ($Install) {
    $act = New-ScheduledTaskAction -Execute "powershell.exe" `
           -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`""
    $trig = New-ScheduledTaskTrigger -Daily -At $At
    $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 4)
    Register-ScheduledTask -TaskName $TaskName -Action $act -Trigger $trig -Settings $set -Force | Out-Null
    Write-Host "Every night at $At (or when the laptop is next on), Pluto's changes go to the Store." -ForegroundColor Green
    return
}
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "The nightly release is off." -ForegroundColor Yellow
    return
}
if (Test-Path "$Here\HOLD") { Say "On hold (HOLD file): nothing sent."; return }

# ---- 1. Did anything that ships change? ----
$ship = @(Get-ChildItem $App -File | Where-Object { $_.Extension -eq ".py" -or $_.Name -in "control.html", "onboard.html", "pluto.ico" })
$ship += Get-ChildItem "$App\pluto-bridge-extension" -File | Where-Object { $_.Name -in "manifest.json", "bg.js" }
$ship += Get-Item "$App\installer\requirements.txt", "$Here\AppxManifest.xml"
$parts = foreach ($f in ($ship | Sort-Object Name)) { $f.Name + ":" + (Get-FileHash $f.FullName -Algorithm SHA256).Hash }
$sha = [Security.Cryptography.SHA256]::Create()
$hash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(($parts -join "`n")))).Replace("-", "")
$last = if (Test-Path $State) { Get-Content $State -Raw | ConvertFrom-Json } else { $null }
if (-not $Force -and $last -and $last.hash -eq $hash) { Say "No changes since $($last.version): nothing to send."; return }

# ---- 2. Is the Store tool ready, and is the last update through Microsoft's check? ----
$haveTool = [bool](Get-Command msstore -ErrorAction SilentlyContinue)
if ($BuildOnly) {
} elseif (-not $haveTool) {
    Say "msstore isn't installed: winget install Microsoft.msstore-cli, then msstore reconfigure." Red
    if (-not $DryRun) { exit 1 }
} elseif (-not $DryRun) {
    $st = (& msstore submission status $AppId 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0) { Say "msstore can't reach Partner Center (run msstore reconfigure)." Red; exit 1 }
    if ($st -match "PendingCommit|CommitStarted|PreProcessing|Certification|Publishing") {
        Say "The last update is still with Microsoft; trying again next time." Yellow; return
    }
}

# ---- 3. Every test must pass ----
$id = Get-Content $IdFile -Raw | ConvertFrom-Json
$v = [version]$id.version
$next = "{0}.{1}.{2}.0" -f $v.Major, $v.Minor, ($v.Build + 1)
if ($DryRun) {
    Say "Dry run: $($ship.Count) shipped files changed since the last release; would test, release $next (now $($id.version)) and submit as $AppId. msstore ready: $haveTool. Nothing changed." Green
    return
}
Say "Changes found: running the tests..." Cyan
$env:PYTHONDONTWRITEBYTECODE = "1"; $env:PYTHONIOENCODING = "utf-8"
$failedSuites = @()
foreach ($t in Get-ChildItem "$App\tests\test_*.py") {
    $out = & $TestPy $t.FullName 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        $failedSuites += $t.BaseName
        Say "  FAILED $($t.BaseName): $((($out -split "`n") | Where-Object { $_ -match '^FAIL' } | Select-Object -First 3) -join ' / ')" Red
    }
}
if ($failedSuites) { Say "Tests failed ($($failedSuites -join ', ')): nothing sent." Red; exit 1 }

# ---- 4. Version, compile (no readable source in the package), pack, send ----
Set-Version $next
Say "Releasing $next" Magenta
try {
    & $NkPy "$env:USERPROFILE\.nk\compile_all.py"
    if ($LASTEXITCODE -ne 0) { throw "compile_all.py failed" }
    $bad = (Get-Content "$env:USERPROFILE\.nk\compiled.json" -Raw | ConvertFrom-Json).failed
    if ($bad) { throw "these didn't compile: $($bad -join ', ')" }
    & "$Here\build_msix.ps1"
    $msix = "$App\dist\Pluto.msix"
    if (-not (Test-Path $msix)) { throw "no package was made" }
    if (-not $BuildOnly) {
        & msstore publish $msix --appId $AppId
        if ($LASTEXITCODE -ne 0) { throw "msstore publish failed" }
    }
} catch {
    Set-Version $v.ToString()   # nothing went out: the next run uses the same number
    Say "Release stopped: $($_.Exception.Message). Version put back to $($v.ToString())." Red
    exit 1
}
@{ hash = $hash; version = $next; when = (Get-Date -Format s) } | ConvertTo-Json | Set-Content $State -Encoding utf8
if ($BuildOnly) { Say "Built $next`: upload $App\dist\Pluto.msix in Partner Center (the nightly run won't send this same code again)." Green; return }
Say "Sent $next to the Store. Microsoft checks it (hours to ~3 business days), then everyone gets it automatically." Green
