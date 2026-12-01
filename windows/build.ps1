# Build "Dante Visualizer <version> Setup.exe", the Windows installer.
#
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1
#
# Needs Windows 10 or 11 (x64) and Inno Setup 6 (https://jrsoftware.org/isinfo.php, or
# `choco install innosetup`). Nothing else: the installer carries its own Python with netaudio,
# so the PC it's installed on needs no Python and no internet.
#
# Steps, the same as mac/embed_python.sh and mac/release.sh:
#   1. A relocatable CPython from python-build-standalone (pinned, checked by SHA-256) with the
#      packages in requirements.txt and windows\requirements.txt at the versions in
#      windows\python-lock.txt, into windows\build\app\python.
#   2. The engine (web\, server\, probe\, the launcher and its icon) into windows\build\app\engine.
#   3. Inno Setup turns windows\build\app into windows\build\Dante Visualizer <version> Setup.exe.
# Unsigned for now: see "Windows code signing" in README.md.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = $PSScriptRoot
$Root = Split-Path $Here
$Build = Join-Path $Here "build"
$App = Join-Path $Build "app"
$Cache = Join-Path $Here ".cache"

# The version is the Mac app's, so both installers carry the same number.
$Version = ([regex]::Match((Get-Content (Join-Path $Root "mac\build_app.sh") -Raw),
            'CFBundleShortVersionString</key><string>([^<]+)<')).Groups[1].Value
if (-not $Version) { $Version = "0.0" }
Write-Host "Dante Visualizer $Version for Windows"

$PbsTag = "20261026"
$PbsFile = "cpython-3.14.10+$PbsTag-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$PbsSha = "c1876a9795d3a94ee49a1499a69cd91e26ca3e2829593f93fa6e4db90d05402b"
$PbsUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PbsTag/" + $PbsFile.Replace("+", "%2B")

function Check-Exit($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

# ---- 1. Python with netaudio
New-Item -ItemType Directory -Force $Cache | Out-Null
$Tarball = Join-Path $Cache $PbsFile
if (-not (Test-Path $Tarball) -or (Get-FileHash $Tarball -Algorithm SHA256).Hash -ne $PbsSha) {
  Write-Host "Downloading $PbsFile..."
  Invoke-WebRequest $PbsUrl -OutFile "$Tarball.part"
  Move-Item -Force "$Tarball.part" $Tarball
}
if ((Get-FileHash $Tarball -Algorithm SHA256).Hash -ne $PbsSha) { throw "Checksum mismatch for $PbsFile" }

if (Test-Path $App) { Remove-Item -Recurse -Force $App }
New-Item -ItemType Directory -Force $App | Out-Null
tar -xzf $Tarball -C $App; Check-Exit "Unpacking Python"   # unpacks to python\
$PyDir = Join-Path $App "python"
$Py = Join-Path $PyDir "python.exe"

Write-Host "Installing netaudio into the app..."
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
$env:PYTHONNOUSERSITE = "1"
& $Py -m pip install --no-warn-script-location --only-binary ":all:" `
  -r (Join-Path $Root "requirements.txt") -r (Join-Path $Here "requirements.txt") `
  -c (Join-Path $Here "python-lock.txt")
Check-Exit "pip install"

# Trim what the app never uses.
$Lib = Join-Path $PyDir "Lib"
foreach ($p in @("Lib\test", "Lib\idlelib", "Lib\tkinter", "Lib\turtledemo", "Lib\ensurepip",
                 "DLLs\_tkinter.pyd", "tcl", "include", "libs", "Scripts",
                 "Lib\site-packages\pip")) {
  $full = Join-Path $PyDir $p
  if (Test-Path $full) { Remove-Item -Recurse -Force $full }
}
Get-ChildItem (Join-Path $Lib "site-packages") -Directory -Filter "pip-*.dist-info" | Remove-Item -Recurse -Force
Get-ChildItem $PyDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

# ---- 2. The engine
$Engine = Join-Path $App "engine"
foreach ($d in @("web", "server", "probe")) {
  Copy-Item -Recurse (Join-Path $Root $d) (Join-Path $Engine $d)
}
Copy-Item (Join-Path $Root "requirements.txt") $Engine
New-Item -ItemType Directory -Force (Join-Path $Engine "windows") | Out-Null
Copy-Item (Join-Path $Here "launcher.py") (Join-Path $Engine "windows")
# Presets, snapshots and the Mac-only shell scripts stay out.
Get-ChildItem $Engine -Recurse -Include "__pycache__", "*.sh", "*.xml", "live_snapshot.json", "levels.json" |
  Remove-Item -Recurse -Force

# The icon: mac\AppIcon.png -> app.ico at every size Windows asks for.
& $Py -c "import sys; from PIL import Image; Image.open(sys.argv[1]).convert('RGBA').save(sys.argv[2], sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])" `
  (Join-Path $Root "mac\AppIcon.png") (Join-Path $Engine "windows\app.ico")
Check-Exit "Making the icon"

# Compile now: the installed app lives in Program Files and must never write .pyc files there.
& $Py -m compileall -q -j 0 $PyDir $Engine | Out-Null

$Size = "{0:N0} MB" -f ((Get-ChildItem $App -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
Write-Host "App folder: $Size ($(& $Py -c 'import sys; print(sys.version.split()[0])'))"

# ---- 3. Installer
$Iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
  foreach ($c in @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
                   "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
    if (Test-Path $c) { $Iscc = $c; break }
  }
}
if (-not $Iscc) { throw "Inno Setup 6 (ISCC.exe) not found. Install it from https://jrsoftware.org/isinfo.php" }
& $Iscc /Q "/DAppVersion=$Version" (Join-Path $Here "installer.iss")
Check-Exit "Inno Setup"
Write-Host "Done: windows\build\Dante Visualizer $Version Setup.exe"
