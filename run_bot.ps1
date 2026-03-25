# Runs the bot using the project virtual environment.
# Usage (PowerShell):
#   .\run_bot.ps1

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
  Write-Host "Creating venv at .venv ..."
  py -m venv (Join-Path $PSScriptRoot '.venv')
}

# Ensure deps are installed (especially cryptography for Kalshi).
try {
  & $python -c "import cryptography" | Out-Null
} catch {
  Write-Host "Installing requirements..."
  & $python -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
}

& $python (Join-Path $PSScriptRoot 'bot.py')
