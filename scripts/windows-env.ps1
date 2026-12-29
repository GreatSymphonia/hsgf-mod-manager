# Windows counterpart of .envrc. Dot-source it from the repository root:
#
#   . .\scripts\windows-env.ps1
#
# It checks the build tools, creates the virtual environment on first use, and
# puts the hsgf command on this window's PATH. It installs nothing system-wide.

$packages = [ordered]@{
    git   = 'Git.Git'
    uv    = 'astral-sh.uv'
    gcc   = 'BrechtSanders.WinLibs.POSIX.UCRT'  # also has g++, cmake and ninja
    cmake = 'BrechtSanders.WinLibs.POSIX.UCRT'
    ninja = 'BrechtSanders.WinLibs.POSIX.UCRT'
}
$missing = @($packages.Keys | Where-Object { -not (Get-Command $_ -ErrorAction SilentlyContinue) })
if ($missing) {
    Write-Warning "Not on PATH: $($missing -join ', '). Install with the commands below, then open a new window."
    $missing | ForEach-Object { $packages[$_] } | Select-Object -Unique | ForEach-Object {
        Write-Host "  winget install --exact --id $_"
    }
    return
}

$root = Split-Path $PSScriptRoot -Parent
if (-not (Test-Path "$root\.venv\Scripts\hsgf.exe")) {
    uv sync --project $root
    if ($LASTEXITCODE) { Write-Warning 'uv sync failed'; return }
}
$scripts = "$root\.venv\Scripts"
if (($env:PATH -split ';') -notcontains $scripts) { $env:PATH = "$scripts;$env:PATH" }
Write-Host 'Ready. Try: hsgf --help'
