[CmdletBinding()]
param(
    [switch]$WithOpenAIWhisper
)

$ErrorActionPreference = 'Stop'
$skillRoot = Split-Path -Parent $PSScriptRoot
$venvPath = Join-Path $skillRoot '.venv'
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3 -m venv $venvPath
    } else {
        python -m venv $venvPath
    }
}

& $pythonPath -m pip install --upgrade pip
& $pythonPath -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($WithOpenAIWhisper) {
    & $pythonPath -m pip install -r (Join-Path $PSScriptRoot 'requirements-optional.txt')
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning 'ffmpeg/ffprobe not found on PATH; frame sampling and local media transcription need them (e.g. winget install Gyan.FFmpeg).'
}
& $pythonPath (Join-Path $PSScriptRoot 'ingest_video.py') --check
