<#
.SYNOPSIS
    初始化 db_copilot：跑结构/种子 SQL，并创建只读账号。

.DESCRIPTION
    凭证只在 .env 里，脚本本身不含密码，也不把密码写进命令行参数
    （通过 MYSQL_PWD 环境变量传递，避免出现在进程列表里）。

    用法：
        .\scripts\db_init.ps1
        .\scripts\db_init.ps1 -SqlFile .\scripts\sql\002_seed.sql
#>
[CmdletBinding()]
param(
    [string]$SqlFile,
    [string]$EnvFile
)

$ErrorActionPreference = 'Stop'

# $PSScriptRoot 在 param 默认值里不可靠（5.1 下为空），所以放到正文里解析。
if (-not $SqlFile) { $SqlFile = Join-Path $PSScriptRoot 'sql\001_init.sql' }
if (-not $EnvFile) { $EnvFile = Join-Path $PSScriptRoot '..\.env' }

# Windows PowerShell 5.1 往原生程序管道写字符串时默认用 GBK，中文种子数据会乱码或报错。
# 显式把管道编码设为无 BOM 的 UTF-8，和 --default-character-set=utf8mb4 对齐。
$OutputEncoding = New-Object System.Text.UTF8Encoding $false

function Read-DotEnv {
    param([string]$Path)
    $map = @{}
    foreach ($raw in Get-Content -Path $Path -Encoding UTF8) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith('#')) { continue }
        $i = $line.IndexOf('=')
        if ($i -gt 0) {
            $map[$line.Substring(0, $i).Trim()] = $line.Substring($i + 1).Trim()
        }
    }
    return $map
}

function Invoke-Mysql {
    param([string]$User, [string]$Password, [string]$Sql, [string]$Label)
    if (-not $Sql.Trim()) { return }
    $env:MYSQL_PWD = $Password          # 不放进命令行，避免 ps/任务管理器里看到
    try {
        $Sql | & $script:mysqlExe "--host=$($script:cfg.DB_HOST)" "--port=$($script:cfg.DB_PORT)" `
            "--user=$User" --protocol=TCP --default-character-set=utf8mb4
        if ($LASTEXITCODE -ne 0) { throw "$Label 失败（mysql 退出码 $LASTEXITCODE）" }
    }
    finally {
        Remove-Item Env:\MYSQL_PWD -ErrorAction SilentlyContinue
    }
}

if (-not (Test-Path $EnvFile)) { throw "找不到 $EnvFile ；先 Copy-Item .env.example .env 再填值。" }
$script:cfg = Read-DotEnv -Path $EnvFile
foreach ($key in 'DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_ROOT_PASSWORD') {
    if (-not $script:cfg.ContainsKey($key)) { throw ".env 缺少 $key" }
}

$mysqlCmd = Get-Command mysql -ErrorAction SilentlyContinue
if (-not $mysqlCmd) { throw 'PATH 里没有 mysql 客户端。' }
$script:mysqlExe = $mysqlCmd.Source

$db = $script:cfg.DB_NAME
$roUser = $script:cfg.DB_USER
$roPass = $script:cfg.DB_PASSWORD

Write-Host "[1/3] 应用 SQL：$SqlFile （用 root）"
Invoke-Mysql -User 'root' -Password $script:cfg.DB_ROOT_PASSWORD -Sql (Get-Content $SqlFile -Raw -Encoding UTF8) -Label '建库建表'

Write-Host "[2/3] 创建/校正只读账号 $roUser"
$grantSql = @"
CREATE USER IF NOT EXISTS '$roUser'@'%' IDENTIFIED BY '$roPass';
ALTER USER '$roUser'@'%' IDENTIFIED BY '$roPass';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM '$roUser'@'%';
GRANT SELECT ON ``$db``.* TO '$roUser'@'%';
"@
Invoke-Mysql -User 'root' -Password $script:cfg.DB_ROOT_PASSWORD -Sql $grantSql -Label '创建只读账号'

Write-Host "[3/3] 用只读账号自检"
$checkSql = @"
SELECT COUNT(*) AS merchants_rows FROM $db.merchants;
SHOW GRANTS FOR CURRENT_USER();
"@
Invoke-Mysql -User $roUser -Password $roPass -Sql $checkSql -Label '只读自检'

Write-Host '完成。'
