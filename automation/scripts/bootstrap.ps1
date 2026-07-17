$scriptPath = Join-Path $PSScriptRoot "bootstrap.py"

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -B $scriptPath @args
    exit $LASTEXITCODE
}
if (Get-Command python -ErrorAction SilentlyContinue) {
    & python -B $scriptPath @args
    exit $LASTEXITCODE
}

Write-Error "Python 3 is required."
exit 127
