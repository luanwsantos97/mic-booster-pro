"""Presets Studio Pro v3.0 (Warmth Valvulado, De-Esser, Anti-Puff, Auto-Leveler IA)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def _get_config_file() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidate = exe_dir / "config.json"
        try:
            if candidate.exists():
                return candidate
            test_file = exe_dir / ".mbp_write_test"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return candidate
        except Exception:
            appdata = Path(os.environ.get("APPDATA", str(Path.home()))) / "MicBoosterPro"
            appdata.mkdir(parents=True, exist_ok=True)
            return appdata / "config.json"
    return Path(__file__).resolve().parent / "config.json"


CONFIG_FILE = _get_config_file()

PRESETS: dict[str, dict[str, Any]] = {
    "Broadcast Natural (Recomendado)": {
        "gain_db": 11.0,
        "bass_db": 4.0,
        "clarity_db": 2.2,
        "warmth": 0.38,
        "noise_reduction": 0.95,
        "ai_engine": "dpdfnet",
        "deesser": 0.50,
        "gate_threshold_db": -48.0,
        "compression": 0.55,
        "auto_level": True,
        "deplosive": True,
    },
    "Voz de Locutor / Podcast (Mais Grave)": {
        "gain_db": 12.0,
        "bass_db": 6.0,
        "clarity_db": 2.8,
        "warmth": 0.65,
        "noise_reduction": 0.92,
        "ai_engine": "dpdfnet",
        "deesser": 0.60,
        "gate_threshold_db": -48.0,
        "compression": 0.62,
        "auto_level": True,
        "deplosive": True,
    },
    "Escritório Barulhento (Ruído Forte)": {
        "gain_db": 12.0,
        "bass_db": 3.5,
        "clarity_db": 2.5,
        "warmth": 0.30,
        "noise_reduction": 1.00,
        "ai_engine": "dpdfnet",
        "deesser": 0.55,
        "gate_threshold_db": -42.0,
        "compression": 0.60,
        "auto_level": True,
        "deplosive": True,
    },
    "Super Limpo / Sem Coloração": {
        "gain_db": 9.0,
        "bass_db": 1.5,
        "clarity_db": 1.0,
        "warmth": 0.10,
        "noise_reduction": 0.70,
        "ai_engine": "rnnoise",
        "deesser": 0.35,
        "gate_threshold_db": -52.0,
        "compression": 0.40,
        "auto_level": False,
        "deplosive": True,
    },
}


def load_config() -> dict[str, Any]:
    default_name = "Broadcast Natural (Recomendado)"
    defaults = dict(PRESETS[default_name])
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if "auto_start" not in data:
                data["auto_start"] = True
            if "mute_hotkey" not in data:
                data["mute_hotkey"] = "Ctrl+Shift+M"
            if "mute_beep" not in data:
                data["mute_beep"] = True
            if "custom_presets" not in data or not isinstance(data["custom_presets"], dict):
                data["custom_presets"] = {}
            saved_params = data.get("params", {})
            merged = dict(defaults)
            merged.update(saved_params)
            data["params"] = merged
            return data
        except Exception:
            pass
    return {
        "preset": default_name,
        "input_name": "",
        "output_name": "",
        "auto_start": True,
        "mute_hotkey": "Ctrl+Shift+M",
        "mute_beep": True,
        "custom_presets": {},
        "params": defaults,
    }


def save_config(data: dict[str, Any]) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
