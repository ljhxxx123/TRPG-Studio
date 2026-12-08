param(
    [ValidateSet('real', 'mock')]
    [string]$Mode,
    [ValidateRange(1024, 65535)]
    [int]$Port = 8765,
    [switch]$Browser,
    [string]$LogFile,
    [switch]$Shortcut
)

$launcher = Join-Path $PSScriptRoot 'launch.ps1'
if ($Shortcut -and -not $LogFile) {
    $randomName = [IO.Path]::GetFileNameWithoutExtension([IO.Path]::GetRandomFileName())
    $LogFile = Join-Path ([IO.Path]::GetTempPath()) "TRPG-Studio-$randomName.log"
}
if (-not $LogFile) {
    & $launcher -Desktop @PSBoundParameters
    return
}

[void]$PSBoundParameters.Remove('LogFile')
[void]$PSBoundParameters.Remove('Shortcut')
$transcribing = $false
$startupError = $null
try {
    Start-Transcript -LiteralPath $LogFile -ErrorAction Stop | Out-Null
    $transcribing = $true
    & $launcher -Desktop @PSBoundParameters
}
catch {
    $startupError = $_
    Write-Error -ErrorRecord $_ -ErrorAction Continue
}
finally {
    if ($transcribing) { Stop-Transcript | Out-Null }
}

if ($startupError) {
    if (-not $transcribing) {
        Add-Content -LiteralPath $LogFile -Value $startupError.ToString() -ErrorAction SilentlyContinue
    }
    if ($Shortcut) {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show(
            "TRPG Studio could not start or stopped with an error.`r`nLog: $LogFile",
            'TRPG Studio', 'OK', 'Warning')
    }
    exit 1
}
