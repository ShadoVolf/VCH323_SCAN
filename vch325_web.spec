# Спецификация PyInstaller: сборка vch325_web.exe в один файл (этап 10,
# раздел 9.11, таблица 24).
#
# Задача 1: one-file c шаблонами, статикой, схемой create_tables.sql;
# шрифты matplotlib подхватываются его хуком (кириллица на графиках).
# Задача 2: settings.cfg создаётся при первом запуске рядом с exe —
# правка настроек не требует пересборки.
# Задача 3: проверка сборки на чистой Windows 10/11 без Python —
# на стенде (в этом окружении Linux, PyInstaller-прогон не требуется).
# Задача 4: сборка — tools/make_exe.bat; примечание об антивирусе — там же.

# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['webapp.py'],
    pathex=[],
    binaries=[],
    datas=[
        # шаблоны и статика веб-интерфейса (этапы 1–8)
        ('templates/*.html', 'templates'),
        ('static/*', 'static'),
        # схема MySQL — автосоздание при первом старте (этап 7, задача 1)
        ('tools/create_tables.sql', 'tools'),
    ],
    hiddenimports=[
        # фоновые потоки и драйверы (ленивые импорты в коде)
        'pywinauto',
        'watchdog.observers.polling',
        'uvicorn.logging',
        'uvicorn.loops.auto',
        'uvicorn.protocols.http.auto',
        'mysql.connector',
        'matplotlib.backends.backend_agg',
    ],
    hookspath=[],
    hooks_config={},
    runtime_hooks=[],
    excludes=['tkinter', 'pytest'],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='vch325_web',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    console=True,                      # окно консоли: журнал запуска
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
