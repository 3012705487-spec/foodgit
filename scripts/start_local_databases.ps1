param(
    [string]$MySQLBin = 'D:/mysql/bin'
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$serviceRoot = Join-Path $projectRoot 'runtime/services'
$mysqlData = Join-Path $serviceRoot 'mysql-data'
$mysqlExe = Join-Path $MySQLBin 'mysqld.exe'
$mongoRoot = Join-Path $serviceRoot 'mongodb'
$mongoExe = Get-ChildItem -LiteralPath $mongoRoot -Filter 'mongod.exe' -Recurse | Select-Object -First 1 -ExpandProperty FullName
if (-not (Test-Path -LiteralPath $mysqlData) -or -not $mongoExe) {
    throw 'Local database files are missing. Follow the installation steps in README.'
}
function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $client.Connect('127.0.0.1', $Port)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}
if (-not (Test-LocalPort 3307)) {
    $mysqlBase = Split-Path -Parent $MySQLBin
    $mysqlArgs = @(
        '--no-defaults', "--basedir=`"$mysqlBase`"", "--datadir=`"$mysqlData`"",
        '--port=3307', '--bind-address=127.0.0.1', '--log_syslog=0',
        '--explicit_defaults_for_timestamp=1', "--log-error=`"$serviceRoot/mysql.log`""
    )
    Start-Process -FilePath $mysqlExe -ArgumentList $mysqlArgs -WindowStyle Hidden
}
if (-not (Test-LocalPort 27018)) {
    $mongoData = Join-Path $serviceRoot 'mongo-data'
    New-Item -ItemType Directory -Path $mongoData -Force | Out-Null
    $mongoArgs = @(
        '--dbpath', "`"$mongoData`"", '--bind_ip', '127.0.0.1', '--port', '27018',
        '--logpath', "`"$serviceRoot/mongo.log`"", '--logappend'
    )
    Start-Process -FilePath $mongoExe -ArgumentList $mongoArgs -WindowStyle Hidden
}
Write-Output 'Local databases started. MySQL: 3307. MongoDB: 27018.'
