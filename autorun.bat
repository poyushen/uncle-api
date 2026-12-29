@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1

if not defined UNCLE_DB_NAME set "UNCLE_DB_NAME=PRAISE"
set "PYTHONIOENCODING=utf-8"
python migrate_group_id.py --database "%UNCLE_DB_NAME%" --apply --confirm-database "%UNCLE_DB_NAME%" > "%~dp0migration.log" 2>&1
if errorlevel 1 (
    echo Database migration failed. See "%~dp0migration.log".
    exit /b 1
)

python -m uvicorn api:app --host 0.0.0.0 --port 8000
exit /b %errorlevel%
