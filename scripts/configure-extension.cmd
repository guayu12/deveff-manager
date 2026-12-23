@echo off
setlocal
if not defined DEVEFF_PYTHON (
  echo Set DEVEFF_PYTHON to the existing DevEff backend Python executable.
  exit /b 2
)
if not exist "%DEVEFF_PYTHON%" (
  echo DEVEFF_PYTHON does not point to an existing executable.
  exit /b 2
)
if "%~2"=="" (
  echo Usage: configure.cmd "existing-selectors.yaml" "new-output-directory" ["source-entry"]
  exit /b 2
)
if "%~3"=="" (
  "%DEVEFF_PYTHON%" -IB "%~dp0tools\configure_shenbing.py" --selectors "%~f1" --output "%~f2"
) else (
  "%DEVEFF_PYTHON%" -IB "%~dp0tools\configure_shenbing.py" --selectors "%~f1" --output "%~f2" --source-entry "%~3"
)
exit /b %errorlevel%
