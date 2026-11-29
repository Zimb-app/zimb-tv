@echo off
rem Lancement automatique de la verification Netflix NC (Planificateur de taches Windows).
rem Comme verif_nc.cmd, mais sans "pause" a la fin et avec le journal dans verif_nc.log.
rem Par defaut : catalogue complet, 400 titres max (le plafond quotidien --max-jour s'applique aussi).
rem Installation (une seule fois, dans une invite de commandes ouverte dans ce dossier) :
rem   schtasks /create /tn "Zimb verif Netflix NC" /sc daily /st 20:00 /tr "\"%CD%\verif_auto.cmd\""
chcp 65001 >nul
cd /d "%~dp0"
set ARGS=%*
if "%ARGS%"=="" set ARGS=--tout --limit 400
echo. >> verif_nc.log
echo ===== %date% %time% : verif_nc.py %ARGS% >> verif_nc.log
where py >nul 2>nul && (py -3 verif_nc.py %ARGS% >> verif_nc.log 2>&1) || (python verif_nc.py %ARGS% >> verif_nc.log 2>&1)
