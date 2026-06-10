@echo off
REM ============================================================
REM  VRP Multimodal Durable - lanceur 1 clic
REM  Demarre le serveur Flask (server.py) qui sert l'interface
REM  ET le moteur de calcul, puis ouvre le navigateur.
REM  Fermer cette fenetre arrete le site.
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
title VRP Multimodal Durable - serveur (ne pas fermer)

REM -- Choix de l'interpreteur Python qui a TOUTES les dependances du serveur
REM (flask + networkx + requests ; rail/fluvial echoue silencieusement sans eux).
REM Sur cette machine : python=3.12, py -3=3.14.
set "DEPS=import flask, networkx, requests"
set "PY="
python -c "%DEPS%" >nul 2>nul && set "PY=python"
if not defined PY ( py -3.12 -c "%DEPS%" >nul 2>nul && set "PY=py -3.12" )
if not defined PY ( py -3 -c "%DEPS%" >nul 2>nul && set "PY=py -3" )

if not defined PY (
  REM -- Dependances manquantes : on installe sur python (interpreteur par defaut).
  where python >nul 2>nul
  if errorlevel 1 (
    echo [ERREUR] Python est introuvable dans le PATH.
    echo Installe Python 3 depuis https://www.python.org/downloads/
    echo en cochant "Add python.exe to PATH", puis relance ce fichier.
    pause
    exit /b 1
  )
  echo Dependances manquantes ^(flask / networkx / requests^). Installation ^(une seule fois^)...
  python -m pip install flask networkx requests
  python -c "%DEPS%" >nul 2>nul && set "PY=python"
  if not defined PY (
    echo [ERREUR] L'installation des dependances a echoue. Voir les messages ci-dessus.
    pause
    exit /b 1
  )
)

echo Demarrage du serveur avec : %PY%
echo Le navigateur va s'ouvrir sur http://127.0.0.1:5000
echo (Au tout premier chargement, le calcul des vrais itineraires
echo  peut prendre 1 a 2 minutes : c'est normal.)
echo.

REM -- Ouvre le navigateur apres un court delai (serveur en cours de demarrage)
start "" /b cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:5000"

REM -- Lance le serveur (bloque cette fenetre tant qu'il tourne)
%PY% server.py

echo.
echo Le serveur s'est arrete.
pause
