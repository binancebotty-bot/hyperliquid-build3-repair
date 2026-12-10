$ErrorActionPreference = 'Stop'

$Python = 'C:\Users\wigmore\lanes\_py314\python.exe'
$Pythonw = 'C:\Users\wigmore\lanes\_py314\pythonw.exe'
$Repo = 'C:\Users\wigmore\hyperliquid-testnet-83863ed1'
$CoreDir = Join-Path $Repo '_archive\hl_stage2'
$CorePath = Join-Path $CoreDir 'HL_Live_Copy_Service_Core.py'
$AppPath = Join-Path $CoreDir 'HL_Copy_App_SSOT.py'
$DataDir = Join-Path $CoreDir 'hl_copy_output'
$AuditDir = Join-Path $CoreDir 'hl_live_copy_audit_testnet'
$EnvFile = Join-Path $CoreDir '..\hl_stage2.env'
$LiveConfig = Join-Path $AuditDir 'live_config.json'
$PinCheck = Join-Path $Repo 'watchdog\launcher_pin.py'
$WatchdogPath = Join-Path $Repo 'watchdog\run_watchdog.py'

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
if ($env:HL_LIVE_CONFIG_FILE -and [IO.Path]::GetFullPath($env:HL_LIVE_CONFIG_FILE) -ne [IO.Path]::GetFullPath($LiveConfig)) {
    throw 'HL_LIVE_CONFIG_FILE does not match the pinned live config path; refusing to start.'
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Pinned Python executable is missing.' }
if (-not (Test-Path -LiteralPath $Pythonw -PathType Leaf)) { throw 'Pinned pythonw executable is missing.' }
if (-not (Test-Path -LiteralPath $CorePath -PathType Leaf)) { throw 'Pinned Core file is missing.' }
if (-not (Test-Path -LiteralPath $AppPath -PathType Leaf)) { throw 'Pinned UI file is missing.' }
if (-not (Test-Path -LiteralPath $PinCheck -PathType Leaf)) { throw 'Launcher pin check is missing.' }
if (-not (Test-Path -LiteralPath $WatchdogPath -PathType Leaf)) { throw 'Watchdog runner is missing.' }

# Refuses before any spawn: interpreter version, paths, SDK, data dir, live config, scheduler evidence.
& $Python $PinCheck --check $CorePath $DataDir $AuditDir ([IO.Path]::GetFullPath($EnvFile)) $LiveConfig
if ($LASTEXITCODE -ne 0) { throw 'Pinned runtime failed validation; refusing to start.' }

$env:HL_LEADER_NETWORK = 'testnet'
$env:HL_FOLLOWER_NETWORK = 'testnet'
$env:HL_LIVE_AUDIT_DIR = $AuditDir
$env:HL_LIVE_ENV_FILE = [IO.Path]::GetFullPath($EnvFile)
$env:HL_LIVE_CONFIG_FILE = $LiveConfig
$env:HL_LIVE_CONVERGE_THREAD = '0'

# All processes start hidden; no visible console windows.
$engine = Start-Process -FilePath $Python -ArgumentList @('HL_Live_Copy_Service_Core.py', '--loop', '--ws', '--poll-live', '--poll-copy') -WorkingDirectory $CoreDir -WindowStyle Hidden -PassThru
$ui = Start-Process -FilePath $Python -ArgumentList @('-m', 'uvicorn', 'HL_Copy_App_SSOT:app', '--host', '127.0.0.1', '--port', '8000') -WorkingDirectory $CoreDir -WindowStyle Hidden -PassThru
$watchdog = Start-Process -FilePath $Pythonw -ArgumentList @($WatchdogPath, $AuditDir, [IO.Path]::GetFullPath($EnvFile)) -WorkingDirectory (Join-Path $Repo 'watchdog') -WindowStyle Hidden -PassThru

Write-Output "engine pid $($engine.Id); ui pid $($ui.Id) port 8000; watchdog pid $($watchdog.Id)"
