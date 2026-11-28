@echo off
rem Same as build-installer.bat, but packs the engine as a FOLDER so the app opens quickly (nothing to unpack on
rem every launch). Use this once on a Windows PC, install the result, and check the app opens faster. If it does
rem not start, use build-installer.bat as before: the app understands both layouts.
setlocal
cd /d "%~dp0"
where py >nul 2>nul || (echo Python is needed. & exit /b 1)
where node >nul 2>nul || (echo Node.js is needed. & exit /b 1)
where cargo >nul 2>nul || (echo Rust is needed. & exit /b 1)

echo === 1/3 Packaging the CRM engine as a folder ===
py -3 -m pip install -q -r backend\requirements.txt pyinstaller || goto fail
if exist backend-dist rmdir /s /q backend-dist
py -3 -m PyInstaller --noconfirm --clean --onedir --name dericbi-backend ^
  --distpath "%~dp0backend-dist\out" --workpath "%~dp0backend-dist\work" --specpath "%~dp0backend-dist\work" ^
  --collect-all playwright --add-data "%~dp0backend\static;static" ^
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on "%~dp0backend\main.py" || goto fail
move "backend-dist\out\dericbi-backend" "backend-dist\engine" >nul || goto fail

echo === 2/3 Installing app tooling ===
call npm install || goto fail

echo === 3/3 Building the installer ===
call npm run build -- --config src-tauri/tauri.folder.conf.json || goto fail
echo Done. Your installer is in src-tauri\target\release\bundle\nsis\
start "" "src-tauri\target\release\bundle\nsis"
exit /b 0

:fail
echo Something failed. Read the message above.
exit /b 1
