@echo off
chcp 65001 >nul
setlocal
rem Запуск программы «В текст». Файлы можно перетащить прямо на этот значок.
rem Библиотеки и модели лежат в %LOCALAPPDATA%\VTekst, а не рядом с программой:
rem так папку с программой можно свободно переносить.
set "APP=%LOCALAPPDATA%\VTekst"
set "UV_PROJECT_ENVIRONMENT=%APP%\venv"
if not exist "%APP%\venv\Scripts\pythonw.exe" (
    echo Первый запуск: ставлю библиотеки, это займёт несколько минут...
    uv sync --project "%~dp0." --no-dev
    if errorlevel 1 (
        echo.
        echo Не получилось поставить библиотеки. Проверьте интернет и что установлен uv.
        pause
        exit /b 1
    )
)
start "" "%APP%\venv\Scripts\pythonw.exe" "%~dp0run.pyw" %*
