"""
Mic Booster Pro — Visual 2.0 (v4.0 Studio WebView).

Usa Edge WebView2 nativo do Windows (via pywebview) com interface HTML5/CSS3/Canvas 2D
100% offline, preservando integralmente o motor DSP (DPDFNet/RNNoise, EQ, Warmth,
De-Esser, Anti-Puff, Auto-Leveler, Lookahead Limiter), Mute Global nativo,
Mute sem VB-Cable, Auto-Recovery WASAPI, Verificador de Updates e Bandeja do Sistema.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
import webbrowser

from PIL import Image, ImageDraw
import pystray
import sounddevice as sd
import webview

from dsp_engine import AudioRouter
from hotkey_manager import GlobalHotkeyManager
from presets import PRESETS, load_config, save_config
from updater import UpdateInfo, check_for_update
from win_mic_mute import set_windows_mic_mute


APP_V2_VERSION = "4.0.0"

ACCENT_GREEN = "#10B981"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"


def _resource_path(relative: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / relative
        if p.exists():
            return p
    return Path(__file__).resolve().parent / relative


def _create_tray_icon_image(color: str, muted: bool = False) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill=color)
    draw.rounded_rectangle((23, 14, 41, 38), radius=9, fill="#FFFFFF")
    draw.arc((17, 22, 47, 45), start=0, end=180, fill="#FFFFFF", width=4)
    draw.line((32, 45, 32, 52), fill="#FFFFFF", width=4)
    draw.line((23, 52, 41, 52), fill="#FFFFFF", width=4)
    if muted:
        draw.line((14, 14, 50, 50), fill="#FFFFFF", width=6)
    return img


class StudioV2Controller:
    """Backend completo exposto ao WebView2 via `window.pywebview.api`."""

    def __init__(self, start_minimized: bool = False):
        self.start_minimized = start_minimized
        self.window: webview.Window | None = None
        self.router = AudioRouter(sample_rate=48000, block_size=960)
        self.config = load_config()

        self.inputs: list[dict] = []
        self.outputs: list[dict] = []
        self.selected_input_label = ""
        self.selected_output_label = ""
        self.has_vbcable = False

        self.active_preset = str(self.config.get("preset", list(PRESETS.keys())[0]))
        self.custom_presets: dict[str, dict] = dict(self.config.get("custom_presets", {}))
        self.auto_start = bool(self.config.get("auto_start", True))
        self.mute_beep = bool(self.config.get("mute_beep", True))
        self.mute_hotkey = str(self.config.get("mute_hotkey", "Ctrl+Shift+M"))

        self.muted = False
        self.bypass_active = False
        self._win_muted_by_app = False
        self._quitting = False
        self._visible = not start_minimized
        self._tray_icon: pystray.Icon | None = None
        self._tray_notified = False
        self._pending_update: UpdateInfo | None = None
        self._last_muted_talk_notify = 0.0

        self.hotkey_mgr = GlobalHotkeyManager(on_trigger=self._on_global_hotkey)

        # Carrega parâmetros salvos no processador
        params = dict(self.config.get("params", PRESETS[list(PRESETS.keys())[0]]))
        self.router.processor.update_params(**params)
        self.router.processor.compute_spectrum = self._visible
        self._scan_devices()

    # ---------- Detecção Inteligente de Dispositivos ----------

    @staticmethod
    def _is_virtual_or_loopback_input(name: str) -> bool:
        n = name.lower()
        return any(
            k in n
            for k in (
                "cable output",
                "vb-audio",
                "mixagem estéreo",
                "mixagem estereo",
                "stereo mix",
                "what u hear",
                "sound mapper",
                "driver de captura",
                "primary sound capture",
            )
        )

    def _scan_devices(self) -> None:
        self.inputs, self.outputs = AudioRouter.list_devices()
        in_labels = [f"{d['name']} [{d['api']}]" for d in self.inputs]
        out_labels = [f"{d['name']} [{d['api']}]" for d in self.outputs]

        saved_in = (self.config.get("input_name") or "").strip()
        in_idx = None
        if saved_in and not self._is_virtual_or_loopback_input(saved_in):
            for i, d in enumerate(self.inputs):
                if saved_in.lower() == d["name"].lower() or saved_in.lower() in d["name"].lower():
                    in_idx = i
                    break
        if in_idx is None:
            for i, d in enumerate(self.inputs):
                if self._is_virtual_or_loopback_input(d["name"]):
                    continue
                n = d["name"].lower()
                if any(k in n for k in ("microfone", "microphone", "mic", "headset", "usb", "array")):
                    in_idx = i
                    break
        if in_idx is None:
            for i, d in enumerate(self.inputs):
                if not self._is_virtual_or_loopback_input(d["name"]):
                    in_idx = i
                    break
        if in_idx is None:
            in_idx = 0
        self.selected_input_label = in_labels[in_idx] if in_labels else ""

        saved_out = (self.config.get("output_name") or "").strip()
        self.has_vbcable = False
        out_idx = 0
        for i, d in enumerate(self.outputs):
            if "cable input" in d["name"].lower():
                self.has_vbcable = True
                out_idx = i
                break
        if not self.has_vbcable:
            for i, d in enumerate(self.outputs):
                if saved_out and saved_out.lower() in d["name"].lower():
                    out_idx = i
                    break
        self.selected_output_label = out_labels[out_idx] if out_labels else ""

    def _selected_device(self, devices: list[dict], label: str) -> dict | None:
        for d in devices:
            if f"{d['name']} [{d['api']}]" == label:
                return d
        return devices[0] if devices else None

    def _find_headset_playback_device(self) -> int | None:
        for d in self.outputs:
            n = d["name"].lower()
            if "cable" in n:
                continue
            if any(k in n for k in ("h510", "redragon", "fone", "headset", "headphone")):
                return d["index"]
        for d in self.outputs:
            if "cable" not in d["name"].lower():
                return d["index"]
        return None

    # ---------- Ciclo de Vida & Watchdog ----------

    def on_window_loaded(self) -> None:
        self._start_tray_icon()
        if self.mute_hotkey:
            self.hotkey_mgr.set_hotkey(self.mute_hotkey)
        if self.auto_start:
            self._auto_start_if_ready()
        threading.Thread(target=self._watchdog_loop, daemon=True, name="WatchdogThread").start()
        threading.Thread(target=self._auto_update_check_bg, daemon=True, name="UpdateThread").start()

    def _auto_start_if_ready(self) -> None:
        if self.router.is_running or not self.inputs or not self.outputs:
            return
        in_dev = self._selected_device(self.inputs, self.selected_input_label)
        out_dev = self._selected_device(self.outputs, self.selected_output_label)
        if (
            in_dev
            and out_dev
            and not self._is_virtual_or_loopback_input(in_dev["name"])
            and "cable input" in out_dev["name"].lower()
        ):
            self.toggle_stream()

    def _watchdog_loop(self) -> None:
        while not self._quitting:
            time.sleep(1.5)
            if self._quitting:
                break
            if self.router.is_running and (self.router._stream is None or not self.router._stream.active):
                in_dev = self._selected_device(self.inputs, self.selected_input_label)
                out_dev = self._selected_device(self.outputs, self.selected_output_label)
                if in_dev and out_dev:
                    try:
                        self.router.start(in_dev["index"], out_dev["index"])
                        self.router.processor.update_params(muted=self.muted, bypass=self.bypass_active)
                        self.router.processor.compute_spectrum = self._visible
                    except Exception:
                        pass
            # Notificação discreta na bandeja se estiver falando mutado por >15s minimizado
            if self.muted and not self._visible and self.router.is_running:
                if self.router.processor.meter.input_db > -34.0:
                    now = time.monotonic()
                    if now - self._last_muted_talk_notify > 18.0 and self._tray_icon is not None:
                        self._last_muted_talk_notify = now
                        try:
                            self._tray_icon.notify(
                                "Você está falando com o microfone MUTADO! Clique no ícone para desmutar.",
                                "Mic Booster Pro",
                            )
                        except Exception:
                            pass

    def _auto_update_check_bg(self) -> None:
        time.sleep(3.5)
        if self._quitting:
            return
        status, info = check_for_update(timeout=4.0)
        if status == "update_available" and info is not None:
            self._pending_update = info
            self._eval_js(f"window.onUpdateAvailable({json.dumps(info.latest_version)}, {json.dumps(APP_V2_VERSION)})")
            if not self._visible and self._tray_icon is not None:
                try:
                    self._tray_icon.notify(
                        f"Nova versão v{info.latest_version} disponível no GitHub!",
                        "Mic Booster Pro — Atualização",
                    )
                except Exception:
                    pass

    def _eval_js(self, script: str) -> None:
        if self.window is not None and not self._quitting:
            try:
                self.window.evaluate_js(script)
            except Exception:
                pass

    def _push_flags_to_ui(self) -> None:
        payload = json.dumps({"running": self.router.is_running, "muted": self.muted, "bypass": self.bypass_active})
        self._eval_js(f"window.onExternalStateSync({payload})")

    def _on_global_hotkey(self) -> None:
        self.toggle_mute()
        self._push_flags_to_ui()

    def _save_state(self) -> None:
        p = self.router.processor.params
        in_dev = self._selected_device(self.inputs, self.selected_input_label)
        out_dev = self._selected_device(self.outputs, self.selected_output_label)
        save_config(
            {
                "preset": self.active_preset,
                "input_name": in_dev["name"] if in_dev else "",
                "output_name": out_dev["name"] if out_dev else "",
                "auto_start": self.auto_start,
                "mute_beep": self.mute_beep,
                "mute_hotkey": self.mute_hotkey,
                "custom_presets": self.custom_presets,
                "params": {
                    "gain_db": p.gain_db,
                    "bass_db": p.bass_db,
                    "clarity_db": p.clarity_db,
                    "warmth": p.warmth,
                    "noise_reduction": p.noise_reduction,
                    "ai_engine": p.ai_engine,
                    "deesser": p.deesser,
                    "gate_threshold_db": p.gate_threshold_db,
                    "compression": p.compression,
                    "auto_level": p.auto_level,
                    "deplosive": p.deplosive,
                },
            }
        )

    # ---------- Métodos Expostos ao JS (window.pywebview.api) ----------

    def get_initial_state(self) -> dict:
        p = self.router.processor.params
        return {
            "version": APP_V2_VERSION,
            "running": self.router.is_running,
            "muted": self.muted,
            "bypass": self.bypass_active,
            "preset": self.active_preset,
            "builtin_presets": PRESETS,
            "custom_presets": self.custom_presets,
            "inputs": [f"{d['name']} [{d['api']}]" for d in self.inputs],
            "outputs": [f"{d['name']} [{d['api']}]" for d in self.outputs],
            "selected_input": self.selected_input_label,
            "selected_output": self.selected_output_label,
            "has_vbcable": self.has_vbcable,
            "auto_start": self.auto_start,
            "mute_beep": self.mute_beep,
            "mute_hotkey": self.mute_hotkey,
            "params": {
                "gain_db": p.gain_db,
                "bass_db": p.bass_db,
                "clarity_db": p.clarity_db,
                "warmth": p.warmth,
                "noise_reduction": p.noise_reduction,
                "ai_engine": p.ai_engine,
                "deesser": p.deesser,
                "gate_threshold_db": p.gate_threshold_db,
                "compression": p.compression,
                "auto_level": p.auto_level,
                "deplosive": p.deplosive,
            },
        }

    def get_meters(self) -> dict:
        m = self.router.processor.meter
        talking_muted = self.muted and self.router.is_running and (m.input_db > -34.0)
        return {
            "input_db": round(m.input_db, 1),
            "output_db": round(m.output_db, 1),
            "gain_reduction_db": round(m.gain_reduction_db, 1),
            "auto_level_db": round(m.auto_level_db, 1),
            "speech_prob": round(m.speech_prob, 2),
            "xruns": m.xruns,
            "talking_while_muted": talking_muted,
            "spectrum": list(m.spectrum) if self._visible else [],
        }

    def set_param(self, key: str, value) -> bool:
        self.router.processor.update_params(**{key: value})
        self._save_state()
        return True

    def select_preset(self, name: str) -> dict | None:
        source = PRESETS.get(name) or self.custom_presets.get(name)
        if not source:
            return None
        self.active_preset = name
        self.router.processor.update_params(**source)
        self._save_state()
        return {"preset": name, "params": source}

    def save_custom_preset(self, name: str) -> dict:
        clean_name = name.strip()[:28]
        p = self.router.processor.params
        self.custom_presets[clean_name] = {
            "gain_db": p.gain_db,
            "bass_db": p.bass_db,
            "clarity_db": p.clarity_db,
            "warmth": p.warmth,
            "noise_reduction": p.noise_reduction,
            "ai_engine": p.ai_engine,
            "deesser": p.deesser,
            "gate_threshold_db": p.gate_threshold_db,
            "compression": p.compression,
            "auto_level": p.auto_level,
            "deplosive": p.deplosive,
        }
        self.active_preset = clean_name
        self._save_state()
        return {"preset": clean_name, "custom_presets": self.custom_presets}

    def delete_custom_preset(self, name: str) -> dict:
        if name in self.custom_presets:
            del self.custom_presets[name]
            if self.active_preset == name:
                self.active_preset = list(PRESETS.keys())[0]
            self._save_state()
        return {"preset": self.active_preset, "custom_presets": self.custom_presets}

    def set_devices(self, in_label: str, out_label: str) -> bool:
        self.selected_input_label = in_label
        self.selected_output_label = out_label
        self._save_state()
        return True

    def refresh_devices(self) -> dict:
        self._scan_devices()
        return {
            "inputs": [f"{d['name']} [{d['api']}]" for d in self.inputs],
            "outputs": [f"{d['name']} [{d['api']}]" for d in self.outputs],
            "selected_input": self.selected_input_label,
            "selected_output": self.selected_output_label,
            "has_vbcable": self.has_vbcable,
        }

    def set_app_flag(self, key: str, value: bool) -> bool:
        if key == "auto_start":
            self.auto_start = bool(value)
        elif key == "mute_beep":
            self.mute_beep = bool(value)
        self._save_state()
        return True

    def toggle_stream(self) -> dict:
        if self.router.is_running:
            self.router.stop()
        else:
            in_dev = self._selected_device(self.inputs, self.selected_input_label)
            out_dev = self._selected_device(self.outputs, self.selected_output_label)
            if in_dev and out_dev:
                if self._win_muted_by_app:
                    try:
                        set_windows_mic_mute(False)
                    except Exception:
                        pass
                    self._win_muted_by_app = False
                try:
                    self.router.start(in_dev["index"], out_dev["index"])
                    self.router.processor.update_params(muted=self.muted, bypass=self.bypass_active)
                    self.router.processor.compute_spectrum = self._visible
                    self._save_state()
                except Exception:
                    pass
        self._update_tray_appearance()
        return {"running": self.router.is_running, "muted": self.muted, "bypass": self.bypass_active}

    def toggle_mute(self) -> dict:
        self.muted = not self.muted
        if self.router.is_running:
            self.router.processor.update_params(muted=self.muted)
            if self._win_muted_by_app:
                try:
                    set_windows_mic_mute(False)
                except Exception:
                    pass
                self._win_muted_by_app = False
        else:
            try:
                set_windows_mic_mute(self.muted)
                self._win_muted_by_app = self.muted
            except Exception:
                pass

        if self.mute_beep:
            headset_idx = self._find_headset_playback_device()
            threading.Thread(
                target=AudioRouter.play_mute_beep,
                args=(self.muted, headset_idx),
                daemon=True,
            ).start()

        self._update_tray_appearance()
        return {"running": self.router.is_running, "muted": self.muted, "bypass": self.bypass_active}

    def toggle_bypass(self) -> dict:
        self.bypass_active = not self.bypass_active
        self.router.processor.update_params(bypass=self.bypass_active)
        self._update_tray_appearance()
        return {"running": self.router.is_running, "muted": self.muted, "bypass": self.bypass_active}

    def start_test_4s(self) -> dict:
        if not self.router.is_running:
            return {"error": "Clique em INICIAR ÁUDIO primeiro para gravar e ouvir sua voz tratada."}
        if self.muted:
            return {"error": "Desative o Mute antes de gravar o teste de voz."}
        if self.router.is_recording_test:
            return {"ok": True}

        headset_idx = self._find_headset_playback_device()
        self._eval_js("window.onTestState('recording')")

        def on_done(audio_buf, sr):
            self._eval_js("window.onTestState('playing')")
            try:
                AudioRouter.play_audio_buffer(audio_buf, sr, output_device=headset_idx)
                time.sleep(4.2)
            finally:
                self._eval_js("window.onTestState('idle')")

        self.router.start_test_recording(seconds=4.0, on_done=on_done)
        return {"ok": True}

    def pause_hotkey_for_capture(self) -> bool:
        self.hotkey_mgr.stop()
        return True

    def set_hotkey(self, hk: str) -> dict:
        ok, msg = self.hotkey_mgr.set_hotkey(hk)
        if ok:
            self.mute_hotkey = hk
            self._save_state()
            return {"ok": True, "hotkey": hk, "message": msg}
        if self.mute_hotkey:
            self.hotkey_mgr.set_hotkey(self.mute_hotkey)
        return {"ok": False, "hotkey": self.mute_hotkey, "message": msg}

    def set_compact_mode(self, compact: bool) -> bool:
        if self.window is not None:
            if compact:
                self.window.resize(370, 345)
            else:
                self.window.resize(980, 690)
        return True

    def run_diagnostics(self) -> list[dict]:
        results = []
        # 1. VB-Cable instalado?
        has_in = any("cable input" in d["name"].lower() for d in self.outputs)
        has_out = any("cable output" in d["name"].lower() for d in self.inputs)
        results.append({
            "ok": has_in and has_out,
            "text": "VB-Cable detectado (CABLE Input + CABLE Output)" if (has_in and has_out) else "VB-Cable não encontrado — instale em vb-audio.com/Cable",
        })

        # 2. Dispositivo padrão de reprodução do Windows NÃO é CABLE Input?
        try:
            def_out_idx = sd.default.device[1]
            def_out_name = sd.query_devices(def_out_idx)["name"] if def_out_idx is not None and def_out_idx >= 0 else ""
            bad_default = "cable" in def_out_name.lower()
            results.append({
                "ok": not bad_default,
                "text": f"Reprodução padrão do Windows OK ({def_out_name})" if not bad_default else f"Atenção: '{def_out_name}' está como Reprodução Padrão do Windows! Volte para seu fone de ouvido em Som → Reprodução.",
            })
        except Exception:
            results.append({"ok": True, "text": "Reprodução padrão do Windows verificada"})

        # 3. Microfone físico selecionado na entrada?
        in_dev = self._selected_device(self.inputs, self.selected_input_label)
        phys_ok = in_dev is not None and not self._is_virtual_or_loopback_input(in_dev["name"])
        results.append({
            "ok": phys_ok,
            "text": f"Microfone físico selecionado: {in_dev['name']}" if phys_ok else "Selecione um microfone físico real na Entrada (não use CABLE Output como entrada).",
        })

        # 4. Saúde da stream
        if self.router.is_running:
            xruns = self.router.processor.meter.xruns
            results.append({
                "ok": xruns == 0,
                "text": "Stream de áudio ativa e 100% estável (0 falhas)" if xruns == 0 else f"Stream ativa com {xruns} micro-falhas de buffer",
            })
        else:
            results.append({"ok": False, "text": "Processamento pausado — clique em 'INICIAR ÁUDIO'"})

        return results

    def open_url(self, url: str) -> bool:
        webbrowser.open(url)
        return True

    def open_update_url(self) -> bool:
        if self._pending_update is not None:
            webbrowser.open(self._pending_update.release_url)
        return True

    # ---------- Bandeja do Sistema (System Tray) ----------

    def _start_tray_icon(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem(
                lambda _item: "Desmutar microfone" if self.muted else "Mutar microfone",
                self._tray_toggle_mute,
                default=True,
            ),
            pystray.MenuItem("Abrir Mic Booster Pro", self._tray_show_window),
            pystray.MenuItem(
                lambda _item: "Pausar processamento" if self.router.is_running else "Iniciar processamento",
                self._tray_toggle_stream,
            ),
            pystray.MenuItem(
                lambda _item: "Desativar A/B Original" if self.bypass_active else "Ativar A/B Original",
                self._tray_toggle_bypass,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Verificar atualizações", self._tray_check_updates),
            pystray.MenuItem("Sair (Encerrar)", self._tray_quit),
        )
        self._tray_icon = pystray.Icon(
            "mic_booster_pro_v2",
            _create_tray_icon_image("#64748B"),
            "Mic Booster Pro Studio",
            menu,
        )
        self._update_tray_appearance()
        threading.Thread(target=self._tray_icon.run, daemon=True, name="TrayThread").start()

    def _update_tray_appearance(self) -> None:
        if self._tray_icon is None:
            return
        if self.muted:
            self._tray_icon.icon = _create_tray_icon_image(ACCENT_RED, muted=True)
            self._tray_icon.title = "Mic Booster Pro (MICROFONE MUTADO)"
        elif not self.router.is_running:
            self._tray_icon.icon = _create_tray_icon_image("#64748B", muted=False)
            self._tray_icon.title = "Mic Booster Pro (Pausado • Clique p/ Mutar)"
        elif self.bypass_active:
            self._tray_icon.icon = _create_tray_icon_image(ACCENT_AMBER, muted=False)
            self._tray_icon.title = "Mic Booster Pro (A/B Original)"
        else:
            self._tray_icon.icon = _create_tray_icon_image(ACCENT_GREEN, muted=False)
            self._tray_icon.title = f"Mic Booster Pro v{APP_V2_VERSION} (Ativo • Studio)"

    def on_window_closing(self) -> bool:
        """Intercepta o botão X: esconde para a bandeja e pausa espectro (0% CPU GUI)."""
        if self._quitting:
            return True
        self._save_state()
        self._visible = False
        self.router.processor.compute_spectrum = False
        if self.window is not None:
            self.window.hide()
        if self._tray_icon is not None and not self._tray_notified:
            self._tray_notified = True
            try:
                self._tray_icon.notify(
                    "Continua rodando na bandeja. Clique esquerdo para Mutar/Desmutar ou direito para abrir.",
                    "Mic Booster Pro",
                )
            except Exception:
                pass
        return False

    def _tray_show_window(self, _icon=None, _item=None) -> None:
        self._visible = True
        self.router.processor.compute_spectrum = True
        if self.window is not None:
            self.window.show()
            self._push_flags_to_ui()

    def _tray_toggle_mute(self, _icon=None, _item=None) -> None:
        self.toggle_mute()
        self._push_flags_to_ui()

    def _tray_toggle_stream(self, _icon=None, _item=None) -> None:
        self.toggle_stream()
        self._push_flags_to_ui()

    def _tray_toggle_bypass(self, _icon=None, _item=None) -> None:
        self.toggle_bypass()
        self._push_flags_to_ui()

    def _tray_check_updates(self, _icon=None, _item=None) -> None:
        def worker():
            status, info = check_for_update(timeout=4.0)
            if status == "update_available" and info is not None:
                self._pending_update = info
                self._tray_show_window()
                self._eval_js(f"window.onUpdateAvailable({json.dumps(info.latest_version)}, {json.dumps(APP_V2_VERSION)})")
            elif self._tray_icon is not None:
                msg = (
                    f"Você já está na última versão (v{APP_V2_VERSION})!"
                    if status == "up_to_date"
                    else "Sem conexão com o GitHub (offline ou bloqueado por proxy)."
                )
                try:
                    self._tray_icon.notify(msg, "Mic Booster Pro — Atualizações")
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _tray_quit(self, _icon=None, _item=None) -> None:
        self.quit_app()

    def quit_app(self) -> bool:
        if self._quitting:
            return True
        self._quitting = True
        self._save_state()
        if self._win_muted_by_app:
            try:
                set_windows_mic_mute(False)
            except Exception:
                pass
        self.hotkey_mgr.stop()
        self.router.stop()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass
        return True


class JsApi:
    """Ponte limpa exposta ao JS (`window.pywebview.api`) sem expor objetos internos ao parser do pywebview."""

    def __init__(self, ctrl: StudioV2Controller):
        self._ctrl = ctrl

    def get_initial_state(self) -> dict:
        return self._ctrl.get_initial_state()

    def get_meters(self) -> dict:
        return self._ctrl.get_meters()

    def set_param(self, key: str, value) -> bool:
        return self._ctrl.set_param(key, value)

    def select_preset(self, name: str) -> dict | None:
        return self._ctrl.select_preset(name)

    def save_custom_preset(self, name: str) -> dict:
        return self._ctrl.save_custom_preset(name)

    def delete_custom_preset(self, name: str) -> dict:
        return self._ctrl.delete_custom_preset(name)

    def set_devices(self, in_label: str, out_label: str) -> bool:
        return self._ctrl.set_devices(in_label, out_label)

    def refresh_devices(self) -> dict:
        return self._ctrl.refresh_devices()

    def set_app_flag(self, key: str, value: bool) -> bool:
        return self._ctrl.set_app_flag(key, value)

    def toggle_stream(self) -> dict:
        return self._ctrl.toggle_stream()

    def toggle_mute(self) -> dict:
        return self._ctrl.toggle_mute()

    def toggle_bypass(self) -> dict:
        return self._ctrl.toggle_bypass()

    def start_test_4s(self) -> dict:
        return self._ctrl.start_test_4s()

    def pause_hotkey_for_capture(self) -> bool:
        return self._ctrl.pause_hotkey_for_capture()

    def set_hotkey(self, hk: str) -> dict:
        return self._ctrl.set_hotkey(hk)

    def set_compact_mode(self, compact: bool) -> bool:
        return self._ctrl.set_compact_mode(compact)

    def run_diagnostics(self) -> list[dict]:
        return self._ctrl.run_diagnostics()

    def open_url(self, url: str) -> bool:
        return self._ctrl.open_url(url)

    def open_update_url(self) -> bool:
        return self._ctrl.open_update_url()

    def quit_app(self) -> bool:
        return self._ctrl.quit_app()


def main() -> None:
    start_minimized = "--minimized" in sys.argv
    ctrl = StudioV2Controller(start_minimized=start_minimized)
    api = JsApi(ctrl)
    html_file = _resource_path("ui_v2/index.html")
    ico_file = _resource_path("mic_icon.ico")

    window = webview.create_window(
        title=f"Mic Booster Pro — Studio Visual 2.0 (v{APP_V2_VERSION})",
        url=html_file.as_uri(),
        js_api=api,
        width=980,
        height=690,
        min_size=(360, 320),
        background_color="#090c12",
        hidden=start_minimized,
    )
    ctrl.window = window
    window.events.closing += ctrl.on_window_closing

    webview.start(
        func=ctrl.on_window_loaded,
        gui="edgechromium",
        icon=str(ico_file) if ico_file.exists() else None,
    )


if __name__ == "__main__":
    main()
