@echo off

setlocal EnableExtensions



cd /d "%~dp0"



call "%~dp0_common.bat" deps

if errorlevel 1 (

    echo Run setup.bat or install Python 3.12+.

    pause

    exit /b 1

)



if not "%~1"=="" goto cli



:menu

echo.

if defined APP_VERSION (echo AutoRAW Compressor %APP_VERSION% - build menu) else (echo AutoRAW Compressor - build menu)

echo   1 - Build dist\AutoRAWCompressor

echo   2 - Build MSIX package

echo   3 - Build MSI installer

echo   4 - Clean build artifacts

echo   5 - Run GUI from dist

echo   6 - Set project version

echo   7 - Commit all changes and push to GitHub

echo   8 - Help

echo   0 - Exit

echo.

set "CHOICE="

set /p CHOICE=Select [0-8]:



if "%CHOICE%"=="0" exit /b 0

if "%CHOICE%"=="1" call :do_build & goto menu

if "%CHOICE%"=="2" call :do_msix & goto menu

if "%CHOICE%"=="3" call :do_msi & goto menu

if "%CHOICE%"=="4" call :do_clean & goto menu

if "%CHOICE%"=="5" call :do_run & goto menu

if "%CHOICE%"=="6" call :do_version & goto menu

if "%CHOICE%"=="7" call :do_git_push & goto menu

if "%CHOICE%"=="8" call :do_help & goto menu

echo Invalid choice.

goto menu



:cli

if /I "%~1"=="build" goto cli_build

if /I "%~1"=="msix" goto cli_msix

if /I "%~1"=="msi" goto cli_msi

if /I "%~1"=="clean" goto cli_clean

if /I "%~1"=="run" goto cli_run

if /I "%~1"=="version" goto cli_version

if /I "%~1"=="push" goto cli_push

if /I "%~1"=="help" goto cli_help

echo Unknown option: %~1

call :do_help

exit /b 1



:cli_build

call :do_build

exit /b %errorlevel%

:cli_msix

call :do_msix

exit /b %errorlevel%

:cli_msi

call :do_msi

exit /b %errorlevel%

:cli_clean

call :do_clean

exit /b %errorlevel%

:cli_run

call :do_run

exit /b %errorlevel%

:cli_version

call :do_version "%~2"

exit /b %errorlevel%

:cli_push

call :do_git_push "%~2"

exit /b %errorlevel%

:cli_help

call :do_help

exit /b 0



:do_build

echo.

echo Building portable dist...

%PYTHON_EXE% build\build_dist.py

if errorlevel 1 (

    echo Build failed.

    pause

    exit /b 1

)

echo.

echo Done: dist\AutoRAWCompressor

exit /b 0



:do_msix

echo.

echo Building MSIX package...

%PYTHON_EXE% build\build_msix.py --rebuild-dist

if errorlevel 1 (

    echo MSIX build failed.

    echo Install Windows SDK: winget install Microsoft.WindowsSDK.10.0.22621

    pause

    exit /b 1

)

echo.

echo Done: dist\AutoRAWCompressor-*.msix

echo        dist\AutoRAWCompressor-*-CHANGELOG.txt

exit /b 0



:do_msi

echo.

echo Building MSI installer...

%PYTHON_EXE% build\build_msi.py --rebuild-dist

if errorlevel 1 (

    echo MSI build failed.

    echo Install WiX Toolset 3.14 and Windows SDK (signtool).

    pause

    exit /b 1

)

echo.

echo Done: dist\AutoRAWCompressor-*.msi

echo        dist\AutoRAWCompressor-*-CHANGELOG.txt

exit /b 0



:do_clean

echo.

%PYTHON_EXE% build\build_dist.py --clean-only

if exist "dist\AutoRAWCompressor-*.msix" del /q "dist\AutoRAWCompressor-*.msix" 2>nul

if exist "dist\AutoRAWCompressor-*.msi" del /q "dist\AutoRAWCompressor-*.msi" 2>nul

if exist "dist\AutoRAWCompressor-*-CHANGELOG.txt" del /q "dist\AutoRAWCompressor-*-CHANGELOG.txt" 2>nul

if exist "build\msix\work" rmdir /s /q "build\msix\work" 2>nul

if exist "build\msi\work" rmdir /s /q "build\msi\work" 2>nul

echo Clean complete.

exit /b 0



:do_run

if not exist "dist\AutoRAWCompressor\AutoRAW-GUI.exe" (

    echo dist\AutoRAWCompressor\AutoRAW-GUI.exe not found. Run build first.

    exit /b 1

)

start "" "dist\AutoRAWCompressor\AutoRAW-GUI.exe"

echo GUI started.

exit /b 0



:do_version

echo.

set "NEW_VERSION=%~1"

if not defined NEW_VERSION set /p NEW_VERSION=Enter version [X.Y.Z.W.Codename]:

if not defined NEW_VERSION (

    echo Version update cancelled.

    exit /b 0

)

%PYTHON_EXE% build\set_version.py "%NEW_VERSION%"

if errorlevel 1 (

    echo Version update failed.

    exit /b 1

)

call "%~dp0_common.bat"

exit /b 0



:do_git_push

echo.

where git >nul 2>&1

if errorlevel 1 (

    echo Git is not installed or is not available in PATH.

    exit /b 1

)

if not exist ".git" (

    echo Not a git repository: %CD%

    exit /b 1

)

git -c "safe.directory=%CD%" remote get-url github >nul 2>&1

if errorlevel 1 (

    echo GitHub remote "github" is not configured. Nothing was committed.

    exit /b 1

)

echo Changes to commit:

git -c "safe.directory=%CD%" status --short

set "HAS_CHANGES="

for /f "delims=" %%C in ('git -c "safe.directory=%CD%" status --porcelain') do set "HAS_CHANGES=1"

if not defined HAS_CHANGES (

    echo Nothing to commit.

    exit /b 0

)

set "COMMIT_MESSAGE=%~1"

if not defined COMMIT_MESSAGE set /p COMMIT_MESSAGE=Commit message:

if not defined COMMIT_MESSAGE (

    echo Commit cancelled: empty message.

    exit /b 0

)

set "CONFIRM_PUSH="

set /p CONFIRM_PUSH=Commit ALL changes shown above and push to GitHub? [y/N]:

if /I not "%CONFIRM_PUSH%"=="Y" (

    echo Commit cancelled.

    exit /b 0

)

git -c "safe.directory=%CD%" add -A

if errorlevel 1 (

    echo Failed to stage changes.

    exit /b 1

)

git -c "safe.directory=%CD%" commit -m "%COMMIT_MESSAGE%"

if errorlevel 1 (

    echo Commit failed. Nothing was pushed.

    exit /b 1

)

echo.

echo Pushing current branch to GitHub...

git -c "safe.directory=%CD%" push -u github HEAD

if errorlevel 1 (

    echo Push failed. The commit remains available locally.

    exit /b 1

)

echo Commit and GitHub push completed.

exit /b 0



:do_help

echo.

echo Usage: build.bat [build^|msix^|msi^|clean^|run^|version [X.Y.Z.W.Codename]^|push ["message"]^|help]

echo.

echo   build  - compile portable dist to dist\AutoRAWCompressor

echo   msix   - build MSIX package into dist\

echo   msi    - build MSI installer into dist\

echo   clean  - remove dist and build cache

echo   run    - start GUI from dist

echo   version - set VERSION, Python constants, README and EXE metadata

echo   push    - commit all current changes and push the current branch to GitHub

echo.

echo MSIX requires Windows 10/11 SDK (MakeAppx + SignTool):

echo   winget install Microsoft.WindowsSDK.10.0.22621

echo.

echo MSI requires WiX Toolset 3.14 (heat, candle, light) + SignTool:

echo   https://github.com/wixtoolset/wix3/releases

echo.

echo First install on PC: run build\msix\install_cert.bat as Administrator,

echo then install the .msix or .msi package.

echo.

exit /b 0

