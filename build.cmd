@echo off
rem Builds two things:
rem   ToText.exe              - the starter, next to this file: with it the program runs right from this folder
rem   dist\ToText-Windows.zip - the same program packed for other people
rem Nothing has to be installed for this: the C# compiler and tar are parts of Windows 10 and 11.
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" goto nocompiler
set "VERSION="
for /f "tokens=2 delims== " %%v in ('findstr /b /c:"version = " pyproject.toml') do set "VERSION=%%~v"
if not defined VERSION goto failed

set "WORK=%TEMP%\totext-build"
if exist "%WORK%" rmdir /s /q "%WORK%"
mkdir "%WORK%\ToText\vtekst" || goto failed

echo [1/2] Building ToText.exe %VERSION%... / Собираю ToText.exe %VERSION%...
> "%WORK%\Version.cs" echo [assembly: System.Reflection.AssemblyVersion("%VERSION%.0")] [assembly: System.Reflection.AssemblyFileVersion("%VERSION%.0")]
"%CSC%" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /out:"%WORK%\ToText\ToText.exe" ^
  /win32icon:vtekst\assets\vtekst.ico /win32manifest:launcher\app.manifest ^
  /reference:System.Windows.Forms.dll /reference:System.Drawing.dll ^
  /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll ^
  "%WORK%\Version.cs" launcher\Program.cs launcher\Loc.cs launcher\Installer.cs launcher\SetupForm.cs launcher\Ui.cs || goto failed
copy /y "%WORK%\ToText\ToText.exe" . >nul || goto busy

echo [2/2] Packing dist\ToText-Windows.zip... / Упаковываю dist\ToText-Windows.zip...
robocopy vtekst "%WORK%\ToText\vtekst" /e /xd __pycache__ >nul
if errorlevel 8 goto failed
for %%f in (run.pyw pyproject.toml uv.lock THIRD-PARTY-NOTICES.md) do copy /y "%%f" "%WORK%\ToText" >nul || goto failed
if not exist dist mkdir dist
if exist dist\ToText-Windows.zip del dist\ToText-Windows.zip
"%SystemRoot%\System32\tar.exe" -a -c -f dist\ToText-Windows.zip -C "%WORK%" ToText || goto failed
rmdir /s /q "%WORK%"

echo.
echo Done / Готово: %~dp0dist\ToText-Windows.zip
if not defined NOPAUSE pause
exit /b 0

:nocompiler
echo The C# compiler of the .NET Framework was not found: %CSC%
echo Не найден компилятор C# из .NET Framework: %CSC%
if not defined NOPAUSE pause
exit /b 1

:busy
echo.
echo ToText.exe cannot be replaced. If it is running, close it and start build.cmd again.
echo Не удалось заменить ToText.exe. Если программа запущена, закрой её и запусти build.cmd ещё раз.
if not defined NOPAUSE pause
exit /b 1

:failed
echo.
echo Build failed / Сборка не удалась.
if not defined NOPAUSE pause
exit /b 1
