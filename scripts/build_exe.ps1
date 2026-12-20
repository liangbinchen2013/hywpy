param(
    [string]$Python = ".venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"

$pyBase = (& $Python -c "import sys; print(sys.base_prefix)").Trim()
$pyVersion = (& $Python -c "import sys; print(f'{sys.version_info.major}{sys.version_info.minor}')").Trim()
$pyInclude = Join-Path $pyBase "Include"
$pyDlls = Join-Path $pyBase "DLLs"
$pyLibs = Join-Path $pyBase "libs"
$pyLib = Join-Path $pyLibs "python$pyVersion.lib"
$pyStdLibSrc = Join-Path $pyBase "Lib"
$pyTclSrc = Join-Path $pyBase "tcl"

if (-not (Test-Path (Join-Path $pyInclude "Python.h"))) {
    throw "Python headers not found: $pyInclude"
}
if (-not (Test-Path $pyLib)) {
    throw "Python import library not found: $pyLib"
}
if (-not (Test-Path $pyStdLibSrc)) {
    throw "Python standard library not found: $pyStdLibSrc"
}

# Stage the complete CPython runtime for machines without Python installed.
# site-packages of the system Python and the huge test suite are excluded;
# the frozen interpreter uses hywpy's bundled dependencies instead.
$stage = Join-Path (Get-Location) "build\python_bundle"
if (Test-Path $stage) {
    Remove-Item -Recurse -Force $stage
}
New-Item -ItemType Directory -Path $stage | Out-Null

robocopy $pyStdLibSrc (Join-Path $stage "Lib") /E /XD site-packages test __pycache__ /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) {
    throw "Failed to stage Python standard library (robocopy exit code $LASTEXITCODE)"
}
$global:LASTEXITCODE = 0

Copy-Item $pyDlls (Join-Path $stage "DLLs") -Recurse
$hasTcl = Test-Path $pyTclSrc
if ($hasTcl) {
    Copy-Item $pyTclSrc (Join-Path $stage "tcl") -Recurse
}

$argsList = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--console",
    "--name", "hywpy",
    "--paths", "src",
    "--collect-all", "hywpy",
    "--collect-all", "lark",
    "--collect-all", "jinja2",
    "--collect-all", "markupsafe",
    "--collect-all", "pybind11",
    "--collect-all", "packaging",
    "--add-data", "$pyInclude;Include",
    "--add-data", "$pyLib;libs",
    "--add-data", "$(Join-Path $stage 'Lib');Lib",
    "--add-data", "$(Join-Path $stage 'DLLs');DLLs"
)

$py3Lib = Join-Path $pyLibs "python3.lib"
if (Test-Path $py3Lib) {
    $argsList += @("--add-data", "$py3Lib;libs")
}
if ($hasTcl) {
    $argsList += @("--add-data", "$(Join-Path $stage 'tcl');tcl")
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

Write-Host "Built: dist\hywpy.exe (bundled CPython $pyVersion stdlib, DLLs, Tcl/Tk, dependencies)"
