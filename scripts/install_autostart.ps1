# Starts the remote training server (remote.py) every time you log in to Windows.
# Run:      powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# Remove:   Unregister-ScheduledTask -TaskName "Training MCP remote" -Confirm:$false
# Logs:     data\remote.log

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$uvw = Join-Path $env:USERPROFILE ".local\bin\uvw.exe"   # windowless uv: no console window
if (-not (Test-Path $uvw)) { throw "uvw.exe not found at $uvw. Install uv first." }

$action = New-ScheduledTaskAction -Execute $uvw -Argument "run remote.py" -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -StartWhenAvailable -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName "Training MCP remote" -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Training MCP server for claude.ai (via Tailscale Funnel)" -Force | Out-Null
Start-ScheduledTask -TaskName "Training MCP remote"
Write-Host "Installed and started. It will start automatically at every login."
