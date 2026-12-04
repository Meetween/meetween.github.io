@echo off
rem Context: Windows can open batch launchers directly from File Explorer.
rem What it does: Run this repository's PowerShell setup in a separate process.
rem Purpose: Writers do not need to install tools or type commands individually.
rem The block is parsed as a whole, so an automatic update of this file during
rem the launch cannot disturb it.
(
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-writer.ps1" %*
  if errorlevel 1 (
    echo.
    echo The writer did not start. Read the message above or send it to your technical contact.
    pause
    exit /b 1
  )
  exit /b 0
)
