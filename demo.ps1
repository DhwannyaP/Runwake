param([string]$Python = "python", [switch]$UseExistingBaseline)
$ErrorActionPreference = "Stop"
$cli = Join-Path $PSScriptRoot "runwake.py"
$fixture = Join-Path $PSScriptRoot "demo.py"
$original = [IO.File]::ReadAllBytes($fixture)
$text = [Text.Encoding]::UTF8.GetString($original)
if (-not $text.Contains('MODE = "good"')) { throw "Start with the good fixture." }
function Check([string]$Action, [int]$Expected, [string]$Reason = "") {
    $lines = & $Python $cli $Action | Tee-Object -Variable recorded
    $lines | Out-Host
    if ($LASTEXITCODE -ne $Expected) { throw "$Action returned $LASTEXITCODE, expected $Expected" }
    if ($Reason) {
        $lastLine = @($recorded)[-1]
        if ($lastLine -notmatch '([a-f0-9]{32}\.json)$') { throw "Missing report for $Action" }
        $report = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "reports/$($Matches[1])") | ConvertFrom-Json
        if ($report.detail -notmatch $Reason) { throw "Unexpected failure: $($report.detail)" }
    }
}
if ($UseExistingBaseline) { Check load 0 } else { Check baseline 0 }
try {
    [IO.File]::WriteAllText($fixture, $text.Replace('MODE = "good"', 'MODE = "wrong"'))
    Check smoke 1 '^response mismatch at units'
    [IO.File]::WriteAllText($fixture, $text.Replace('MODE = "good"', 'MODE = "slow"'))
    Check smoke 0
    Check load 1 '^p95 [\d.]+ ms exceeds [\d.]+ ms budget$'
} finally {
    [IO.File]::WriteAllBytes($fixture, $original)
}
Check smoke 0
Check load 0
