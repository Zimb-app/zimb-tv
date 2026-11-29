@echo off
rem Lanceur de la verification Netflix NC : a placer dans n importe quel dossier (ex. Bureau\Zimb).
rem A chaque lancement, il recupere la derniere version de verif_nc.py sur tv.zimb.app puis l execute.
rem Exemples : lancer_verif.cmd   |   lancer_verif.cmd --tout --limit 300   |   lancer_verif.cmd --dry-run -v
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-WebRequest https://tv.zimb.app/verif_nc.py -OutFile verif_nc.py -UseBasicParsing; Write-Host 'verif_nc.py a jour.' } catch { Write-Host 'Pas de mise a jour, hors ligne ? Version locale utilisee.' }"
where py >nul 2>nul && (py -3 -m pip install -q --disable-pip-version-check requests) || (python -m pip install -q --disable-pip-version-check requests)
where py >nul 2>nul && (py -3 verif_nc.py %*) || (python verif_nc.py %*)
pause
