@echo off
chcp 65001 >nul
title Poker Fichas
cd /d "%~dp0"
start "" http://localhost:8080
py servidor.py
pause
