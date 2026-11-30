# Restart the remote training server, e.g. after changing the passphrase or .env.
# Run:  powershell -ExecutionPolicy Bypass -File scripts\restart_remote.ps1
#
# Stop-ScheduledTask alone isn't enough: it ends the uvw launcher but can leave the Python
# server running (still holding the port, with the old settings). So stop those processes too.

$ErrorActionPreference = "Stop"
$task = "Training MCP remote"
$port = 8765

Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='uv.exe' OR Name='uvw.exe'" |
    Where-Object { $_.CommandLine -match "remote\.py" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# wait for the port to free up
for ($i = 0; $i -lt 20 -and (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); $i++) {
    Start-Sleep -Milliseconds 500
}
Start-ScheduledTask -TaskName $task

for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/health" -TimeoutSec 2
        if ($r.StatusCode -eq 200) {
            $listener = (Get-NetTCPConnection -LocalPort $port -State Listen).OwningProcess | Select-Object -First 1
            $started = (Get-Process -Id $listener).StartTime
            Write-Host "Remote server restarted (pid $listener, started $started)."
            exit 0
        }
    } catch { }
}
Write-Host "Server did not come back within 20 s. Check data\remote.log."
exit 1
