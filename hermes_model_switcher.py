#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hermes Model Switcher – Windows GUI приложение для быстрого переключения моделей OpenRouter.

Использование:
  python hermes_model_switcher.py          # обычный запуск
  pythonw hermes_model_switcher.py         # без консольного окна
  pyinstaller --onefile --windowed --name HermesModelSwitcher hermes_model_switcher.py

Зависимости:
  pip install pyinstaller winotify pystray Pillow requests pyyaml cryptography paramiko
"""

import os
import sys
import json
import subprocess
import shutil
import threading
import logging
import logging.handlers
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import yaml
import requests
from cryptography.fernet import Fernet

# ---------- Попытка импорта paramiko (SSH) ----------
PARAMIKO_AVAILABLE = False
try:
    import paramiko
    PARAMIKO_AVAILABLE = True
except ImportError:
    pass

# ---------- Параметры приложения ----------
APP_NAME = "Hermes Model Switcher"
APP_VERSION = "2.0.0"
LOG_FILE = Path(__file__).with_name("hermes_model_switcher.log")

# Определяем домашнюю директорию кросс-платформенно
if os.name == "nt":
    _config_home = os.getenv("USERPROFILE") or str(Path.home())
else:
    _config_home = os.getenv("HOME") or str(Path.home())

CONFIG_DIR = Path(_config_home) / ".hermes"
CONFIG_FILE = CONFIG_DIR / "config.yaml"
KEY_FILE = Path(__file__).parent / "secret.key"
ENC_KEY_FILE = Path(__file__).parent / "api_key.enc"
SSH_CREDS_FILE = Path(__file__).parent / "ssh_creds.enc"

OPENROUTER_API = "https://openrouter.ai/api/v1/models"

# Ценовые пороги (USD за 1000 токенов)
PRICE_TIERS = {
    "free":       0.0,
    "very_cheap": 0.0005,
    "cheap":      0.002,
    "medium":     0.01,
    "expensive":   0.05,
}

TIER_LABELS = {
    "free":           "Бесплатные",
    "very_cheap":     "Очень дешёвые",
    "cheap":          "Дешёвые",
    "medium":         "Средние",
    "expensive":      "Дорогие",
    "very_expensive": "Очень дорогие",
    "unknown":        "Неизвестные",
}

TIER_ORDER       = ["free", "very_cheap", "cheap", "medium", "expensive", "very_expensive", "unknown"]
TIER_COLORS      = {"free": "#2ecc71", "very_cheap": "#27ae60", "cheap": "#3498db", "medium": "#f39c12", "expensive": "#e67e22", "very_expensive": "#e74c3c", "unknown": "#95a5a6"}


# ---------- Логирование ----------
logger_root = logging.getLogger()
logger_root.setLevel(logging.DEBUG)
LOG_FORMAT = logging.Formatter("%(asctime)s [%(levelname)-8s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

try:
    file_handler = logging.handlers.RotatingFileHandler(LOG_FILE, encoding="utf-8", maxBytes=1_000_000, backupCount=3)
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(LOG_FORMAT)
    logger_root.addHandler(file_handler)
except (PermissionError, OSError):
    import tempfile
    fb = Path(tempfile.gettempdir()) / "hermes_model_switcher.log"
    file_handler = logging.handlers.RotatingFileHandler(fb, encoding="utf-8", maxBytes=1_000_000, backupCount=3)
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(LOG_FORMAT)
    logger_root.addHandler(file_handler)

console_handler = logging.StreamHandler(sys.stdout)
console_handler.setLevel(logging.INFO)
console_handler.setFormatter(LOG_FORMAT)
logger_root.addHandler(console_handler)
log = logging.getLogger(APP_NAME)


def set_log_level(level):
    console_handler.setLevel(level)
    log.info(f"Уровень логирования: {logging.getLevelName(level)}")


# ---------- Уведомления ----------
def send_windows_notification(title, message):
    try:
        from winotify import Notification
        n = Notification(app_id="Hermes Model Switcher", title=title, msg=message.replace("\n", " | "), duration="short")
        n.show()
        log.debug(f"Уведомление (winotify): {title}")
        return
    except ImportError:
        pass
    except Exception as e:
        log.debug(f"winotify: {e}")

    try:
        from plyer import notification as plyer_nf
        plyer_nf.notify(title=title, message=message.replace("\n", " | "), timeout=5)
        return
    except ImportError:
        pass
    except Exception as e:
        log.debug(f"plyer: {e}")

    log.info(f"Уведомление пропущено (нет модулей): {title}")


# ---------- Криптография ----------
def get_encryption_key():
    if KEY_FILE.exists():
        return KEY_FILE.read_bytes()
    key = Fernet.generate_key()
    KEY_FILE.write_bytes(key)
    try:
        KEY_FILE.chmod(0o600)
    except OSError:
        pass
    return key


def encrypt_data(data):
    return Fernet(get_encryption_key()).encrypt(data.encode())


def decrypt_data(enc_bytes):
    return Fernet(get_encryption_key()).decrypt(enc_bytes).decode()


def encrypt_api_key(api_key):
    ENC_KEY_FILE.write_bytes(encrypt_data(api_key))
    log.info("API-ключ зашифрован и сохранён.")


def decrypt_api_key():
    if not ENC_KEY_FILE.exists():
        raise FileNotFoundError("Encrypted API key not found")
    return decrypt_data(ENC_KEY_FILE.read_bytes())


def store_api_key(api_key):
    encrypt_api_key(api_key)


def load_api_key():
    try:
        return decrypt_api_key()
    except Exception as e:
        log.warning(f"Не удалось загрузить ключ: {e}")
        return ""


# ---------- SSH credentials ----------
def save_ssh_creds(host, port, username, password=None, key_path=None):
    """Сохранить учётные данные SSH (зашифрованно)."""
    creds = {
        "host": host,
        "port": int(port),
        "username": username,
    }
    if password:
        creds["password"] = password
    if key_path:
        creds["key_path"] = key_path
    SSH_CREDS_FILE.write_bytes(encrypt_data(json.dumps(creds)))
    log.info("SSH-учётные данные сохранены.")


def load_ssh_creds():
    """Загрузить учётные данные SSH."""
    if not SSH_CREDS_FILE.exists():
        return {}
    try:
        return json.loads(decrypt_data(SSH_CREDS_FILE.read_bytes()))
    except Exception as e:
        log.warning(f"Не удалось загрузить SSH-учётные данные: {e}")
        return {}


def ssh_connect(creds, timeout=15):
    """Подключиться по SSH и вернуть SSHClient."""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    hostname = creds["host"]
    port = creds.get("port", 22)
    username = creds["username"]

    if "key_path" in creds and creds["key_path"]:
        private_key = None
        key_path = creds["key_path"]
        # Попытка разных форматов ключей
        for cls in (paramiko.RSAKey, paramiko.ECDSAKey, paramiko.Ed25519Key):
            try:
                private_key = cls.from_private_key_file(key_path)
                break
            except Exception:
                continue
        if private_key is None:
            # Попробовать с паролной фразой
            passphrase = creds.get("passphrase", "")
            for cls in (paramiko.RSAKey, paramiko.ECDSAKey, paramiko.Ed25519Key):
                try:
                    private_key = cls.from_private_key_file(key_path, password=passphrase)
                    break
                except Exception:
                    continue
        if private_key is None:
            raise Exception(f"Не удалось загрузить SSH-ключ из {key_path}")
        client.connect(hostname, port=port, username=username, pkey=private_key, timeout=timeout)
    elif "password" in creds and creds["password"]:
        client.connect(hostname, port=port, username=username, password=creds["password"], timeout=timeout)
    else:
        # Агент SSH (возможно, уже настроен)
        try:
            client.connect(hostname, port=port, username=username, timeout=timeout)
        except paramiko.ssh_exception.SSHException:
            raise Exception("Нет пароля, ключа или SSH-агента. Укажите пароль или путь к ключу.")

    return client


def write_remote_config(ssh_creds, model_id):
    """Записать конфиг на удалённый сервер через SSH."""
    if not PARAMIKO_AVAILABLE:
        raise ImportError("paramiko не установлен. Установите: pip install paramiko")

    client = ssh_connect(ssh_creds)
    try:
        # Определяем путь к конфигу на сервере
        hermes_home = os.environ.get("HERMES_HOME_SERVER", "")
        if hermes_home:
            remote_config_dir = Path(hermes_home)
        else:
            # Определяем стандартный путь на сервере
            stdin, stdout, stderr = client.exec_command("uname -s")
            remote_os = stdout.read().decode().strip()
            if remote_os == "Darwin":
                remote_config_dir = Path.home() / ".config" / "hermes"
            else:
                # Linux: проверяем XDG_CONFIG_HOME
                stdin2, stdout2, stderr2 = client.exec_command(
                    'echo "${XDG_CONFIG_HOME:-$HOME/.config}/hermes"'
                )
                remote_config_dir = Path(stdout2.read().decode().strip())

        remote_config_file = remote_config_dir / "config.yaml"
        remote_config_dir_str = str(remote_config_dir)

        # Создаём директорию на сервере
        sftp = client.open_sftp()
        try:
            sftp.mkdir(remote_config_dir_str)
        except IOError:
            pass  # Уже существует

        # Читаем текущий конфиг с сервера (если есть)
        cfg = {}
        try:
            with sftp.file(str(remote_config_file), "r") as f:
                content = f.read().decode("utf-8")
                if content.strip():
                    cfg = yaml.safe_load(content) or {}
        except IOError:
            pass  # Файл ещё не существует

        # Обновляем конфиг
        if "model" not in cfg or not isinstance(cfg.get("model"), dict):
            cfg["model"] = {}
        cfg["model"]["default"] = model_id
        cfg["model"]["provider"] = "openrouter"

        # Записываем обратно
        new_content = yaml.dump(cfg, default_flow_style=False, sort_keys=False)
        with sftp.file(str(remote_config_file), "w") as f:
            f.write(new_content)
        sftp.close()

        # Также выполняем hermes config set для надёжности
        try:
            cmd_set_default = f'hermes config set model.default {model_id}'
            cmd_set_provider = "hermes config set model.provider openrouter"
            stdin3, stdout3, stderr3 = client.exec_command(cmd_set_default)
            exit_code1 = stdout3.channel.recv_exit_status()
            stdin4, stdout4, stderr4 = client.exec_command(cmd_set_provider)
            exit_code2 = stdout4.channel.recv_exit_status()
            if exit_code1 == 0 and exit_code2 == 0:
                log.info("Hermes CLI на сервере обновил конфиг.")
            else:
                log.warning(f"hermes CLI exit codes: {exit_code1}, {exit_code2}")
        except Exception as e:
            log.warning(f"Не удалось выполнить hermes CLI на сервере: {e}")

        log.info(f"Конфиг на сервере обновлён: model.default={model_id}, model.provider=openrouter")
        return True
    finally:
        client.close()


def hermes_cli_set_remote(ssh_creds, model_id):
    """Выполнить hermes config set на удалённом сервере."""
    if not PARAMIKO_AVAILABLE:
        raise ImportError("paramiko не установлен.")

    client = ssh_connect(ssh_creds)
    try:
        cmd1 = f'hermes config set model.default {model_id}'
        cmd2 = "hermes config set model.provider openrouter"
        _, stdout1, stderr1 = client.exec_command(cmd1)
        exit1 = stdout1.channel.recv_exit_status()
        _, stdout2, stderr2 = client.exec_command(cmd2)
        exit2 = stdout2.channel.recv_exit_status()
        if exit1 == 0 and exit2 == 0:
            log.info("Hermes CLI на сервере обновлён.")
            return True
        else:
            log.error(f"SSH hermes CLI ошибка: exit1={exit1}, exit2={exit2}")
            return False
    finally:
        client.close()


# ---------- Путь к конфигу Hermes ----------
def _get_hermes_config_dir():
    """Return the directory where Hermes stores config.yaml."""
    hermes_home = os.environ.get("HERMES_HOME")
    if hermes_home:
        return Path(hermes_home)
    if os.name == "nt":
        appdata = os.getenv("APPDATA", "")
        if appdata:
            return Path(appdata) / "hermes-agent"
        return Path.home() / ".hermes"
    else:
        xdg = os.getenv("XDG_CONFIG_HOME", "")
        if xdg:
            return Path(xdg) / "hermes"
        return Path.home() / ".config" / "hermes"


LOCAL_CONFIG_DIR = _get_hermes_config_dir()
LOCAL_CONFIG_FILE = LOCAL_CONFIG_DIR / "config.yaml"


def write_hermes_cfg_local(model_id):
    cfg = {}
    try:
        LOCAL_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if LOCAL_CONFIG_FILE.exists():
            try:
                cfg = yaml.safe_load(LOCAL_CONFIG_FILE.read_text(encoding="utf-8")) or {}
            except Exception:
                cfg = {}
        if "model" not in cfg or not isinstance(cfg.get("model"), dict):
            cfg["model"] = {}
        cfg["model"]["default"] = model_id
        cfg["model"]["provider"] = "openrouter"
        LOCAL_CONFIG_FILE.write_text(yaml.dump(cfg, default_flow_style=False, sort_keys=False), encoding="utf-8")
        log.info(f"Локальный конфиг обновлён: model.default={model_id}")
        return True
    except Exception as e:
        log.error(f"Ошибка записи локального конфига: {e}")
        return False


def hermes_cli_set_local(model_id):
    hermes_cmd = shutil.which("hermes")
    if not hermes_cmd:
        return False
    try:
        subprocess.run([hermes_cmd, "config", "set", "model.default", model_id],
                       check=True, capture_output=True, text=True, timeout=10)
        subprocess.run([hermes_cmd, "config", "set", "model.provider", "openrouter"],
                       check=True, capture_output=True, text=True, timeout=10)
        log.info("Локальный Hermes CLI обновил конфиг.")
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.error(f"Ошибка локального Hermes CLI: {e}")
        return False


def set_env_vars(model_id):
    os.environ["HERMES_MODEL"] = model_id
    os.environ["HERMES_PROVIDER"] = "openrouter"


def create_desktop_shortcut():
    try:
        desktop = Path(os.getenv("USERPROFILE", "")) / "Desktop"
        if not desktop.exists():
            desktop = Path.home() / "Desktop"
        target = Path(sys.executable)
        script = Path(__file__).resolve()
        args = f'"{script}"' if "python" in target.name.lower() else ""
        ps = f"""
        $Ws = New-Object -ComObject WScript.Shell
        $S = $Ws.CreateShortcut((Join-Path '{desktop}' '{APP_NAME}.lnk'))
        $S.TargetPath = "{target}"
        $S.Arguments = "{args}"
        $S.WorkingDirectory = "{script.parent}"
        $S.Description = "{APP_NAME}"
        $S.Save()
        """
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, timeout=30)
        log.info("Ярлык создан.")
        return True
    except Exception as e:
        log.error(f"Ошибка ярлыка: {e}")
        return False


def check_for_updates():
    try:
        r = requests.get("https://api.github.com/repos/nousresearch/hermes-agent/releases/latest", timeout=10)
        if r.status_code == 200:
            tag = r.json().get("tag_name", "")
            if tag and tag != APP_VERSION:
                return tag
    except Exception:
        pass
    return None


# ---------- GUI ----------
class HermesSwitcherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1000x720")
        self.minsize(850, 580)
        self.resizable(True, True)
        self._setup_icon()
        self.models = []
        self.filtered = []
        self.current_model = tk.StringVar()
        self.current_provider = tk.StringVar()
        self.search_var = tk.StringVar()
        self.category_var = tk.StringVar(value="Все")
        self.log_level_var = tk.StringVar(value="INFO")
        self.status_var = tk.StringVar(value="Готов к работе")
        self.selected_price = tk.StringVar()
        self.mode_var = tk.StringVar(value="local")  # "local" или "remote"

        # SSH переменные
        self.ssh_host = tk.StringVar()
        self.ssh_port = tk.StringVar(value="22")
        self.ssh_user = tk.StringVar()
        self.ssh_pass = tk.StringVar()
        self.ssh_key = tk.StringVar()

        # Загружаем сохранённые SSH-учётные данные
        self._load_ssh_creds()

        self._create_widgets()
        self._create_menu()
        self._setup_tray_icon()
        self._load_current_config()
        if not load_api_key():
            self._set_status("Нужен API-ключ OpenRouter", "orange")
        else:
            self._refresh_models()
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

    def _load_ssh_creds(self):
        creds = load_ssh_creds()
        if creds:
            self.ssh_host.set(creds.get("host", ""))
            self.ssh_port.set(str(creds.get("port", 22)))
            self.ssh_user.set(creds.get("username", ""))
            self.ssh_pass.set(creds.get("password", ""))
            self.ssh_key.set(creds.get("key_path", ""))

    def _setup_icon(self):
        try:
            from PIL import Image, ImageTk, ImageDraw
            img = Image.new("RGB", (64, 64), color=(30, 144, 255))
            dc = ImageDraw.Draw(img)
            dc.rectangle([8, 8, 56, 56], fill=(25, 118, 210))
            dc.text((16, 20), "HMS", fill=(255, 255, 255))
            self._icon_img = ImageTk.PhotoImage(img)
            self.iconphoto(True, self._icon_img)
        except Exception:
            pass

    def _create_menu(self):
        menubar = tk.Menu(self)
        fm = tk.Menu(menubar, tearoff=0)
        fm.add_command(label="Обновить (F5)", command=self._refresh_models)
        fm.add_command(label="Ярлык на рабочем столе", command=self._on_create_shortcut)
        fm.add_separator()
        fm.add_command(label="Проверить обновления", command=self._check_updates)
        fm.add_separator()
        fm.add_command(label="Выход", command=self._quit_app)
        menubar.add_cascade(label="Файл", menu=fm)
        em = tk.Menu(menubar, tearoff=0)
        em.add_command(label="Вставить API-ключ", command=self._paste_api_key)
        menubar.add_cascade(label="Правка", menu=em)

        # Меню SSH
        sm = tk.Menu(menubar, tearoff=0)
        sm.add_command(label="Проверить SSH-соединение", command=self._test_ssh)
        menubar.add_cascade(label="SSH", menu=sm)

        hm = tk.Menu(menubar, tearoff=0)
        hm.add_command(label="О программе", command=self._about)
        menubar.add_cascade(label="Помощь", menu=hm)
        self.config(menu=menubar)
        self.bind("<F5>", lambda e: self._refresh_models())
        self.bind("<Return>", lambda e: self._apply_selected())
        self.bind("<Double-Button-1>", lambda e: self._apply_selected())

    def _create_widgets(self):
        pad = {"padx": 6, "pady": 4}

        # === Верхняя панель: API-ключ и SSH ===
        top = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        top.pack(fill="x", **pad)

        # --- API-ключ ---
        api_frame = ttk.LabelFrame(top, text=" API-ключ OpenRouter ")
        top.add(api_frame, weight=2)

        ttk.Label(api_frame, text="API-ключ:").grid(row=0, column=0, sticky="w", padx=5, pady=4)
        self.key_entry = ttk.Entry(api_frame, width=40, show="*")
        self.key_entry.grid(row=0, column=1, padx=5, pady=4, sticky="w")
        api = load_api_key()
        if api:
            self.key_entry.insert(0, api)
        ttk.Button(api_frame, text="💾 Сохранить", command=self._save_key).grid(row=0, column=2, padx=5, pady=4)
        api_frame.columnconfigure(1, weight=1)

        # --- SSH ---
        ssh_frame = ttk.LabelFrame(top, text=" SSH (удалённый сервер) ")
        top.add(ssh_frame, weight=2)

        # Режим подключения
        ttk.Label(ssh_frame, text="Режим:").grid(row=0, column=0, sticky="w", padx=5, pady=4)
        self.mode_combo = ttk.Combobox(ssh_frame, textvariable=self.mode_var, width=12,
                                       values=["local", "remote"], state="readonly")
        self.mode_combo.grid(row=0, column=1, padx=5, pady=4, sticky="w")
        self.mode_combo.bind("<<ComboboxSelected>>", lambda e: self._toggle_mode())

        ttk.Label(ssh_frame, text="Хост:").grid(row=0, column=2, sticky="w", padx=5, pady=4)
        self.ssh_host_entry = ttk.Entry(ssh_frame, textvariable=self.ssh_host, width=18)
        self.ssh_host_entry.grid(row=0, column=3, padx=5, pady=4)

        ttk.Label(ssh_frame, text="Порт:").grid(row=0, column=4, sticky="w", padx=2, pady=4)
        self.ssh_port_entry = ttk.Entry(ssh_frame, textvariable=self.ssh_port, width=5)
        self.ssh_port_entry.grid(row=0, column=5, padx=2, pady=4)

        ttk.Label(ssh_frame, text="Пользователь:").grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self.ssh_user_entry = ttk.Entry(ssh_frame, textvariable=self.ssh_user, width=18)
        self.ssh_user_entry.grid(row=1, column=1, padx=5, pady=2)

        ttk.Label(ssh_frame, text="Пароль:").grid(row=1, column=2, sticky="w", padx=5, pady=2)
        self.ssh_pass_entry = ttk.Entry(ssh_frame, textvariable=self.ssh_pass, width=15, show="*")
        self.ssh_pass_entry.grid(row=1, column=3, padx=5, pady=2)

        ttk.Label(ssh_frame, text="Ключ (путь):").grid(row=1, column=4, sticky="w", padx=2, pady=2)
        self.ssh_key_entry = ttk.Entry(ssh_frame, textvariable=self.ssh_key, width=20)
        self.ssh_key_entry.grid(row=1, column=5, padx=2, pady=2, sticky="w")

        ttk.Button(ssh_frame, text="💾 Сохранить SSH", command=self._save_ssh).grid(row=0, column=6, rowspan=2, padx=10, pady=4)
        ttk.Button(ssh_frame, text="🔌 Проверить", command=self._test_ssh).grid(row=0, column=7, rowspan=2, padx=5, pady=4)

        ssh_notice = "Доступные комбинации: пароль, ключ, или SSH-агент. Сохраните SSH чтобы использовать remote-режим."
        ttk.Label(ssh_frame, text=ssh_notice, foreground="gray").grid(row=2, column=0, columnspan=8, sticky="w", padx=5, pady=2)

        if not PARAMIKO_AVAILABLE:
            ttk.Label(ssh_frame, text="⚠ paramiko не установлен!", foreground="red").grid(row=2, column=0, columnspan=8, sticky="w", padx=5, pady=2)

        # === Фильтры ===
        ff = ttk.LabelFrame(self, text=" Фильтры ")
        ff.pack(fill="x", **pad)
        ttk.Label(ff, text="Поиск:").grid(row=0, column=0, padx=5, pady=4, sticky="w")
        self.search_entry = ttk.Entry(ff, textvariable=self.search_var, width=30)
        self.search_entry.grid(row=0, column=1, padx=5, pady=4, sticky="w")
        self.search_entry.bind("<KeyRelease>", lambda e: self._apply_filters())
        ttk.Label(ff, text="Категория:").grid(row=0, column=2, padx=5, pady=4, sticky="w")
        self.category_combo = ttk.Combobox(ff, textvariable=self.category_var, width=16,
            values=["Все"] + [TIER_LABELS[k] for k in TIER_ORDER], state="readonly")
        self.category_combo.grid(row=0, column=3, padx=5, pady=4)
        self.category_combo.bind("<<ComboboxSelected>>", lambda e: self._apply_filters())
        ttk.Button(ff, text="🔄 Обновить", command=self._refresh_models).grid(row=0, column=4, padx=5, pady=4)
        ttk.Button(ff, text="🖱️ Ярлык", command=self._on_create_shortcut).grid(row=0, column=5, padx=5, pady=4)
        ff.columnconfigure(1, weight=1)

        # === Основная область ===
        mp = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        mp.pack(fill="both", expand=True, **pad)

        # --- Список моделей ---
        lf = ttk.LabelFrame(mp, text=" Модели OpenRouter ")
        mp.add(lf, weight=3)
        columns = ("model", "name", "price")
        self.model_tree = ttk.Treeview(lf, columns=columns, show="headings", selectmode="browse", height=18)
        self.model_tree.heading("model", text="ID модели"); self.model_tree.heading("name", text="Название")
        self.model_tree.heading("price", text="Цена/1K"); self.model_tree.column("model", width=320)
        self.model_tree.column("name", width=200); self.model_tree.column("price", width=120)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.model_tree.yview)
        self.model_tree.configure(yscrollcommand=sb.set)
        self.model_tree.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.model_tree.bind("<Double-1>", lambda e: self._apply_selected())
        self.model_tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # --- Детали ---
        df = ttk.LabelFrame(mp, text=" Детали ")
        mp.add(df, weight=2)
        ttk.Label(df, text="Текущая модель:").grid(row=0, column=0, sticky="w", padx=5, pady=3)
        ttk.Entry(df, textvariable=self.current_model, width=45, state="readonly").grid(row=0, column=1, padx=5, pady=3, sticky="w")
        ttk.Label(df, text="Провайдер:").grid(row=1, column=0, sticky="w", padx=5, pady=3)
        ttk.Entry(df, textvariable=self.current_provider, width=15, state="readonly").grid(row=1, column=1, padx=5, pady=3, sticky="w")
        ttk.Label(df, text="Цена:").grid(row=2, column=0, sticky="w", padx=5, pady=3)
        ttk.Entry(df, textvariable=self.selected_price, width=20, state="readonly").grid(row=2, column=1, padx=5, pady=3, sticky="w")
        bf = ttk.Frame(df); bf.grid(row=3, column=0, columnspan=2, pady=10)
        ttk.Button(bf, text="✅ Применить", command=self._apply_selected).pack(side="left", padx=5)
        ttk.Button(bf, text="↩ Сбросить", command=self._load_current_config).pack(side="left", padx=5)
        ttk.Button(df, text="📋 Копировать ID", command=self._copy_model_id).grid(row=4, column=0, columnspan=2, pady=5)

        # Режим индикатор
        self.mode_label_var = tk.StringVar(value="Режим: local (локальный)")
        ttk.Label(df, textvariable=self.mode_label_var, foreground="blue", font=("Segoe UI", 9, "bold")).grid(row=5, column=0, columnspan=2, sticky="w", padx=5, pady=5)

        ttk.Label(df, text="Информация:").grid(row=6, column=0, sticky="nw", padx=5, pady=3)
        self.detail_text = scrolledtext.ScrolledText(df, width=40, height=10, wrap=tk.WORD, font=("Consolas", 9))
        self.detail_text.grid(row=7, column=0, columnspan=2, padx=5, pady=3, sticky="nsew")
        df.rowconfigure(7, weight=1); df.columnconfigure(1, weight=1)

        # === Статус ===
        bo = ttk.LabelFrame(self, text=" Статус ")
        bo.pack(fill="x", **pad)
        self.status_label = ttk.Label(bo, textvariable=self.status_var, foreground="blue")
        self.status_label.pack(side="left", padx=10, pady=4)
        ttk.Label(bo, text="Лог:").pack(side="right", padx=5, pady=4)
        lc = ttk.Combobox(bo, textvariable=self.log_level_var, width=8,
                           values=["DEBUG","INFO","WARNING","ERROR"], state="readonly")
        lc.pack(side="right", padx=5, pady=4); lc.bind("<<ComboboxSelected>>", self._on_log_level_changed)
        self.progress = ttk.Progressbar(bo, mode="indeterminate", length=150)
        self.progress.pack(side="right", padx=10, pady=4)

    def _toggle_mode(self):
        mode = self.mode_var.get()
        if mode == "local":
            self.mode_label_var.set("Режим: local (локальный)")
            self.status_var.set("Локальный режим — конфиг пишется на эту машину")
        else:
            self.mode_label_var.set("Режим: remote (SSH) → " + self.ssh_host.get())
            self.status_var.set("Remote-режим — конфиг пишется на сервер через SSH")

    def _save_ssh(self):
        host = self.ssh_host.get().strip()
        port = self.ssh_port.get().strip() or "22"
        user = self.ssh_user.get().strip()
        password = self.ssh_pass.get()
        key_path = self.ssh_key.get().strip()

        if not host:
            messagebox.showwarning("Ошибка", "Введите хост SSH-сервера"); return
        if not user:
            messagebox.showwarning("Ошибка", "Введите имя пользователя"); return
        if not password and not key_path:
            messagebox.showwarning("Ошибка", "Укажите пароль или путь к SSH-ключу"); return

        # Сохраняем только непустые данные
        creds = {"host": host, "port": port, "username": user}
        if password:
            creds["password"] = password
        if key_path:
            creds["key_path"] = key_path

        # Не сохраняем пароль в открытом виде — шифруем
        self._raw_save_ssh_creds(creds)
        self._set_status("SSH-учётные данные сохранены", "green")

    def _raw_save_ssh_creds(self, creds):
        SSH_CREDS_FILE.write_bytes(encrypt_data(json.dumps(creds)))

    def _test_ssh(self):
        creds = self._gather_ssh_creds()
        if not creds.get("host"):
            messagebox.showwarning("Ошибка", "Введите SSH-хост"); return
        if not PARAMIKO_AVAILABLE:
            messagebox.showerror("Ошибка", "paramiko не установлен!\nУстановите: pip install paramiko"); return
        self._set_status("Подключение к серверу...", "orange")
        self.update()
        try:
            client = ssh_connect(creds, timeout=10)
            client.close()
            client2 = ssh_connect(creds)
            stdin, stdout, stderr = client2.exec_command("echo 'OK'")
            result = stdout.read().decode().strip()
            client2.close()
            if result == "OK":
                self._set_status("SSH-соединение ОК ✓", "green")
                messagebox.showinfo("SSH", "Соединение успешно!\nСервер отвечает.")
                # Сохраняем если пароль был введён
                self._save_ssh()
            else:
                self._set_status("SSH: неожиданный ответ", "red")
        except Exception as e:
            self._set_status(f"SSH ошибка: {e}", "red")
            messagebox.showerror("SSH Ошибка", str(e))

    def _gather_ssh_creds(self):
        return {
            "host": self.ssh_host.get().strip(),
            "port": self.ssh_port.get().strip() or "22",
            "username": self.ssh_user.get().strip(),
            "password": self.ssh_pass.get(),
            "key_path": self.ssh_key.get().strip(),
        }

    def _set_status(self, text, color="blue"):
        self.status_var.set(text); self.status_label.configure(foreground=color)

    def _on_log_level_changed(self, event=None):
        lm = {"DEBUG":logging.DEBUG,"INFO":logging.INFO,"WARNING":logging.WARNING,"ERROR":logging.ERROR}
        set_log_level(lm.get(self.log_level_var.get(), logging.INFO))

    def _on_tree_select(self, event):
        sel = self.model_tree.selection()
        if not sel: return
        try:
            idx = int(sel[0])
            if idx < len(self.filtered):
                _, price, tier = self.filtered[idx]
                self.selected_price.set(f"${price:.6f}/1K" if price is not None else "??")
                self.detail_text.delete("1.0", tk.END)
                m = self.models[idx] if idx < len(self.models) else None
                if m:
                    lines = [f"ID: {m.get('id','')}", f"Name: {m.get('name','')}", f"Context: {m.get('context_length','N/A')}",
                             f"Arch: {m.get('architecture',{}).get('decoder_type','N/A') if isinstance(m.get('architecture'),dict) else m.get('architecture','N/A')}"]
                    p = m.get("pricing", {}); lines.append(f"Prompt: {p.get('prompt','N/A')}  Comp: {p.get('completion','N/A')}")
                    mo = m.get("model", {}); lines.append(f"Modality: {mo.get('modality','')}  Family: {mo.get('family','')}")
                    for k,v in m.items():
                        if k not in ('id','name','context_length','architecture','pricing','model'):
                            lines.append(f"{k}: {v}")
                    self.detail_text.insert(tk.END, "\n".join(lines))
        except (ValueError, IndexError): pass

    def _ask_for_api_key(self):
        self._set_status("Нужен API-ключ OpenRouter", "orange")

    def _save_key(self):
        key = self.key_entry.get().strip()
        if not key: messagebox.showwarning("Ошибка","Введите API-ключ"); return
        try:
            store_api_key(key); self.api_key = key
            self._set_status("API-ключ сохранён","green"); self._refresh_models()
        except Exception as e:
            messagebox.showerror("Ошибка",f"Не удалось сохранить:\n{e}")
            self._set_status(f"Ошибка: {e}","red")

    def _refresh_models(self):
        self.api_key = self.key_entry.get().strip() or self.api_key
        if not self.api_key:
            messagebox.showwarning("Нужен ключ", "Введите и сохраните API-ключ."); self._set_status("Нет ключа","red"); return
        self._set_status("Загрузка...","orange"); self.progress.start(10); self.update()
        try:
            self.models = fetch_models(self.api_key); self._apply_filters()
            self._set_status(f"Загружено {len(self.models)} моделей","green")
        except requests.exceptions.ConnectionError:
            messagebox.showerror("Ошибка","Нет подключения к интернету.")
            self._set_status("Сеть","red")
        except requests.exceptions.HTTPError as e:
            msg = str(e)
            if "401" in msg: msg = "Неверный API-ключ!"
            messagebox.showerror("Ошибка API",msg)
            self._set_status(msg,"red"); log.error(f"API: {e}")
        except Exception as e:
            messagebox.showerror("Ошибка",f"{e}")
            self._set_status(str(e),"red"); log.error(f"fetch: {e}")
        finally: self.progress.stop()

    def _apply_filters(self):
        search = self.search_var.get().lower()
        cr = {v:k for k,v in TIER_LABELS.items()}
        cat = cr.get(self.category_var.get(), self.category_var.get())
        self.filtered = []
        for m in self.models:
            mid = m.get("id",""); nm = m.get("name","")
            if search and search not in mid.lower() and search not in nm.lower(): continue
            p = price_per_1k(m); t = categorize_price(p)
            if cat != "Все" and t != cat: continue
            self.filtered.append((m, p, t))
        self._refresh_tree()

    def _refresh_tree(self):
        self.model_tree.delete(*self.model_tree.get_children())
        for idx,(m,price,tier) in enumerate(self.filtered):
            mid=m.get("id",""); nm=m.get("name",""); ps=f"${price:.6f}" if price is not None else "??"
            self.model_tree.insert("","end",iid=str(idx),values=(mid,nm,ps),tags=(tier,))
        for tk_key in TIER_ORDER:
            self.model_tree.tag_configure(tk_key, foreground=TIER_COLORS.get(tk_key,"black"))
        self._set_status(f"Показано: {len(self.filtered)}","blue")

    def _load_current_config(self):
        if LOCAL_CONFIG_FILE.exists():
            try:
                cfg = yaml.safe_load(LOCAL_CONFIG_FILE.read_text(encoding="utf-8"))
                if cfg:
                    model_cfg = cfg.get("model", {})
                    if isinstance(model_cfg, dict):
                        self.current_model.set(model_cfg.get("default", ""))
                        self.current_provider.set(model_cfg.get("provider", ""))
                    else:
                        self.current_model.set(str(model_cfg) if model_cfg else "")
            except: pass

    def _apply_selected(self):
        sel = self.model_tree.selection()
        if not sel: messagebox.showwarning("Выбор","Выберите модель."); return
        idx = int(sel[0])
        if idx >= len(self.filtered): messagebox.showwarning("Ошибка","Модель недоступна."); return
        m,p,t = self.filtered[idx]; mid = m.get("id")
        if not mid: messagebox.showerror("Ошибка","Не удалось определить ID."); return

        mode = self.mode_var.get()
        ps = f"${p:.6f}/1K" if p is not None else "бесплатно"

        if mode == "remote":
            # Remote SSH mode
            if not PARAMIKO_AVAILABLE:
                messagebox.showerror("Ошибка", "paramiko не установлен!\nУстановите: pip install paramiko"); return
            creds = self._gather_ssh_creds()
            if not creds.get("host"):
                messagebox.showwarning("Ошибка", "Введите хост SSH для remote-режима."); return
            self._set_status(f"Подключение к {creds['host']}...", "orange")
            self.update()
            try:
                write_remote_config(creds, mid)
                self._set_status(f"Remote: применена {mid} на {creds['host']}", "green")
                send_windows_notification("Модель сменена (Remote)",
                    f"Сервер: {creds['host']}\nНовая: {mid}\nКатегория: {TIER_LABELS.get(t,t)}\nЦена: {ps}")
                self.current_model.set(mid); self.current_provider.set("openrouter")
                self.mode_label_var.set(f"Режим: remote (SSH) → {creds['host']}")
                messagebox.showinfo("Готово",
                    f"Remote SSH: {creds['host']}\nМодель: {mid}\n\nКонфиг на сервере обновлён.\nHermes на сервере подхватит новый конфиг при следующем запросе.")
            except Exception as e:
                self._set_status(f"Remote ошибка: {e}", "red")
                messagebox.showerror("Remote SSH Ошибка", str(e))
        else:
            # Local mode (original behavior)
            write_hermes_cfg_local(mid)
            set_env_vars(mid)
            hermes_cli_set_local(mid)
            send_windows_notification("Модель сменена",
                f"Новая: {mid}\nКатегория: {TIER_LABELS.get(t,t)}\nЦена: {ps}")
            self.current_model.set(mid); self.current_provider.set("openrouter")
            self._set_status(f"Применена: {mid} (local)", "green")
            log.info(f"Модель: {mid}")
            messagebox.showinfo("Готово",
                f"Модель: {mid}\n\nКонфиг и env обновлены.\nПерезапустите Hermes.")

    def _copy_model_id(self):
        sel = self.model_tree.selection()
        if sel:
            try:
                idx = int(sel[0])
                if idx < len(self.filtered):
                    mid = self.filtered[idx][0].get("id","")
                    self.clipboard_clear(); self.clipboard_append(mid)
                    self._set_status(f"Скопировано: {mid}","green")
            except: pass

    def _on_create_shortcut(self):
        if create_desktop_shortcut():
            messagebox.showinfo("Готово",f"Ярлык '{APP_NAME}.lnk' на рабочем столе.")
        else:
            messagebox.showerror("Ошибка","Не удалось создать ярлык.")

    def _paste_api_key(self):
        try:
            t = self.clipboard_get()
            if t and t.strip():
                self.key_entry.delete(0,tk.END); self.key_entry.insert(0,t.strip())
                self._set_status("API-KEY из буфера","green")
        except: pass

    def _check_updates(self):
        latest = check_for_updates()
        if latest:
            if messagebox.askyesno("Обновление",f"Доступна v{latest}!\nОткрыть релиз?"):
                webbrowser.open("https://github.com/nousresearch/hermes-agent/releases/latest")
        else: self._set_status("Последняя версия","green")

    def _about(self):
        messagebox.showinfo(f"О {APP_NAME}",f"{APP_NAME} v{APP_VERSION}\n\n"
            "Переключатель моделей OpenRouter.\n"
            "• Актуальный список с ценами\n"
            "• Поиск и фильтрация\n"
            "• Локальное и удалённое (SSH) обновление конфига Hermes\n"
            "• Трей и уведомления\n"
            "• Ярлык на рабочем столе\n\n"
            "© 2026 Nous Research")

    def _setup_tray_icon(self):
        try:
            from pystray import MenuItem as MI, Icon
            from PIL import Image, ImageDraw
        except ImportError:
            log.warning("pystray/Pillow не установлены — трей недоступен."); return
        img = Image.new("RGB",(64,64),color=(30,144,255))
        dc = ImageDraw.Draw(img); dc.rectangle([8,8,56,56],fill=(25,118,210)); dc.text((16,20),"HMS",fill=(255,255,255))
        def _show(i,it=None): self.after(0,self._show_from_tray)
        def _quit(i,it=None): self._quit_app()
        def _rf(i,it=None): self.after(0,self._refresh_models)
        self.tray_icon = Icon(APP_NAME,img,f"{APP_NAME} v{APP_VERSION}",
            (MI("Показать",_show,default=True),MI("Обновить",_rf),MI("Выход",_quit)))
        threading.Thread(target=self.tray_icon.run,daemon=True).start()

    def _show_from_tray(self):
        self.deiconify(); self.lift(); self.attributes("-topmost",True)
        self.after(100,lambda:self.attributes("-topmost",False))

    def _hide_to_tray(self):
        if hasattr(self,'tray_icon'): self.withdraw(); log.info("Скрыто в трей.")
        else: self.quit()

    def _quit_app(self,icon=None,item=None):
        log.info("Завершение.")
        try:
            if hasattr(self,'tray_icon'): self.tray_icon.stop()
        except: pass
        self.destroy()


if __name__ == "__main__":
    if getattr(sys,"frozen",False): os.chdir(Path(sys.executable).parent)
    app = HermesSwitcherApp(); app.mainloop()