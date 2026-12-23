# Builds SC-Telemetrie.exe (PyInstaller) and the Setup.exe (Inno Setup).
#   powershell -ExecutionPolicy Bypass -File build.ps1 [-Version 1.0.1]
param([string]$Version = "1.3.0")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { py -m venv .venv }
& $py -m pip install -q -r requirements.txt -r requirements-build.txt
if ($LASTEXITCODE) { throw "pip install failed" }

# gRPC code from the proto files
New-Item -ItemType Directory -Force generated | Out-Null
& $py -m grpc_tools.protoc -Iproto --python_out=generated --grpc_python_out=generated `
    proto\sc\game\telemetry\v1\api.proto proto\sc\game\telemetry\v1\types.proto
if ($LASTEXITCODE) { throw "protoc failed" }

& $py tools\make_icon.py build-assets\icon.ico
Set-Content -Encoding ascii build-assets\version.txt $Version  # the Update button compares it with the latest release

# standalone app: Python, gRPC and the web page in one folder
$root = $PSScriptRoot
& $py -m PyInstaller --noconfirm --clean --onedir --console --name SC-Telemetrie `
    --icon "$root\build-assets\icon.ico" --paths "$root\generated" --add-data "$root\web;web" --add-data "$root\build-assets\version.txt;." `
    --hidden-import sc.game.telemetry.v1.api_pb2 --hidden-import sc.game.telemetry.v1.api_pb2_grpc `
    --hidden-import sc.game.telemetry.v1.types_pb2 `
    --distpath build-out\dist --workpath build-out\work --specpath build-out bridge.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# installer
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 fehlt: winget install JRSoftware.InnoSetup" }
& $iscc /Qp "/DAppVersion=$Version" installer\SC-Telemetrie.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Get-ChildItem build-out\installer\*.exe | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
