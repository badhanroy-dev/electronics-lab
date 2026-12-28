@echo off
rem Lets Maya through the Windows firewall. Windows asks for permission once.
rem It opens port 8100 for devices in your own network only, and removes the rule that
rem blocks Python, which Windows makes when somebody presses "Cancel" in its question.
cd /d "%~dp0"
net session >nul 2>nul
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0allow_firewall.ps1"
pause
