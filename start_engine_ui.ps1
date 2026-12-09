$ErrorActionPreference = 'Stop'

$Python = 'C:\Users\wigmore\lanes\_py314\python.exe'
$Repo = 'C:\Users\wigmore\lanes\launcher-pin-r2'
$CoreDir = Join-Path $Repo '_archive\hl_stage2'
$CorePath = Join-Path $CoreDir 'HL_Live_Copy_Service_Core.py'
$AppPath = Join-Path $CoreDir 'HL_Copy_App_SSOT.py'
$DataDir = Join-Path $CoreDir 'hl_copy_output'
$AuditDir = Join-Path $CoreDir 'hl_live_copy_audit_testnet'
$EnvFile = Join-Path $CoreDir '..\hl_stage2.env'
$PinCheck = Join-Path $Repo 'watchdog\launcher_pin.py'

foreach ($name in @('HL_LEADER_NETWORK', 'HL_FOLLOWER_NETWORK')) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if ($value -and $value -ne 'testnet') { throw "$name must be testnet; refusing to start." }
}
if ($env:HL_LIVE_AUDIT_DIR -and [IO.Path]::GetFullPath($env:HL_LIVE_AUDIT_DIR) -ne [IO.Path]::GetFullPath($AuditDir)) {
    throw 'HL_LIVE_AUDIT_DIR does not match the pinned testnet audit directory; refusing to start.'
}
if ($env:HL_LIVE_ENV_FILE -and [IO.Path]::GetFullPath($env:HL_LIVE_ENV_FILE) -ne [IO.Path]::GetFullPath($EnvFile)) {
    throw 'HL_LIVE_ENV_FILE does not match the pinned env file path; refusing to start.'
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Pinned Python executable is missing.' }
if (-not (Test-Path -LiteralPath $CorePath -PathType Leaf)) { throw 'Pinned Core file is missing.' }
if (-not (Test-Path -LiteralPath $AppPath -PathType Leaf)) { throw 'Pinned UI file is missing.' }
if (-not (Test-Path -LiteralPath $PinCheck -PathType Leaf)) { throw 'Launcher pin check is missing.' }

& $Python $PinCheck --check $CorePath $DataDir $AuditDir ([IO.Path]::GetFullPath($EnvFile))
if ($LASTEXITCODE -ne 0) { throw 'Pinned interpreter or runtime paths failed validation; refusing to start.' }

$env:HL_LEADER_NETWORK = 'testnet'
$env:HL_FOLLOWER_NETWORK = 'testnet'
$env:HL_LIVE_AUDIT_DIR = $AuditDir
$env:HL_LIVE_ENV_FILE = [IO.Path]::GetFullPath($EnvFile)
Push-Location $CoreDir
try {
    & $Python $AppPath
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
