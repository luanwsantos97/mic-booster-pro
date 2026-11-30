"""
Gerenciador de Atalho Global nativo do Windows via API oficial `user32.RegisterHotKey`.

Vantagens sobre hooks globais de teclado (WH_KEYBOARD_LL):
  - Não intercepta nem lê digitação do usuário (zero comportamento de keylogger / zero alertas EDR).
  - Fica bloqueado em GetMessageW consumindo 0% de CPU em repouso.
  - Funciona globalmente mesmo com o app minimizado na bandeja do sistema.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Callable, Optional


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 1

# Mapa de nomes amigáveis -> Virtual-Key Codes do Windows
VK_MAP: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "SPACE": 0x20,
    "TAB": 0x09,
    "PAUSE": 0x13,
    "CAPSLOCK": 0x14,
    "SCROLLLOCK": 0x91,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "NUM0": 0x60,
    "NUM1": 0x61,
    "NUM2": 0x62,
    "NUM3": 0x63,
    "NUM4": 0x64,
    "NUM5": 0x65,
    "NUM6": 0x66,
    "NUM7": 0x67,
    "NUM8": 0x68,
    "NUM9": 0x69,
    "MULTIPLY": 0x6A,
    "ADD": 0x6B,
    "SUBTRACT": 0x6D,
    "DIVIDE": 0x6F,
}

# Mapeamento de keysym do Tkinter -> nome padronizado
TK_KEYSYM_MAP: dict[str, str] = {
    "space": "Space",
    "Tab": "Tab",
    "Pause": "Pause",
    "Break": "Pause",
    "Scroll_Lock": "ScrollLock",
    "Insert": "Insert",
    "Delete": "Delete",
    "Home": "Home",
    "End": "End",
    "Prior": "PageUp",
    "Next": "PageDown",
    "Up": "Up",
    "Down": "Down",
    "Left": "Left",
    "Right": "Right",
    "KP_0": "Num0",
    "KP_1": "Num1",
    "KP_2": "Num2",
    "KP_3": "Num3",
    "KP_4": "Num4",
    "KP_5": "Num5",
    "KP_6": "Num6",
    "KP_7": "Num7",
    "KP_8": "Num8",
    "KP_9": "Num9",
    "KP_Multiply": "Multiply",
    "KP_Add": "Add",
    "KP_Subtract": "Subtract",
    "KP_Divide": "Divide",
}

MODIFIER_KEYSYMS = {
    "Control_L", "Control_R",
    "Alt_L", "Alt_R",
    "Shift_L", "Shift_R",
    "Super_L", "Super_R", "Win_L", "Win_R",
}


def _is_vk_down(vk: int) -> bool:
    """Verifica diretamente no Windows se a tecla modificadora está fisicamente pressionada."""
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def format_tk_event_to_hotkey(event) -> Optional[str]:
    """
    Converte um evento KeyPress do Tkinter em string padronizada (ex: 'F9', 'Ctrl+M', 'Alt+X').
    Usa GetAsyncKeyState para ler Ctrl/Alt/Shift reais (ignora NumLock/CapsLock do Tk).
    """
    ks = getattr(event, "keysym", "")
    if not ks or ks in MODIFIER_KEYSYMS or ks == "Escape":
        return None

    parts: list[str] = []
    if _is_vk_down(0x11):  # VK_CONTROL
        parts.append("Ctrl")
    if _is_vk_down(0x12):  # VK_MENU (Alt)
        parts.append("Alt")
    if _is_vk_down(0x10):  # VK_SHIFT
        parts.append("Shift")

    if ks in TK_KEYSYM_MAP:
        key_name = TK_KEYSYM_MAP[ks]
    elif len(ks) == 1 and ks.isalnum():
        key_name = ks.upper()
    elif ks.upper().startswith("F") and ks[1:].isdigit() and 1 <= int(ks[1:]) <= 12:
        key_name = ks.upper()
    else:
        return None

    # Permite qualquer tecla individual (F1-F12, NumPad, Pause, Insert, Delete, Home, End, etc.)
    # Só exige Ctrl/Alt/Shift para letras A-Z, números 0-9 e Space/Tab para não travar a digitação normal
    needs_mod = (len(key_name) == 1 and key_name.isalnum()) or key_name in {"Space", "Tab"}
    if needs_mod and not parts:
        return None

    parts.append(key_name)
    return "+".join(parts)


def parse_hotkey(hotkey_str: str) -> Optional[tuple[int, int]]:
    """Converte 'Ctrl+Shift+M' em (modifiers_mask, vk_code)."""
    if not hotkey_str or not hotkey_str.strip():
        return None
    tokens = [t.strip().upper() for t in hotkey_str.split("+") if t.strip()]
    if not tokens:
        return None

    mods = MOD_NOREPEAT
    key_token = tokens[-1]
    for mod in tokens[:-1]:
        if mod in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif mod == "ALT":
            mods |= MOD_ALT
        elif mod == "SHIFT":
            mods |= MOD_SHIFT
        elif mod in ("WIN", "SUPER"):
            mods |= MOD_WIN
        else:
            return None

    vk = VK_MAP.get(key_token)
    if vk is None:
        return None
    return mods, vk


class GlobalHotkeyManager:
    """Registra e escuta um atalho global do Windows em uma thread dedicada (0% CPU em idle)."""

    def __init__(self, on_trigger: Callable[[], None]):
        self._on_trigger = on_trigger
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._ready_event = threading.Event()
        self._registered_ok = False
        self._current_hotkey = ""
        self._lock = threading.Lock()

    @property
    def current_hotkey(self) -> str:
        return self._current_hotkey

    def set_hotkey(self, hotkey_str: str) -> tuple[bool, str]:
        """
        Registra o novo atalho global.
        Retorna (sucesso, mensagem). String vazia desativa o atalho.
        """
        with self._lock:
            self._stop_locked()
            hotkey_str = (hotkey_str or "").strip()
            if not hotkey_str:
                self._current_hotkey = ""
                return True, "Desativado"

            parsed = parse_hotkey(hotkey_str)
            if parsed is None:
                return False, f"Atalho inválido: {hotkey_str}"

            mods, vk = parsed
            self._ready_event.clear()
            self._registered_ok = False

            self._thread = threading.Thread(
                target=self._run_loop,
                args=(mods, vk),
                daemon=True,
                name="GlobalHotkeyThread",
            )
            self._thread.start()
            self._ready_event.wait(timeout=2.0)

            if self._registered_ok:
                self._current_hotkey = hotkey_str
                return True, hotkey_str

            self._stop_locked()
            self._current_hotkey = ""
            return False, f"Atalho '{hotkey_str}' já está em uso por outro programa."

    def _run_loop(self, mods: int, vk: int) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        ok = bool(user32.RegisterHotKey(None, HOTKEY_ID, mods, vk))
        self._registered_ok = ok
        self._ready_event.set()
        if not ok:
            return

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        self._on_trigger()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def _stop_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive() and self._thread_id is not None:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
            self._current_hotkey = ""
