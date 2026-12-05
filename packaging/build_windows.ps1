param(
    [string]$Python = "",
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host "== $Name"
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit code $LASTEXITCODE)" }
}

function Find-Iscc {
    $command = Get-Command iscc -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $candidates = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                    "$env:ProgramFiles\Inno Setup 6\ISCC.exe")
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    throw "Inno Setup 6 (ISCC.exe) not found. Install it: winget install --id JRSoftware.InnoSetup -e"
}

if (-not $Python) {
    $Python = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
}
$Version = (& $Python -c "from contexthelper.version import VERSION; print(VERSION)").Trim()
if ($LASTEXITCODE -ne 0) { throw "cannot read the version" }

Invoke-Step "PyInstaller $Version" {
    & $Python -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller packaging\ContextHelper.spec
}

Write-Host "== self-test of dist\ContextHelper\ContextHelper.exe"
$out = Join-Path $Root "build\self-test.txt"
$err = Join-Path $Root "build\self-test-errors.txt"
$test = Start-Process -FilePath "dist\ContextHelper\ContextHelper.exe" -ArgumentList "--self-test" -Wait -PassThru `
    -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError $err
Get-Content $out, $err
if ($test.ExitCode -ne 0 -or -not (Select-String -Path $out -Pattern "self-test ok $Version" -SimpleMatch -Quiet)) {
    throw "self-test failed (exit code $($test.ExitCode))"
}

if ($SkipInstaller) { return }
$Iscc = Find-Iscc
Invoke-Step "Inno Setup" { & $Iscc /Qp "/DAppVersion=$Version" packaging\ContextHelper.iss }
Get-Item "dist\ContextHelper-Setup-$Version.exe" | Select-Object Name, Length
