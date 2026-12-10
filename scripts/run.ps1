param([switch]$Demo, [int]$Port = 8000)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$python = Join-Path (Get-Location) '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Create .venv and install dependencies first. See README.md.'
}
$arguments = @('-m', 'companion', '--port', [string]$Port)
if ($Demo) { $arguments += '--demo' }
Write-Host "Open http://127.0.0.1:$Port in your browser. Ctrl+C stops the app."
& $python @arguments
exit $LASTEXITCODE
