#requires -version 5.1
<#
.SYNOPSIS
    ZhivAI 后端开发任务入口（Windows 免 make 版本）。

.EXAMPLE
    .\scripts\dev.ps1 check
    .\scripts\dev.ps1 dev
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('help', 'install', 'dev', 'simulator', 'lint', 'format', 'type', 'test', 'check')]
    [string]$Task = 'help'
)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Task {
    param([string]$Name)
    Write-Host "==> $Name" -ForegroundColor Cyan
    switch ($Name) {
        'install' { uv sync; break }
        'dev'     { uv run uvicorn --app-dir src zhivai.main:app --reload --port 8000; break }
        'simulator' { uv run uvicorn --app-dir src zhiv_sim.main:app --host 127.0.0.1 --port 8001; break }
        'lint'    { uv run ruff check .; uv run ruff format --check .; break }
        'format'  { uv run ruff format .; uv run ruff check --fix .; break }
        'type'    { uv run mypy src; break }
        'test'    { uv run pytest; break }
        'check'   { Invoke-Task lint; Invoke-Task type; Invoke-Task test; break }
        'help'    {
            @"
可用任务：
  install  安装依赖（uv sync）
  dev      启动开发服务器（:8000）
  simulator 启动独立设备模拟器（:8001）
  lint     ruff 检查
  format   ruff 格式化
  type     mypy 类型检查
  test     pytest
  check    lint + type + test
"@ | Write-Host
            break
        }
    }
    if ($LASTEXITCODE -ne 0 -and $null -ne $LASTEXITCODE) {
        throw "任务 '$Name' 失败（exit $LASTEXITCODE）"
    }
}

Invoke-Task $Task
