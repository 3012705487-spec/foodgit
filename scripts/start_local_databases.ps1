param([string]$MySQLBin = 'D:/mysql/bin')
$ErrorActionPreference = 'Stop'
$previous = $env:FOOD_MYSQL_BIN
try {
    $env:FOOD_MYSQL_BIN = $MySQLBin
    python (Join-Path $PSScriptRoot 'local_services.py')
    if ($LASTEXITCODE -ne 0) { throw 'Database startup failed.' }
} finally {
    $env:FOOD_MYSQL_BIN = $previous
}
