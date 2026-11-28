@echo off
rem Installs what AgentOS needs (Python, Node.js, Git) and then AgentOS itself.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1" %*
