# -*- coding: utf-8 -*-
"""Build script for Hermes Model Switcher — Windows .exe with embedded icon."""
import os, sys, shutil, pathlib

APP_DIR   = pathlib.Path(__file__).resolve().parent
BUILD_DIR = APP_DIR / "build" / "HermesModelSwitcher"
SPEC_FILE = APP_DIR / "HermesModelSwitcher.spec"

# Определяем путь к Python в Wine-префиксе
WINE_PREFIX = pathlib.Path("/tmp/winepy312")
WINE_PYTHON = WINE_PREFIX / "drive_c" / "Program Files" / "Python312" / "python.exe"

if not WINE_PYTHON.exists():
    import glob
    candidates = list(WINE_PREFIX.glob("**/python.exe"))
    if candidates:
        WINE_PYTHON = candidates[0]
        print(f"[!] Python найден: {WINE_PYTHON}")
    else:
        print("[!] Python в Wine не найден, используется текущий python")
        WINE_PYTHON = sys.executable

print(f"[*] Используется Python: {WINE_PYTHON}")

# Очищаем старую сборку
for d in [BUILD_DIR, APP_DIR / "dist"]:
    if d.exists():
        shutil.rmtree(d)
for f in [SPEC_FILE, APP_DIR / "HermesModelSwitcher.exe"]:
    if f.exists():
        f.unlink()

# Генерируем spec-файл
spec_content = f'''# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['{APP_DIR / "hermes_model_switcher.py"}'],
    pathex=[],
    binaries=[],
    datas=[
        ('{APP_DIR / "icon.ico"}', '.'),
    ],
    hiddenimports=[
        'winotify',
        'pystray',
        'PIL',
        'PIL._imaging',
        '_certifi',
        'cryptography',
        'cryptography.hazmat.backends',
        'cryptography.hazmat.primitives.ciphers',
        'yaml',
        'paramiko',
        'paramiko.transport',
        'paramiko.ecdsakey',
        'paramiko.ed25519key',
        'paramiko.rsakey',
        'paramiko.dsskey',
        'bcrypt',
        'pynacl',
    ],
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes=[
        'gi',
        'gi.repository',
        'gi.overrides',
        'PyObjCTools',
        'PyObjC',
        'numpy',
        'brotli',
        'h2',
        'kaitaistruct',
        'cryptography.hazmat.bindings._rust',
        'cryptography.hazmat.bindings._padding',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    '{APP_DIR / "icon.ico"}',
    name='HermesModelSwitcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='{APP_DIR / "icon.ico"}',
)
'''
SPEC_FILE.write_text(spec_content, encoding="utf-8")
print("[+] spec-файл создан")

# Запускаем сборку через Wine Python
import subprocess
cmd = [
    str(WINE_PYTHON), "-m", "PyInstaller",
    "--onefile", "--windowed",
    "--name", "HermesModelSwitcher",
    f"--icon={APP_DIR / 'icon.ico'}",
    "--clean",
    str(APP_DIR / "hermes_model_switcher.py"),
]
print(f"[*] Команда: {' '.join(cmd)}")
result = subprocess.run(cmd, capture_output=True, text=True, cwd=str(APP_DIR))
print(result.stdout[-2000:] if result.stdout else "")
print(result.stderr[-2000:] if result.stderr else "")
print(f"[*] Exit code: {result.returncode}")

exe_out = APP_DIR / "dist" / "HermesModelSwitcher.exe"
if exe_out.exists():
    size = exe_out.stat().st_size
    print(f"[+] Сборка УСПЕШНА: {exe_out} ({size:,} байт = {size/1024/1024:.1f} МБ)")
    shutil.copy2(exe_out, APP_DIR / "HermesModelSwitcher.exe")
    print("[+] Скопировано в корень проекта")
else:
    print("[-] ОШИБКА: exe не найден по ожидаемому пути")