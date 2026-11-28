@echo off
rem AgentOS command: agentos install | start | stop | status | update | autostart on^|off
where py >nul 2>nul && (py -3 "%~dp0install.py" %* & exit /b)
python "%~dp0install.py" %*
