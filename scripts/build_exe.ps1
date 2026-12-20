param(
    [string]$Python = ".venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"

$pyBase = (& $Python -c "import sys; print(sys.base_prefix)").Trim()
$pyVersion = (& $Python -c "import sys; print(f'{sys.version_info.major}{sys.version_info.minor}')").Trim()
$pyInclude = Join-Path $pyBase "Include"
$pyLibs = Join-Path $pyBase "libs"
$pyLib = Join-Path $pyLibs "python$pyVersion.lib"

if (-not (Test-Path (Join-Path $pyInclude "Python.h"))) {
    throw "Python headers not found: $pyInclude"
}
if (-not (Test-Path $pyLib)) {
    throw "Python import library not found: $pyLib"
}

$argsList = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--console",
    "--name", "hywpy",
    "--paths", "src",
    "--collect-data", "hywpy",
    "--collect-data", "pybind11",
    "--collect-submodules", "lark",
    "--add-data", "$pyInclude;Include",
    "--add-data", "$pyLib;libs"
)

$py3Lib = Join-Path $pyLibs "python3.lib"
if (Test-Path $py3Lib) {
    $argsList += @("--add-data", "$py3Lib;libs")
}

$argsList += @(
    "--distpath", "dist",
    "--workpath", "build\pyinstaller",
    "--specpath", "build\pyinstaller",
    "packaging\hywpy_entry.py"
)

& $Python @argsList

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host "Built: dist\hywpy.exe"
