@echo off
rem Воспроизводимая сборка vch325_web.exe — этап 10, задача 4 (таблица 24).
rem Запуск на машине разработчика (Windows, Python 3.11+):
rem   pip install -r requirements.txt pyinstaller
rem   tools\make_exe.bat
rem Результат: dist\vch325_web.exe (one-file).
rem
rem Проверка (задача 3): чистая виртуальная машина Windows 10/11 без
rem Python: скопировать exe в пустую папку, запустить, открыть
rem http://localhost:8000 — панель управления в LAN.
rem
rem ПРИМЕЧАНИЕ ОБ АНТИВИРУСЕ: PyInstaller-архивы (one-file) иногда
rem вызывают эвристические срабатывания антивируса из-за самораспаковки
rem во временную папку. Это ложное срабатывание: добавьте папку сборки
rem dist\ в исключения или подпишите exe; код не содержит вредоносных
rem инструкций и доступен для аудита (репозиторий VCH323_SCAN).

where pyinstaller >nul 2>nul || (
  echo pyinstaller не найден: pip install pyinstaller
  exit /b 1
)

pyinstaller --clean --noconfirm vch325_web.spec || exit /b 1

echo.
echo Готово: dist\vch325_web.exe
echo Рядом с exe при первом запуске создастся settings.cfg ^(задача 2^):
echo заполните host/user/password MySQL, data_dir ПО VCH325 и перезапустите.
