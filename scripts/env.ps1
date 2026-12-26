# 工作区统一环境激活脚本
# 用法：在项目根目录 PowerShell 中运行：
#   . .\scripts\env.ps1
# 作用：激活 .venv，并将模型下载/缓存/本地开发数据目录全部指向本工作文件夹。

$ProjectRoot = Split-Path -Parent $PSScriptRoot

# 激活 Python 虚拟环境
$VenvActivate = Join-Path $ProjectRoot ".venv\Scripts\Activate.ps1"
if (Test-Path $VenvActivate) {
    . $VenvActivate
} else {
    Write-Warning "未找到虚拟环境: $VenvActivate"
}

# 所有项目级缓存、模型与开发数据收口到当前工作目录
$env:HF_HOME = Join-Path $ProjectRoot "cache\huggingface"
$env:HUGGINGFACE_HUB_CACHE = Join-Path $ProjectRoot "cache\huggingface\hub"
$env:TORCH_HOME = Join-Path $ProjectRoot "cache\torch"
$env:PIP_CACHE_DIR = Join-Path $ProjectRoot "cache\pip"
$env:APP_MODELS_DIR = Join-Path $ProjectRoot "models"
$env:APP_DATA_DIR = Join-Path $ProjectRoot "data"
$env:PYTHONIOENCODING = "utf-8"

# 如 tools/ 下放置了便携工具，自动加入当前会话 PATH（不改系统全局 PATH）
$ToolsDir = Join-Path $ProjectRoot "tools"
if ((Test-Path $ToolsDir) -and ($env:PATH -notlike "*$ToolsDir*")) {
    $env:PATH = "$ToolsDir;$env:PATH"
}

Write-Host "已加载工作区环境: $ProjectRoot" -ForegroundColor Green
Write-Host "  Python : $(python --version 2>&1)"
Write-Host "  模型目录: $env:APP_MODELS_DIR"
Write-Host "  缓存目录: $(Join-Path $ProjectRoot 'cache')"
Write-Host "  数据目录: $env:APP_DATA_DIR"
Write-Host "  工具目录: $ToolsDir"
