param(
    [string]$Python = ".venv\Scripts\python.exe",
    [string]$Gpp = ""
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

# Pack the stdlib and Tcl/Tk data as single archives: hywpy.exe extracts them
# lazily into a persistent cache, avoiding thousands of files on every start.
$pythonLibZip = Join-Path (Get-Location) "build\python_lib.zip"
$pythonLibVersion = Join-Path (Get-Location) "build\python_lib.version"
& $Python scripts\pack_directory.py --source (Join-Path $stage "Lib") --zip $pythonLibZip --version-file $pythonLibVersion
if ($LASTEXITCODE -ne 0) {
    throw "Failed to pack Python standard library archive"
}
$tclZip = Join-Path (Get-Location) "build\tcl.zip"
$tclVersion = Join-Path (Get-Location) "build\tcl.version"
if ($hasTcl) {
    & $Python scripts\pack_directory.py --source (Join-Path $stage "tcl") --zip $tclZip --version-file $tclVersion
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to pack Tcl/Tk archive"
    }
}

# Stage the bundled MSYS2 UCRT64 g++ toolchain as a lazily extracted archive.
$toolchainZip = Join-Path (Get-Location) "build\toolchain.zip"
$toolchainVersion = Join-Path (Get-Location) "build\toolchain.version"
$toolchainStaging = Join-Path (Get-Location) "build\toolchain-staging"
$stageArgs = @(
    "scripts\stage_toolchain.py",
    "--staging-dir", $toolchainStaging,
    "--zip", $toolchainZip,
    "--version-file", $toolchainVersion,
    "--python-include", $pyInclude
)
if ($Gpp) {
    $stageArgs += @("--gpp", $Gpp)
}
& $Python @stageArgs
if ($LASTEXITCODE -ne 0) {
    throw "Failed to stage bundled g++ toolchain"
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
    "--add-data", "$pyLib;libs",
    "--add-data", "$pythonLibZip;.",
    "--add-data", "$pythonLibVersion;.",
    "--add-data", "$(Join-Path $stage 'DLLs');DLLs",
    "--add-data", "$toolchainZip;toolchain",
    "--add-data", "$toolchainVersion;toolchain"
)

$py3Lib = Join-Path $pyLibs "python3.lib"
if (Test-Path $py3Lib) {
    $argsList += @("--add-data", "$py3Lib;libs")
}
if ($hasTcl) {
    $argsList += @("--add-data", "$tclZip;.", "--add-data", "$tclVersion;.")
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

Write-Host "Built: dist\hywpy.exe (bundled CPython $pyVersion stdlib, DLLs, Tcl/Tk, dependencies, g++ toolchain)"
