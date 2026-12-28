@echo off
rem Double-click this file on the PC to start Maya's AI server.
cd /d "%~dp0"
if not exist maya_server.py (
  echo Unpack maya.zip first: right-click it and choose "Extract All".
  pause
  exit /b 1
)
python --version >nul 2>nul || (
  echo Python was not found. With Anaconda: open "Anaconda Prompt" and start this file there.
  echo Without Anaconda: install Python from https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" in the installer, then start this file again.
  pause
  exit /b 1
)
where ollama >nul 2>nul || (
  echo Ollama is missing. Install it from https://ollama.com/download and start this file again.
  pause
  exit /b 1
)
if not exist venv\Scripts\python.exe python -m venv venv
venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Installing the Python packages failed. Read the message above.
  echo If it says SSL, open "Anaconda Prompt" and start this file there.
  pause
  exit /b 1
)
venv\Scripts\python.exe maya_server.py %*
pause
