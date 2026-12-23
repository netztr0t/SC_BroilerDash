@echo off
rem Startet die Bridge und oeffnet das Dashboard.
rem   start.bat          -> echtes Spiel (127.0.0.1:2942)
rem   start.bat --mock   -> Testdaten aus mock_server.py
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Richte Python-Umgebung ein ...
  py -m venv .venv || goto :error
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :error
)
".venv\Scripts\python.exe" -c "import cryptography, segno" 2>nul || ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if not exist "generated\sc\game\telemetry\v1\api_pb2_grpc.py" (
  echo Erzeuge gRPC-Code aus den Proto-Dateien ...
  if not exist generated mkdir generated
  ".venv\Scripts\python.exe" -m grpc_tools.protoc -Iproto --python_out=generated --grpc_python_out=generated proto\sc\game\telemetry\v1\api.proto proto\sc\game\telemetry\v1\types.proto || goto :error
)

if /i "%~1"=="--mock" (
  start "SC Telemetry Mock" /min ".venv\Scripts\python.exe" mock_server.py
  timeout /t 2 /nobreak >nul
)

start "" http://localhost:8742/
rem one line: cmd reads this file while it runs, and an update may replace it meanwhile
".venv\Scripts\python.exe" bridge.py %* & exit /b

:error
echo Einrichtung fehlgeschlagen.
pause
