param(
    [ValidateSet('real', 'mock')]
    [string]$Mode,
    [ValidateRange(1024, 65535)]
    [int]$Port = 8765,
    [switch]$Desktop,
    [switch]$Browser
)

$ErrorActionPreference = 'Stop'
$venv = Join-Path $PSScriptRoot '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$requirements = Join-Path $PSScriptRoot 'requirements.txt'
$coreImports = 'import dotenv, fastapi, httpx, sqlite3, uvicorn, websockets, yaml; from PIL import Image'
$oldMode = $env:TRPG_MODE

function Test-Python(
    [string]$Executable,
    [string]$Code = 'import sys; raise SystemExit(sys.version_info < (3, 10))',
    [string[]]$Arguments = @()
) {
    if (-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) { return $false }
    $ErrorActionPreference = 'Continue'
    & $Executable -c $Code @Arguments *> $null
    return $LASTEXITCODE -eq 0
}

function Find-Python {
    $ErrorActionPreference = 'Continue'
    if ($env:TRPG_PYTHON) {
        if (Test-Python $env:TRPG_PYTHON) { return (Resolve-Path -LiteralPath $env:TRPG_PYTHON).Path }
        throw 'TRPG_PYTHON must point to a working Python 3.10 or newer executable.'
    }
    foreach ($command in (Get-Command python.exe, python3.exe -All -ErrorAction SilentlyContinue)) {
        if ($command.Source -notlike '*\Microsoft\WindowsApps\*' -and (Test-Python $command.Source)) {
            return $command.Source
        }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $registered = & $launcher.Source -3 -c 'import sys; print(sys.executable)' 2>$null
        if (Test-Python $registered) { return $registered }
    }
    if ($env:CODEX_SESSION_ID) {
        $runtimePattern = Join-Path $env:USERPROFILE '.cache\codex-runtimes\*\dependencies\python\python.exe'
        foreach ($runtime in (Get-Item -Path $runtimePattern -ErrorAction SilentlyContinue)) {
            if (Test-Python $runtime.FullName) { return $runtime.FullName }
        }
    }
    throw 'A working Python 3.10 or newer is required. Install it or set TRPG_PYTHON to its executable path.'
}

Push-Location $PSScriptRoot
try {
    $dependencyHash = (Get-FileHash -LiteralPath $requirements).Hash
    $pythonArgs = @('-m')
    $reusedDependencies = $false
    if (-not (Test-Python $python)) {
        $venvExists = Test-Path -LiteralPath $venv
        $environment = $venv
        if ($venvExists) {
            $environment = Join-Path $venv 'recovery'
            $python = Join-Path $environment 'Scripts\python.exe'
            Write-Warning 'The original .venv is unavailable. Using a separate recovery environment.'
        }
        if (-not (Test-Python $python)) {
            $basePython = Find-Python
            $venvArgs = @('-m', 'venv')
            if ($venvExists) { $venvArgs += '--system-site-packages' }
            & $basePython @venvArgs $environment
            if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python virtual environment.' }
        }
        if ($venvExists) {
            $originalStamp = Join-Path $venv 'requirements.sha256'
            $originalPackages = Join-Path $venv 'Lib\site-packages'
            if ((Test-Path -LiteralPath $originalStamp) -and
                (Get-Content -LiteralPath $originalStamp) -eq $dependencyHash) {
                # Prefer packages from the active interpreter, especially its native extensions.
                $appendPackages = 'import sys; sys.path.append(sys.argv.pop(1));'
                $importCheck = "$appendPackages $coreImports"
                if (Test-Python $python $importCheck @($originalPackages)) {
                    $reusedDependencies = $true
                    $pythonArgs = @('-c', "$appendPackages import runpy; runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)", $originalPackages)
                }
            }
        }
    }
    $stamp = Join-Path (Split-Path (Split-Path $python)) 'requirements.sha256'
    if (-not $reusedDependencies) {
        $stampMatches = (Test-Path -LiteralPath $stamp) -and (Get-Content -LiteralPath $stamp) -eq $dependencyHash
        if (-not $stampMatches -or -not (Test-Python $python $coreImports)) {
            $installArgs = @('-m', 'pip', 'install', '-r', $requirements)
            if ($stampMatches) { $installArgs += '--force-reinstall' }
            & $python @installArgs
            if ($LASTEXITCODE -ne 0 -or -not (Test-Python $python $coreImports)) {
                throw 'Could not install the TRPG Studio dependencies.'
            }
            Set-Content -LiteralPath $stamp -Value $dependencyHash
        }
    }
    & (Join-Path $PSScriptRoot 'build_frontend.ps1') -AllowExistingBuild
    if ($Mode) { $env:TRPG_MODE = $Mode }
    if ($Desktop -or $Browser) {
        $desktopArgs = @('--port', $Port)
        if ($Browser) {
            $desktopArgs += '--browser'
        }
        else {
            & $python -c "import importlib.util; raise SystemExit(importlib.util.find_spec('webview') is None)"
            if ($LASTEXITCODE -ne 0) {
                & $python -m pip install 'pywebview>=6.1,<7' --timeout 5 --retries 0 --disable-pip-version-check
                if ($LASTEXITCODE -ne 0) {
                    Write-Warning 'Optional pywebview installation failed. Trying Edge or Chrome.'
                }
            }
        }
        & $python @pythonArgs desktop @desktopArgs
    }
    else {
        & $python @pythonArgs server.host --port $Port
    }
    if ($LASTEXITCODE -ne 0) { throw 'TRPG Studio stopped with an error.' }
}
finally {
    $env:TRPG_MODE = $oldMode
    Pop-Location
}
