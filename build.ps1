# Сборка исполняемого файла для Windows (п. 3.5 ТЗ)
# Запуск из корня проекта в PowerShell:  .\build.ps1
# Требуется: Python 3.10+, установленные зависимости (см. requirements.txt)

$ErrorActionPreference = "Stop"

Write-Host "Установка зависимостей..."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller

Write-Host "Сборка exe (onefile, без консоли)..."
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --name ScheduleBuilder `
    --paths src `
    --hidden-import openpyxl `
    --hidden-import reportlab `
    --hidden-import tkcalendar `
    --hidden-import babel `
    --hidden-import app.calendar_norm `
    src/main.py

Write-Host ""
Write-Host "Готово. Исполняемый файл: dist\ScheduleBuilder.exe"
Write-Host "Для переноса на другой ПК достаточно скопировать этот файл;"
Write-Host "данные сохраняются рядом с программой (или в %APPDATA%)."
