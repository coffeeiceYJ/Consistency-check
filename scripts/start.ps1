param(
    [switch]$Demo,
    [string]$Project,
    [int]$Port = 8765
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = Join-Path $projectRoot 'src'
Push-Location -LiteralPath $projectRoot
try {
    if (-not $Project) {
        $Project = if ($Demo) { 'projects/meeting-room' } else { 'projects/my-project' }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Project 'CURRENT'))) {
        if ($Demo) {
            python -m consistency_check init $Project --manifest examples/meeting-room/bad/case.json --offline
        } else {
            python -m consistency_check init $Project
        }
        if ($LASTEXITCODE -ne 0) { throw 'Project initialization failed' }
    }
    if ($Demo) {
        python -m consistency_check check $Project --offline
        if ($LASTEXITCODE -ne 0) { throw 'Offline demo failed' }
    }
    python -m consistency_check serve $Project --port $Port
    if ($LASTEXITCODE -ne 0) { throw 'Workbench failed' }
} finally {
    Pop-Location
}
