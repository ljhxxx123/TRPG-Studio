param(
    [switch]$AllowExistingBuild
)

$ErrorActionPreference = 'Stop'

Push-Location (Join-Path $PSScriptRoot 'web')
try {
    $sources = Get-ChildItem -File -Force
    $sources += Get-ChildItem -Directory -Force | Where-Object {
        $_.Name -notin @('dist', 'node_modules', '.git')
    } | Get-ChildItem -File -Recurse -Force
    $sourceFingerprint = ($sources | Sort-Object FullName | ForEach-Object {
        $fileHash = (Get-FileHash -LiteralPath $_.FullName).Hash
        "$(Resolve-Path -Relative -LiteralPath $_.FullName) $fileHash"
    }) -join "`n"
    $buildStamp = Join-Path 'dist' '.studio-sources.sha256'
    if (-not (Test-Path -LiteralPath $buildStamp) -or
        -not (Test-Path -LiteralPath 'dist\index.html') -or
        -not (Get-ChildItem -LiteralPath 'dist\ui' -File -ErrorAction SilentlyContinue) -or
        (Get-Content -LiteralPath $buildStamp -Raw).TrimEnd() -cne $sourceFingerprint) {
        $canBuild = $true
        try {
            $npm = (Get-Command npm.cmd -ErrorAction Stop).Source
            $lockHash = (Get-FileHash -LiteralPath 'package-lock.json').Hash
            $lockStamp = Join-Path 'node_modules' '.studio-lock.sha256'
            if (-not (Test-Path -LiteralPath $lockStamp) -or
                -not (Test-Path -LiteralPath 'node_modules\.bin\vite.cmd') -or
                (Get-Content -LiteralPath $lockStamp) -ne $lockHash) {
                & $npm install --no-save --no-audit --no-fund --fetch-retries=0
                if ($LASTEXITCODE -ne 0) { throw 'Could not install the frontend dependencies.' }
                Set-Content -LiteralPath $lockStamp -Value $lockHash
            }
        }
        catch {
            if (-not $AllowExistingBuild -or -not (Test-Path -LiteralPath 'dist\index.html') -or
                -not (Get-ChildItem -LiteralPath 'dist\ui' -File -ErrorAction SilentlyContinue)) { throw }
            Write-Warning "Using the existing frontend build. Frontend dependencies are unavailable. $($_.Exception.Message)"
            $canBuild = $false
        }
        if ($canBuild) {
            & $npm run build
            if ($LASTEXITCODE -ne 0) { throw 'Could not build the TRPG Studio frontend.' }
            Set-Content -LiteralPath $buildStamp -Value $sourceFingerprint -Encoding UTF8
        }
    }
}
finally {
    Pop-Location
}
