$ErrorActionPreference = 'Stop'

$Python = 'C:\Users\wigmore\lanes\_py314\python.exe'
$Repo = 'C:\Users\wigmore\hyperliquid-testnet-83863ed1'
$CoreDir = Join-Path $Repo '_archive\hl_stage2'
$CorePath = Join-Path $CoreDir 'HL_Live_Copy_Service_Core.py'
$AppPath = Join-Path $CoreDir 'HL_Copy_App_SSOT.py'
$DataDir = Join-Path $CoreDir 'hl_copy_output'
$AuditDir = Join-Path $CoreDir 'hl_live_copy_audit_testnet'
$EnvFile = 'C:\Users\wigmore\hl-prod-base\.env.testnet'
$LiveConfig = Join-Path $CoreDir 'live_config.json'
$PinCheck = Join-Path $Repo 'watchdog\launcher_pin.py'
$cfg = Get-Content -LiteralPath (Join-Path $Repo 'launcher_config.json') -Raw | ConvertFrom-Json
$DurableLauncher = $cfg.durable_launcher.path

if ($env:HL_FOLLOWER_NETWORK -and $env:HL_FOLLOWER_NETWORK -ne 'testnet') { throw 'HL_FOLLOWER_NETWORK must be testnet; refusing to start.' }
if ($env:HL_LEADER_NETWORK -and $env:HL_LEADER_NETWORK -notin @('mainnet', 'testnet')) { throw 'HL_LEADER_NETWORK must be mainnet (reads only) or testnet; refusing to start.' }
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
if (-not (Test-Path -LiteralPath $CorePath -PathType Leaf)) { throw 'Pinned Core file is missing.' }
if (-not (Test-Path -LiteralPath $AppPath -PathType Leaf)) { throw 'Pinned UI file is missing.' }
if (-not (Test-Path -LiteralPath $PinCheck -PathType Leaf)) { throw 'Launcher pin check is missing.' }
if (-not (Test-Path -LiteralPath $DurableLauncher -PathType Leaf)) { throw 'Durable testnet launcher is missing.' }

# Refuses before any spawn: interpreter version, paths, SDK, data dir, live config, scheduler evidence.
& $Python $PinCheck --check $CorePath $DataDir $AuditDir ([IO.Path]::GetFullPath($EnvFile)) $LiveConfig
if ($LASTEXITCODE -ne 0) { throw 'Pinned runtime failed validation; refusing to start.' }

$env:HL_LEADER_NETWORK = 'mainnet'
$env:HL_FOLLOWER_NETWORK = 'testnet'
$env:HL_LIVE_AUDIT_DIR = $AuditDir
$env:HL_LIVE_ENV_FILE = $EnvFile
$env:HL_LIVE_CONFIG_FILE = $LiveConfig

# Hand off to the existing durable chain on the PC; it sets secrets and wallet env itself.
& $DurableLauncher
exit $LASTEXITCODE
