param([string]$JavaHome = $env:JAVA_HOME)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path $PSScriptRoot -Parent
$workspace = Split-Path $taskRoot -Parent
. (Join-Path $PSScriptRoot 'java21.ps1')
$JavaHome=Find-LissaJava21 -Preferred $JavaHome -Strict ($PSBoundParameters.ContainsKey('JavaHome'))
$env:JAVA_HOME = $JavaHome
$maven = Join-Path $taskRoot 'tools/apache-maven-3.9.11/bin/mvn.cmd'
$repo = Join-Path $taskRoot 'tools/m2'
Push-Location (Join-Path $workspace 'references/lissa')
try {
    # Upstream uses a MapEnvironment containing dummy credentials, not process credentials.
    & $maven -B -o "-Dmaven.repo.local=$repo" '-Dtest=Requirement2RequirementE2ETest#testEnd2End' test
    if ($LASTEXITCODE -ne 0) { throw "Offline replay failed: $LASTEXITCODE" }
} finally { Pop-Location }
