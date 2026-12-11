# 一键自检：离线断言 + cog 装载 + 风格 + BOM
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1
#   或直接双击 scripts\verify.bat
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..'
Push-Location $root
$failed = $false
try {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { $py = 'python' }
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONDONTWRITEBYTECODE = '1'

    Write-Host "`n=== 1/4 离线自检 ===" -ForegroundColor Cyan
    & $py -B scripts\selftest.py
    if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Host "  selftest 失败" -ForegroundColor Red }

    Write-Host "`n=== 2/4 cog 装载（临时库）===" -ForegroundColor Cyan
    & $py -B scripts\loadtest.py
    if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Host "  loadtest 失败" -ForegroundColor Red }

    Write-Host "`n=== 3/4 ruff ===" -ForegroundColor Cyan
    & $py -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('ruff') else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  未安装 ruff，跳过（pip install ruff）" -ForegroundColor Yellow
    } else {
        & $py -m ruff check dcbot scripts
        if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Host "  ruff 有告警" -ForegroundColor Red }
    }

    Write-Host "`n=== 4/4 BOM 检查 ===" -ForegroundColor Cyan
    $bom = @()
    Get-ChildItem dcbot, scripts -Recurse -Filter *.py | ForEach-Object {
        $b = [IO.File]::ReadAllBytes($_.FullName)
        if ($b.Length -ge 3 -and $b[0] -eq 0xEF -and $b[1] -eq 0xBB -and $b[2] -eq 0xBF) {
            $bom += $_.FullName
        }
    }
    if ($bom.Count -gt 0) {
        $failed = $true
        Write-Host ("  仍有 BOM：`n" + ($bom -join "`n")) -ForegroundColor Red
    } else {
        Write-Host "  PASS  无 BOM" -ForegroundColor Green
    }

    if ($failed) {
        Write-Host "`n存在失败项" -ForegroundColor Red
        exit 1
    }
    Write-Host "`n全部检查完成" -ForegroundColor Green
    exit 0
}
finally {
    Pop-Location
}
