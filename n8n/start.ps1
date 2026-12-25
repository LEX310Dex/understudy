# Start the local Understudy stack: the API (port 8070) and n8n (port 5678), both on this machine only.
#   .\n8n\start.ps1                       # Gemini Flash-Lite as the clerk
#   .\n8n\start.ps1 -Allow you@gmail.com  # addresses that may receive real replies
param(
    [string[]]$Allow = @(),
    [string]$Model = "flash-lite"
)
$root = Split-Path $PSScriptRoot -Parent

$env:N8N_USER_FOLDER = "$root\runtime\n8n-data"
$env:N8N_LISTEN_ADDRESS = "127.0.0.1"
$env:N8N_HOST = "localhost"
$env:N8N_PORT = "5678"
$env:WEBHOOK_URL = "http://localhost:5678/"   # OAuth callback and Telegram approval buttons
$env:N8N_SECURE_COOKIE = "false"
$env:N8N_DIAGNOSTICS_ENABLED = "false"
$env:N8N_PERSONALIZATION_ENABLED = "false"
$env:N8N_VERSION_NOTIFICATIONS_ENABLED = "false"
$env:GENERIC_TIMEZONE = "Europe/Budapest"

$allowArgs = @()
foreach ($a in $Allow) { $allowArgs += @("--allow", $a) }
Start-Process -NoNewWindow -FilePath "$root\.venv\Scripts\python.exe" `
    -ArgumentList (@("-m", "understudy.api", "--model", $Model) + $allowArgs) -WorkingDirectory $root
& node "$root\runtime\n8n\node_modules\n8n\bin\n8n" start
