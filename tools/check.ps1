#requires -Version 7.4
[CmdletBinding()]
param([switch]$Offline, [string]$Wheel, [string]$Sha256)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if ($env:UV_PROJECT_ENVIRONMENT) { throw 'Unset UV_PROJECT_ENVIRONMENT before checking.' }
if ([bool]$Wheel -ne [bool]$Sha256) { throw 'Pass -Wheel and -Sha256 together.' }
$artifact = @()
if ($Wheel) { $artifact = @((Resolve-Path -LiteralPath $Wheel).Path, $Sha256.ToLowerInvariant()) }
if ($Offline) { $env:UV_OFFLINE = 'true' }
Push-Location -LiteralPath "$PSScriptRoot\.."
try {
    uv sync --locked --no-install-project --python 3.15 --no-python-downloads --link-mode copy
    $python = '.\.venv\Scripts\python.exe'
    & $python -m ruff check tools tests
    & $python -m ruff check --select D --config 'lint.pydocstyle.convention="google"' tools
    & $python -m ruff format --check tools tests
    & $python -B -m tools.check @artifact
} finally { Pop-Location }
