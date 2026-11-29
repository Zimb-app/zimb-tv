@echo off
rem Lance la verification Netflix NC (double-clic). Options : voir README, ex. verif_nc.cmd --tout --limit 300
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (py -3 verif_nc.py %*) || (python verif_nc.py %*)
pause
