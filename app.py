"""
Mic Booster Pro v3.0 Studio Pro — Interface Studio Dark (CustomTkinter)
com Warmth Valvulado, De-Esser Dinâmico, Anti-Puff, Auto-Leveler IA,
RNNoise alinhado em fase, Lookahead Limiter, Zona Ideal VU e Mute Rápido.
"""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import messagebox
import webbrowser

import customtkinter as ctk
from PIL import Image, ImageDraw
import pystray

from dsp_engine import AudioRouter
from hotkey_manager import GlobalHotkeyManager, format_tk_event_to_hotkey
from presets import PRESETS, load_config, save_config
from updater import APP_VERSION, UpdateInfo, check_for_update
from win_mic_mute import set_windows_mic_mute


BG_MAIN = "#0B0F17"
BG_CARD = "#131926"
BG_ELEVATED = "#1B2335"
BORDER_SUBTLE = "#222E45"
FG_TEXT = "#F1F5F9"
FG_MUTED = "#94A3B8"
FG_DIM = "#64748B"

ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_GREEN = "#10B981"
ACCENT_GREEN_HOVER = "#059669"
ACCENT_AMBER = "#F59E0B"
ACCENT_AMBER_HOVER = "#D97706"
ACCENT_RED = "#EF4444"
ACCENT_RED_HOVER = "#DC2626"
ACCENT_PURPLE = "#8B5CF6"

PRESET_SHORT_LABELS = {
    "Broadcast Natural (Recomendado)": "Estúdio Natural",
    "Voz de Locutor / Podcast (Mais Grave)": "Locutor Grave",
    "Escritório Barulhento (Ruído Forte)": "Ruído Forte",
    "Super Limpo / Sem Coloração": "Suave",
}


def _resource_path(filename: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / filename
        if p.exists():
            return p
    return Path(__file__).resolve().parent / filename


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


class SegmentedVUMeter(tk.Canvas):
    """Medidor VU segmentado otimizado: zero delete/recreate (atualiza só segmentos alterados)."""

    def __init__(self, master, segments: int = 28, height: int = 16, show_ideal_zone: bool = False, **kwargs):
        super().__init__(
            master,
            height=height + (6 if show_ideal_zone else 0),
            bg=BG_CARD,
            highlightthickness=0,
            bd=0,
            **kwargs,
        )
        self.segments = segments
        self.bar_h = height
        self.show_ideal_zone = show_ideal_zone
        self._level_db = -60.0
        self._peak_db = -60.0
        self._peak_hold_ticks = 0
        self._rect_ids: list[int] = []
        self._last_colors: list[str] = []
        self._ideal_rect_id: int | None = None
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, _event=None) -> None:
        w = self.winfo_width()
        if w <= 4:
            return
        self.delete("all")
        self._rect_ids.clear()
        self._last_colors = ["#1E293B"] * self.segments

        gap = 3
        seg_w = max(2, (w - gap * (self.segments - 1)) / self.segments)
        for i in range(self.segments):
            x0 = i * (seg_w + gap)
            x1 = x0 + seg_w
            rid = self.create_rectangle(x0, 1, x1, self.bar_h - 1, fill="#1E293B", width=0)
            self._rect_ids.append(rid)

        if self.show_ideal_zone:
            x_start = int(w * ((-22.0 + 60.0) / 60.0))
            x_end = int(w * ((-6.0 + 60.0) / 60.0))
            y_bar = self.bar_h + 2
            self._ideal_rect_id = self.create_rectangle(x_start, y_bar, x_end, y_bar + 3, fill="#10B981", width=0)

        self._update_colors()

    def set_level(self, db_val: float) -> None:
        self._level_db = max(-60.0, min(0.0, db_val))
        if self._level_db >= self._peak_db:
            self._peak_db = self._level_db
            self._peak_hold_ticks = 10
        else:
            if self._peak_hold_ticks > 0:
                self._peak_hold_ticks -= 1
            else:
                self._peak_db = max(self._level_db, self._peak_db - 2.2)
        self._update_colors()

    def _update_colors(self) -> None:
        if not self._rect_ids:
            return
        norm = (self._level_db + 60.0) / 60.0
        peak_norm = (self._peak_db + 60.0) / 60.0
        active_count = int(round(norm * self.segments))
        peak_idx = min(self.segments - 1, max(0, int(round(peak_norm * self.segments)) - 1))

        for i in range(self.segments):
            frac = (i + 1) / self.segments
            if i < active_count:
                color = "#10B981" if frac <= 0.72 else ("#F59E0B" if frac <= 0.88 else "#EF4444")
            elif i == peak_idx and self._peak_db > -58.0:
                color = "#F8FAFC"
            else:
                color = "#1E293B"

            if color != self._last_colors[i]:
                self._last_colors[i] = color
                self.itemconfig(self._rect_ids[i], fill=color)


class MicBoosterApp:
    def __init__(self, root: ctk.CTk, start_minimized: bool = False):
        self.root = root
        self.root.title(f"Mic Booster Pro v{APP_VERSION} — Studio Voice DSP")
        self.root.geometry("920x715")
        self.root.minsize(860, 680)
        self.root.configure(fg_color=BG_MAIN)

        if start_minimized:
            self.root.withdraw()

        icon_path = _resource_path("mic_icon.ico")
        if icon_path.exists():
            try:
                self.root.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.router = AudioRouter(sample_rate=48000, block_size=960)
        self.config = load_config()
        self.inputs: list[dict] = []
        self.outputs: list[dict] = []
        self._tray_icon: pystray.Icon | None = None
        self._tray_notified = False
        self._quitting = False
        self.bypass_active = False
        self.muted = False
        self._win_muted_by_app = False
        self._capturing_hotkey = False
        self.mute_hotkey = str(self.config.get("mute_hotkey", "Ctrl+Shift+M"))
        self.hotkey_mgr = GlobalHotkeyManager(on_trigger=lambda: self.root.after(0, self._toggle_mute))

        self.preset_buttons: dict[str, ctk.CTkButton] = {}
        self.sliders: dict[str, tuple[ctk.CTkSlider, ctk.CTkLabel, callable]] = {}

        self._build_ui()
        self._refresh_devices()
        self._load_saved_params()
        self._apply_global_hotkey(self.mute_hotkey, silent=True)
        self._start_tray_icon()

        self.root.protocol("WM_DELETE_WINDOW", self._minimize_to_tray)

        if self.auto_start_var.get():
            self.root.after(250, self._auto_start_if_ready)

        # Verifica atualizações no GitHub em segundo plano (3s após abrir; silencioso se bloqueado)
        self.root.after(3000, lambda: self._check_updates_async(manual=False))

        self._update_meters_loop()

    def _build_ui(self) -> None:
        main = ctk.CTkFrame(self.root, fg_color=BG_MAIN, corner_radius=0)
        main.pack(fill="both", expand=True, padx=18, pady=14)

        # ==================== HEADER ====================
        header = ctk.CTkFrame(main, fg_color="transparent")
        header.pack(fill="x", pady=(0, 12))

        title_wrap = ctk.CTkFrame(header, fg_color="transparent")
        title_wrap.pack(side="left")

        ctk.CTkLabel(
            title_wrap,
            text="🎙  Mic Booster Pro",
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=FG_TEXT,
        ).pack(side="left")

        ctk.CTkLabel(
            title_wrap,
            text=f"  Studio v{APP_VERSION} • Krisp-Grade IA  ",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color="#172554",
            text_color="#93C5FD",
            corner_radius=12,
            height=24,
        ).pack(side="left", padx=(10, 0))

        right_header = ctk.CTkFrame(header, fg_color="transparent")
        right_header.pack(side="right")

        self.status_pill = ctk.CTkLabel(
            right_header,
            text="  ● PAUSADO  ",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color="#1E293B",
            text_color=FG_MUTED,
            corner_radius=12,
            height=28,
        )
        self.status_pill.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            right_header,
            text="? Guia de Uso",
            width=102,
            height=30,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=FG_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._show_help,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            right_header,
            text="Sair",
            width=64,
            height=30,
            corner_radius=8,
            fg_color="#3B151E",
            hover_color=ACCENT_RED,
            text_color="#FCA5A5",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._quit_app,
        ).pack(side="left")

        # Banner de Atualização Disponível (oculto por padrão)
        self._pending_update: UpdateInfo | None = None
        self.update_banner = ctk.CTkFrame(
            main,
            fg_color="#172554",
            border_width=1,
            border_color="#3B82F6",
            corner_radius=10,
        )
        self.update_banner_lbl = ctk.CTkLabel(
            self.update_banner,
            text="✨ Nova atualização disponível!",
            text_color="#DBEAFE",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
        )
        self.update_banner_lbl.pack(side="left", padx=12, pady=8)
        ctk.CTkButton(
            self.update_banner,
            text="✕",
            width=26,
            height=26,
            corner_radius=6,
            fg_color="#1E3A8A",
            hover_color="#1E40AF",
            text_color="#BFDBFE",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.update_banner.pack_forget,
        ).pack(side="right", padx=(4, 8), pady=6)
        ctk.CTkButton(
            self.update_banner,
            text="Baixar Atualização",
            width=128,
            height=28,
            corner_radius=7,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._open_update_download,
        ).pack(side="right", padx=(4, 4), pady=6)

        # Banner VB-Cable
        self.vbcable_banner = ctk.CTkFrame(
            main,
            fg_color="#332412",
            border_width=1,
            border_color="#784B14",
            corner_radius=10,
        )
        ctk.CTkLabel(
            self.vbcable_banner,
            text="⚠  VB-Cable não detectado. Instale o driver oficial para usar em apps de chamada (Teams, Jabber, Discord, Zoom).",
            text_color="#FDE68A",
            font=ctk.CTkFont(family="Segoe UI", size=12),
        ).pack(side="left", padx=12, pady=8)
        ctk.CTkButton(
            self.vbcable_banner,
            text="Baixar VB-Cable",
            width=118,
            height=28,
            corner_radius=7,
            fg_color=ACCENT_AMBER,
            hover_color=ACCENT_AMBER_HOVER,
            text_color="#111827",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=lambda: webbrowser.open("https://vb-audio.com/Cable/"),
        ).pack(side="right", padx=10, pady=6)

        # ==================== CORPO EM 2 COLUNAS ====================
        self.body = ctk.CTkFrame(main, fg_color="transparent")
        self.body.pack(fill="both", expand=True)
        self.body.grid_columnconfigure(0, weight=5, uniform="col")
        self.body.grid_columnconfigure(1, weight=6, uniform="col")
        self.body.grid_rowconfigure(0, weight=1)

        left_col = ctk.CTkFrame(self.body, fg_color="transparent")
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        right_col = ctk.CTkFrame(self.body, fg_color="transparent")
        right_col.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # --- COLUNA ESQUERDA: CARD 1 (CONTROLE PRINCIPAL + MUTE) ---
        ctrl_card = ctk.CTkFrame(
            left_col,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
        )
        ctrl_card.pack(fill="x", pady=(0, 10))
        ctrl_in = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        ctrl_in.pack(fill="x", padx=14, pady=12)

        top_ctrl = ctk.CTkFrame(ctrl_in, fg_color="transparent")
        top_ctrl.pack(fill="x", pady=(0, 8))
        top_ctrl.grid_columnconfigure(0, weight=3)
        top_ctrl.grid_columnconfigure(1, weight=1)

        self.start_btn = ctk.CTkButton(
            top_ctrl,
            text="▶   INICIAR PROCESSAMENTO",
            height=42,
            corner_radius=10,
            fg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            text_color="#042117",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            command=self._toggle_stream,
        )
        self.start_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.mute_btn = ctk.CTkButton(
            top_ctrl,
            text="🎙️ Mute",
            height=42,
            corner_radius=10,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=FG_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._toggle_mute,
        )
        self.mute_btn.grid(row=0, column=1, sticky="ew")

        action_row = ctk.CTkFrame(ctrl_in, fg_color="transparent")
        action_row.pack(fill="x")
        action_row.grid_columnconfigure(0, weight=1)
        action_row.grid_columnconfigure(1, weight=1)

        self.bypass_btn = ctk.CTkButton(
            action_row,
            text="⚡ Bypass: OFF",
            height=34,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=FG_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._toggle_bypass,
        )
        self.bypass_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.test_rec_btn = ctk.CTkButton(
            action_row,
            text="🎧 Testar 4s no Fone",
            height=34,
            corner_radius=8,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._record_and_play_test,
        )
        self.test_rec_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Linha de configuração do Atalho Global de Mute
        hk_row = ctk.CTkFrame(ctrl_in, fg_color="transparent")
        hk_row.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(
            hk_row,
            text="⌨ Atalho Mute Global:",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(side="left", padx=(0, 6))

        self.hotkey_btn = ctk.CTkButton(
            hk_row,
            text=self.mute_hotkey if self.mute_hotkey else "Clique para definir",
            height=28,
            corner_radius=7,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color="#93C5FD",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._begin_hotkey_capture,
        )
        self.hotkey_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))

        ctk.CTkButton(
            hk_row,
            text="✕",
            width=28,
            height=28,
            corner_radius=7,
            fg_color=BG_ELEVATED,
            hover_color="#3B151E",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=FG_MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._clear_global_hotkey,
        ).pack(side="right")

        # --- COLUNA ESQUERDA: CARD 2 (MEDIDORES VU ESTÚDIO) ---
        vu_card = ctk.CTkFrame(
            left_col,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
        )
        vu_card.pack(fill="x", pady=(0, 10))
        vu_in = ctk.CTkFrame(vu_card, fg_color="transparent")
        vu_in.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(
            vu_in,
            text="MONITORAMENTO EM TEMPO REAL",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(anchor="w", pady=(0, 8))

        in_row = ctk.CTkFrame(vu_in, fg_color="transparent")
        in_row.pack(fill="x")
        ctk.CTkLabel(in_row, text="Microfone Cru", font=ctk.CTkFont(size=12), text_color=FG_TEXT).pack(side="left")
        self.in_db_lbl = ctk.CTkLabel(in_row, text="-60.0 dB", font=ctk.CTkFont(size=11, weight="bold"), text_color=FG_MUTED)
        self.in_db_lbl.pack(side="right")

        self.in_vu = SegmentedVUMeter(vu_in, segments=26, height=12, show_ideal_zone=False)
        self.in_vu.pack(fill="x", pady=(3, 10))

        out_row = ctk.CTkFrame(vu_in, fg_color="transparent")
        out_row.pack(fill="x")
        ctk.CTkLabel(out_row, text="Voz Estúdio  (barra verde = zona ideal)", font=ctk.CTkFont(size=11, weight="bold"), text_color=FG_TEXT).pack(side="left")
        self.out_db_lbl = ctk.CTkLabel(out_row, text="-60.0 dB", font=ctk.CTkFont(size=11, weight="bold"), text_color=ACCENT_GREEN)
        self.out_db_lbl.pack(side="right")

        self.out_vu = SegmentedVUMeter(vu_in, segments=26, height=15, show_ideal_zone=True)
        self.out_vu.pack(fill="x", pady=(3, 10))

        # 4 chips de telemetria
        stats_row = ctk.CTkFrame(vu_in, fg_color="transparent")
        stats_row.pack(fill="x")
        stats_row.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self.stat_vad = self._make_stat_chip(stats_row, 0, "VOZ IA", "0%")
        self.stat_autolvl = self._make_stat_chip(stats_row, 1, "AUTO-LVL", "+0.0 dB")
        self.stat_lim = self._make_stat_chip(stats_row, 2, "LIMITER", "0.0 dB")
        self.stat_health = self._make_stat_chip(stats_row, 3, "STREAM", "Parado")

        # --- COLUNA ESQUERDA: CARD 3 (DISPOSITIVOS) ---
        dev_card = ctk.CTkFrame(
            left_col,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
        )
        dev_card.pack(fill="both", expand=True)
        dev_in = ctk.CTkFrame(dev_card, fg_color="transparent")
        dev_in.pack(fill="both", expand=True, padx=14, pady=12)

        dev_hdr = ctk.CTkFrame(dev_in, fg_color="transparent")
        dev_hdr.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            dev_hdr,
            text="ROTEAMENTO DE ÁUDIO",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(side="left")
        ctk.CTkButton(
            dev_hdr,
            text="↻ Atualizar",
            width=76,
            height=24,
            corner_radius=6,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            text_color=FG_MUTED,
            font=ctk.CTkFont(size=11),
            command=self._refresh_devices,
        ).pack(side="right")

        ctk.CTkLabel(dev_in, text="Entrada (Microfone)", font=ctk.CTkFont(size=11), text_color=FG_MUTED).pack(anchor="w")
        self.in_var = ctk.StringVar()
        self.in_combo = ctk.CTkComboBox(
            dev_in,
            variable=self.in_var,
            state="readonly",
            height=30,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
            button_color="#2A3752",
            button_hover_color=ACCENT_BLUE,
            dropdown_fg_color=BG_CARD,
            font=ctk.CTkFont(size=11),
            command=self._on_device_changed,
        )
        self.in_combo.pack(fill="x", pady=(2, 8))

        ctk.CTkLabel(dev_in, text="Saída Virtual (VB-Cable Input)", font=ctk.CTkFont(size=11), text_color=FG_MUTED).pack(anchor="w")
        self.out_var = ctk.StringVar()
        self.out_combo = ctk.CTkComboBox(
            dev_in,
            variable=self.out_var,
            state="readonly",
            height=30,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
            button_color="#2A3752",
            button_hover_color=ACCENT_BLUE,
            dropdown_fg_color=BG_CARD,
            font=ctk.CTkFont(size=11),
            command=self._on_device_changed,
        )
        self.out_combo.pack(fill="x", pady=(2, 10))

        self.auto_start_var = ctk.BooleanVar(value=bool(self.config.get("auto_start", True)))
        ctk.CTkSwitch(
            dev_in,
            text="Iniciar automaticamente ao abrir",
            variable=self.auto_start_var,
            font=ctk.CTkFont(size=12),
            text_color=FG_TEXT,
            progress_color=ACCENT_GREEN,
            button_color="#F8FAFC",
            command=self._save_current_config,
        ).pack(anchor="w")

        # --- COLUNA DIREITA: CARD 1 (PRESETS + SWITCHES PRO) ---
        preset_card = ctk.CTkFrame(
            right_col,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
        )
        preset_card.pack(fill="x", pady=(0, 10))
        preset_in = ctk.CTkFrame(preset_card, fg_color="transparent")
        preset_in.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(
            preset_in,
            text="PERFIS PRONTOS (1 CLIQUE)",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(anchor="w", pady=(0, 8))

        p_grid = ctk.CTkFrame(preset_in, fg_color="transparent")
        p_grid.pack(fill="x")
        p_grid.grid_columnconfigure((0, 1), weight=1)

        self.active_preset_name = self.config.get("preset", list(PRESETS.keys())[0])
        for idx, full_name in enumerate(PRESETS.keys()):
            short = PRESET_SHORT_LABELS.get(full_name, full_name)
            btn = ctk.CTkButton(
                p_grid,
                text=short,
                height=32,
                corner_radius=8,
                fg_color=BG_ELEVATED,
                hover_color="#26334D",
                border_width=1,
                border_color=BORDER_SUBTLE,
                text_color=FG_TEXT,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                command=lambda n=full_name: self._select_preset(n),
            )
            r, c = divmod(idx, 2)
            btn.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 4, 4 if c == 0 else 0), pady=(0 if r == 0 else 6, 0))
            self.preset_buttons[full_name] = btn

        # Seletor de Motor de IA (Krisp-Grade DPDFNet vs RNNoise Leve)
        eng_row = ctk.CTkFrame(preset_in, fg_color="transparent")
        eng_row.pack(fill="x", pady=(10, 0))
        ctk.CTkLabel(
            eng_row,
            text="Motor de IA:",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(side="left", padx=(0, 8))

        self.ai_engine_var = ctk.StringVar(value="Krisp-Grade (DPDFNet)")
        self.ai_engine_seg = ctk.CTkSegmentedButton(
            eng_row,
            values=["Krisp-Grade (DPDFNet)", "RNNoise 48kHz Leve"],
            variable=self.ai_engine_var,
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            selected_color=ACCENT_PURPLE,
            selected_hover_color="#7C3AED",
            unselected_color=BG_ELEVATED,
            unselected_hover_color="#26334D",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_ai_engine_changed,
        )
        self.ai_engine_seg.pack(side="right", fill="x", expand=True)

        # Switches Studio Pro (Auto-Leveler IA + Anti-Puff P/B)
        sw_row = ctk.CTkFrame(preset_in, fg_color="transparent")
        sw_row.pack(fill="x", pady=(8, 0))

        self.auto_level_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(
            sw_row,
            text="Auto-Leveler IA (-16 dB)",
            variable=self.auto_level_var,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=FG_TEXT,
            progress_color=ACCENT_BLUE,
            button_color="#F8FAFC",
            command=self._on_switches_changed,
        ).pack(side="left")

        self.deplosive_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(
            sw_row,
            text="Anti-Puff (Sopro P/B)",
            variable=self.deplosive_var,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=FG_TEXT,
            progress_color=ACCENT_PURPLE,
            button_color="#F8FAFC",
            command=self._on_switches_changed,
        ).pack(side="right")

        # --- COLUNA DIREITA: CARD 2 (MESA DE VOZ v3.0) ---
        dsp_card = ctk.CTkFrame(
            right_col,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
        )
        dsp_card.pack(fill="both", expand=True)
        dsp_in = ctk.CTkFrame(dsp_card, fg_color="transparent")
        dsp_in.pack(fill="both", expand=True, padx=14, pady=12)

        dsp_hdr = ctk.CTkFrame(dsp_in, fg_color="transparent")
        dsp_hdr.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            dsp_hdr,
            text="MESA DE VOZ STUDIO PRO",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=FG_MUTED,
        ).pack(side="left")

        ctk.CTkButton(
            dsp_hdr,
            text="↺ Restaurar perfil",
            width=112,
            height=24,
            corner_radius=6,
            fg_color=BG_ELEVATED,
            hover_color="#26334D",
            text_color=FG_MUTED,
            font=ctk.CTkFont(size=11),
            command=lambda: self._select_preset(self.active_preset_name),
        ).pack(side="right")

        self._add_slider(dsp_in, "gain_db", "Volume / Ganho", "Boost limpo para microfone baixo", 0.0, 24.0, lambda v: f"+{v:.1f} dB")
        self._add_slider(dsp_in, "bass_db", "Graves (125 Hz)", "Corpo de estúdio sem embolar", -6.0, 10.0, lambda v: f"{v:+.1f} dB")
        self._add_slider(dsp_in, "warmth", "Warmth Valvulado", "Harmônicos quentes (voz cheia em telefone)", 0.0, 1.0, lambda v: f"{int(v * 100)}%")
        self._add_slider(dsp_in, "clarity_db", "Clareza (3.2 kHz)", "Nitidez vocal para chamadas e reuniões", -6.0, 8.0, lambda v: f"{v:+.1f} dB")
        self._add_slider(dsp_in, "noise_reduction", "Cancelamento de Ruído (IA)", "RNNoise alinhado em fase (zero eco)", 0.0, 1.0, lambda v: f"{int(v * 100)}%")
        self._add_slider(dsp_in, "deesser", "De-Esser Dinâmico", "Suaviza 'S', 'Z' e 'Ch' estridentes", 0.0, 1.0, lambda v: f"{int(v * 100)}%")
        self._add_slider(dsp_in, "compression", "Compressor + Limiter", "Voz firme e alta, zero estouro", 0.0, 1.0, lambda v: f"{int(v * 100)}%")

        ctk.CTkLabel(
            main,
            text="Dica: clique esquerdo na bandeja ou use seu Atalho Global para mutar/desmutar de qualquer app • Fechar no X mantém em segundo plano.",
            font=ctk.CTkFont(size=11),
            text_color=FG_DIM,
        ).pack(anchor="w", pady=(8, 0))

    def _make_stat_chip(self, parent, col: int, title: str, initial: str) -> ctk.CTkLabel:
        chip = ctk.CTkFrame(parent, fg_color=BG_ELEVATED, corner_radius=8)
        chip.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 3, 0 if col == 3 else 3))
        ctk.CTkLabel(chip, text=title, font=ctk.CTkFont(size=9, weight="bold"), text_color=FG_DIM).pack(pady=(5, 0))
        val = ctk.CTkLabel(chip, text=initial, font=ctk.CTkFont(size=11, weight="bold"), text_color=FG_TEXT)
        val.pack(pady=(0, 5))
        return val

    def _add_slider(self, parent, key: str, title: str, subtitle: str, min_v: float, max_v: float, fmt) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=3)

        top = ctk.CTkFrame(row, fg_color="transparent")
        top.pack(fill="x")

        left_txt = ctk.CTkFrame(top, fg_color="transparent")
        left_txt.pack(side="left")
        ctk.CTkLabel(left_txt, text=title, font=ctk.CTkFont(size=12, weight="bold"), text_color=FG_TEXT).pack(side="left")
        ctk.CTkLabel(left_txt, text=f"  •  {subtitle}", font=ctk.CTkFont(size=10), text_color=FG_DIM).pack(side="left")

        val_lbl = ctk.CTkLabel(
            top,
            text="",
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#172554",
            text_color="#93C5FD",
            corner_radius=6,
            width=60,
            height=19,
        )
        val_lbl.pack(side="right")

        def on_change(val: float):
            val_lbl.configure(text=fmt(val))
            self.router.processor.update_params(**{key: float(val)})

        slider = ctk.CTkSlider(
            row,
            from_=min_v,
            to=max_v,
            height=15,
            button_color="#F8FAFC",
            button_hover_color="#93C5FD",
            progress_color=ACCENT_BLUE,
            fg_color=BG_ELEVATED,
            command=on_change,
        )
        slider.pack(fill="x", pady=(2, 0))
        self.sliders[key] = (slider, val_lbl, fmt)

    def _on_ai_engine_changed(self, value: str) -> None:
        engine_key = "dpdfnet" if "DPDFNet" in value else "rnnoise"
        self.router.processor.update_params(ai_engine=engine_key)
        self._save_current_config()

    def _on_switches_changed(self) -> None:
        self.router.processor.update_params(
            auto_level=self.auto_level_var.get(),
            deplosive=self.deplosive_var.get(),
        )
        self._save_current_config()

    def _highlight_preset_button(self, selected_name: str) -> None:
        for name, btn in self.preset_buttons.items():
            if name == selected_name:
                btn.configure(fg_color="#1D4ED8", border_color="#60A5FA", text_color="#FFFFFF")
            else:
                btn.configure(fg_color=BG_ELEVATED, border_color=BORDER_SUBTLE, text_color=FG_TEXT)

    def _select_preset(self, name: str) -> None:
        if name not in PRESETS:
            name = list(PRESETS.keys())[0]
        self.active_preset_name = name
        self._apply_params_dict(PRESETS[name])
        self._highlight_preset_button(name)
        self._save_current_config()

    def _load_saved_params(self) -> None:
        default_preset = list(PRESETS.keys())[0]
        if self.active_preset_name not in PRESETS:
            self.active_preset_name = default_preset
        params = self.config.get("params", PRESETS[default_preset])
        self._apply_params_dict(params)
        self._highlight_preset_button(self.active_preset_name)

    def _apply_params_dict(self, params: dict) -> None:
        for key, (slider, val_lbl, fmt) in self.sliders.items():
            if key in params:
                val = float(params[key])
                slider.set(val)
                val_lbl.configure(text=fmt(val))
                self.router.processor.update_params(**{key: val})
        if "gate_threshold_db" in params:
            self.router.processor.update_params(gate_threshold_db=float(params["gate_threshold_db"]))
        self.auto_level_var.set(bool(params.get("auto_level", True)))
        self.deplosive_var.set(bool(params.get("deplosive", True)))
        eng = params.get("ai_engine", "dpdfnet")
        self.ai_engine_var.set("Krisp-Grade (DPDFNet)" if eng == "dpdfnet" else "RNNoise 48kHz Leve")
        self.router.processor.update_params(
            auto_level=self.auto_level_var.get(),
            deplosive=self.deplosive_var.get(),
            ai_engine=eng,
        )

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

    def _on_device_changed(self, _value: str = "") -> None:
        self._save_current_config()

    def _refresh_devices(self) -> None:
        self.inputs, self.outputs = AudioRouter.list_devices()
        in_labels = [f"{d['name']} [{d['api']}]" for d in self.inputs]
        out_labels = [f"{d['name']} [{d['api']}]" for d in self.outputs]

        self.in_combo.configure(values=in_labels if in_labels else ["Nenhum encontrado"])
        self.out_combo.configure(values=out_labels if out_labels else ["Nenhum encontrado"])

        # Seleção inteligente de ENTRADA:
        # 1) Microfone salvo pelo usuário (se existir e não for virtual)
        # 2) Qualquer microfone físico real (nunca VB-Cable / Mixagem Estéreo)
        # 3) Fallback para o primeiro disponível (VB-Cable) só se não houver mic físico
        saved_in = (self.config.get("input_name") or "").strip()
        in_idx = None

        if saved_in and not self._is_virtual_or_loopback_input(saved_in):
            for i, d in enumerate(self.inputs):
                if saved_in.lower() == d["name"].lower() or saved_in.lower() in d["name"].lower():
                    in_idx = i
                    break

        if in_idx is None:
            # Prioriza microfones reais (Microfone / Microphone / Headset / USB / Array)
            for i, d in enumerate(self.inputs):
                if self._is_virtual_or_loopback_input(d["name"]):
                    continue
                n = d["name"].lower()
                if any(k in n for k in ("microfone", "microphone", "mic", "headset", "usb", "array")):
                    in_idx = i
                    break

        if in_idx is None:
            # Qualquer entrada física que não seja VB-Cable / Mixagem Estéreo
            for i, d in enumerate(self.inputs):
                if not self._is_virtual_or_loopback_input(d["name"]):
                    in_idx = i
                    break

        if in_idx is None:
            in_idx = 0

        if in_labels:
            self.in_var.set(in_labels[in_idx])

        saved_out = self.config.get("output_name", "")
        has_vbcable = False
        out_idx = 0
        for i, d in enumerate(self.outputs):
            if "cable input" in d["name"].lower():
                has_vbcable = True
                out_idx = i
                break
        if not has_vbcable:
            for i, d in enumerate(self.outputs):
                if saved_out and saved_out.lower() in d["name"].lower():
                    out_idx = i
                    break
        if out_labels:
            self.out_var.set(out_labels[out_idx])

        if has_vbcable:
            self.vbcable_banner.pack_forget()
        else:
            self.vbcable_banner.pack(fill="x", pady=(0, 10), before=self.body)

    def _selected_device(self, devices: list[dict], selected_label: str) -> dict | None:
        for d in devices:
            if f"{d['name']} [{d['api']}]" == selected_label:
                return d
        return devices[0] if devices else None

    def _auto_start_if_ready(self) -> None:
        if self.router.is_running or not self.inputs or not self.outputs:
            return
        in_dev = self._selected_device(self.inputs, self.in_var.get())
        out_dev = self._selected_device(self.outputs, self.out_var.get())
        # Só auto-inicia se houver um microfone físico real na entrada e CABLE Input na saída (evita loop!)
        if (
            in_dev
            and out_dev
            and not self._is_virtual_or_loopback_input(in_dev["name"])
            and "cable input" in out_dev["name"].lower()
        ):
            self._toggle_stream()

    def _toggle_stream(self) -> None:
        if self.router.is_running:
            self.router.stop()
            self.start_btn.configure(
                text="▶   INICIAR PROCESSAMENTO",
                fg_color=ACCENT_GREEN,
                hover_color=ACCENT_GREEN_HOVER,
                text_color="#042117",
            )
            self.in_combo.configure(state="readonly")
            self.out_combo.configure(state="readonly")
            self._update_status_indicators()
            return

        in_dev = self._selected_device(self.inputs, self.in_var.get())
        out_dev = self._selected_device(self.outputs, self.out_var.get())
        if not in_dev or not out_dev:
            messagebox.showerror("Erro", "Nenhum dispositivo de áudio encontrado.")
            return

        try:
            # Se o mic físico foi mutado no modo sem VB-Cable, desmuta no Windows antes de abrir WASAPI
            if self._win_muted_by_app:
                try:
                    set_windows_mic_mute(False)
                except Exception:
                    pass
                self._win_muted_by_app = False

            self.router.start(in_dev["index"], out_dev["index"])
            self.router.processor.update_params(muted=self.muted, bypass=self.bypass_active)
            self.start_btn.configure(
                text="■   PAUSAR PROCESSAMENTO",
                fg_color=ACCENT_RED,
                hover_color=ACCENT_RED_HOVER,
                text_color="#FFFFFF",
            )
            self.in_combo.configure(state="disabled")
            self.out_combo.configure(state="disabled")
            self._save_current_config()
            self._update_status_indicators()
        except Exception as exc:
            messagebox.showerror(
                "Erro ao iniciar áudio",
                f"Não foi possível abrir os dispositivos selecionados.\n\nDetalhes: {exc}",
            )

    def _toggle_mute(self) -> None:
        self.muted = not self.muted
        if self.router.is_running:
            # Com VB-Cable ativo: muta 100% no DSP (silêncio puro no CABLE Input).
            # NUNCA toca no Core Audio do Windows enquanto a stream WASAPI está aberta,
            # evitando que drivers corporativos/USB derrubem a stream ao mutar!
            self.router.processor.update_params(muted=self.muted)
            if self._win_muted_by_app:
                try:
                    set_windows_mic_mute(False)
                except Exception:
                    pass
                self._win_muted_by_app = False
        else:
            # Sem VB-Cable / processamento pausado: muta o microfone físico direto no Windows!
            try:
                set_windows_mic_mute(self.muted)
                self._win_muted_by_app = self.muted
            except Exception:
                pass

        if self.muted:
            self.mute_btn.configure(
                text="🔇 MUTADO",
                fg_color=ACCENT_RED,
                hover_color=ACCENT_RED_HOVER,
                text_color="#FFFFFF",
                border_color=ACCENT_RED,
            )
        else:
            self.mute_btn.configure(
                text="🎙️ Mute",
                fg_color=BG_ELEVATED,
                hover_color="#26334D",
                text_color=FG_TEXT,
                border_color=BORDER_SUBTLE,
            )
        self._update_status_indicators()

    def _toggle_bypass(self) -> None:
        self.bypass_active = not self.bypass_active
        self.router.processor.update_params(bypass=self.bypass_active)
        if self.bypass_active:
            self.bypass_btn.configure(
                text="⚡ Bypass: ON (Original)",
                fg_color=ACCENT_AMBER,
                hover_color=ACCENT_AMBER_HOVER,
                text_color="#111827",
                border_color=ACCENT_AMBER,
            )
        else:
            self.bypass_btn.configure(
                text="⚡ Bypass: OFF",
                fg_color=BG_ELEVATED,
                hover_color="#26334D",
                text_color=FG_TEXT,
                border_color=BORDER_SUBTLE,
            )
        self._update_status_indicators()

    def _update_status_indicators(self) -> None:
        if self.muted:
            self.status_pill.configure(text="  ● MICROFONE MUTADO  ", fg_color="#450A0A", text_color="#FCA5A5")
        elif not self.router.is_running:
            self.status_pill.configure(text="  ● PAUSADO  ", fg_color="#1E293B", text_color=FG_MUTED)
        elif self.bypass_active:
            self.status_pill.configure(text="  ● BYPASS (ORIGINAL)  ", fg_color="#452B08", text_color="#FCD34D")
        else:
            out_dev = self._selected_device(self.outputs, self.out_var.get())
            txt = "  ● ATIVO (CABLE INPUT)  " if (out_dev and "cable input" in out_dev["name"].lower()) else "  ● ATIVO (TESTE)  "
            self.status_pill.configure(text=txt, fg_color="#064E3B", text_color="#6EE7B7")
        self._update_tray_appearance()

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

    def _record_and_play_test(self) -> None:
        if not self.router.is_running:
            messagebox.showinfo("Teste de Voz", "Ative o processamento primeiro para gravar e ouvir sua voz tratada.")
            return
        if self.muted:
            messagebox.showinfo("Microfone Mutado", "Desative o Mute antes de gravar o teste de voz.")
            return
        if self.router.is_recording_test:
            return

        headset_idx = self._find_headset_playback_device()
        self.test_rec_btn.configure(text="🔴 Gravando 4s...", fg_color=ACCENT_RED, hover_color=ACCENT_RED_HOVER)

        def on_done(audio_buf, sr):
            self.root.after(
                0,
                lambda: self.test_rec_btn.configure(
                    text="🔊 Ouvindo no fone...",
                    fg_color=ACCENT_AMBER,
                    hover_color=ACCENT_AMBER_HOVER,
                    text_color="#111827",
                ),
            )
            try:
                AudioRouter.play_audio_buffer(audio_buf, sr, output_device=headset_idx)
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showerror("Erro ao reproduzir", str(exc)))
            finally:
                self.root.after(
                    4200,
                    lambda: self.test_rec_btn.configure(
                        text="🎧 Testar 4s no Fone",
                        fg_color=ACCENT_BLUE,
                        hover_color=ACCENT_BLUE_HOVER,
                        text_color="#FFFFFF",
                    ),
                )

        self.router.start_test_recording(seconds=4.0, on_done=on_done)

    # --- Bandeja do Sistema (System Tray) ---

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
                lambda _item: "Desativar Bypass" if self.bypass_active else "Ativar Bypass (Original)",
                self._tray_toggle_bypass,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Verificar atualizações", self._tray_check_updates),
            pystray.MenuItem("Sair (Encerrar)", self._tray_quit),
        )
        self._tray_icon = pystray.Icon(
            "mic_booster_pro",
            _create_tray_icon_image("#64748B"),
            "Mic Booster Pro (Pausado)",
            menu,
        )
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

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
            self._tray_icon.title = "Mic Booster Pro (Bypass - Original)"
        else:
            self._tray_icon.icon = _create_tray_icon_image(ACCENT_GREEN, muted=False)
            self._tray_icon.title = "Mic Booster Pro v3.3 (Ativo • Studio Pro)"

    def _minimize_to_tray(self) -> None:
        self._save_current_config()
        self.root.withdraw()
        if self._tray_icon is not None and not self._tray_notified:
            self._tray_notified = True
            try:
                self._tray_icon.notify(
                    "Continua rodando em segundo plano. Clique no ícone perto do relógio para mutar, abrir ou sair.",
                    "Mic Booster Pro v3.0",
                )
            except Exception:
                pass

    def _tray_show_window(self, _icon=None, _item=None) -> None:
        self.root.after(0, self._restore_window)

    def _restore_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _tray_toggle_mute(self, _icon=None, _item=None) -> None:
        self.root.after(0, self._toggle_mute)

    def _tray_toggle_stream(self, _icon=None, _item=None) -> None:
        self.root.after(0, self._toggle_stream)

    def _tray_toggle_bypass(self, _icon=None, _item=None) -> None:
        self.root.after(0, self._toggle_bypass)

    def _tray_check_updates(self, _icon=None, _item=None) -> None:
        self.root.after(0, lambda: self._check_updates_async(manual=True))

    def _tray_quit(self, _icon=None, _item=None) -> None:
        self.root.after(0, self._quit_app)

    # --- Verificador Automático de Atualizações ---

    def _check_updates_async(self, manual: bool = False) -> None:
        def worker():
            status, info = check_for_update(timeout=4.0)
            self.root.after(0, lambda: self._handle_update_result(status, info, manual))

        threading.Thread(target=worker, daemon=True, name="UpdateCheckThread").start()

    def _handle_update_result(self, status: str, info: UpdateInfo | None, manual: bool) -> None:
        if self._quitting:
            return
        if status == "update_available" and info is not None:
            self._pending_update = info
            self.update_banner_lbl.configure(
                text=f"✨ Nova versão disponível: v{info.latest_version}  (você está na v{APP_VERSION})"
            )
            self.update_banner.pack(fill="x", pady=(0, 10), before=self.body)
            if self.root.state() == "withdrawn" and self._tray_icon is not None:
                try:
                    self._tray_icon.notify(
                        f"Nova versão v{info.latest_version} disponível no GitHub! Abra o app para baixar.",
                        "Mic Booster Pro — Atualização",
                    )
                except Exception:
                    pass
            elif manual:
                self._restore_window()
        elif manual:
            if status == "up_to_date":
                messagebox.showinfo(
                    "Atualizações",
                    f"Você já está usando a versão mais recente do Mic Booster Pro (v{APP_VERSION})!",
                )
            else:
                messagebox.showinfo(
                    "Atualizações",
                    "Não foi possível conectar ao GitHub agora (sem internet ou bloqueado por proxy corporativo).",
                )

    def _open_update_download(self) -> None:
        if self._pending_update is not None:
            webbrowser.open(self._pending_update.release_url)

    def _begin_hotkey_capture(self) -> None:
        if self._capturing_hotkey:
            self._cancel_hotkey_capture()
            return
        self._capturing_hotkey = True
        # Pausa temporariamente o atalho atual para não disparar durante a captura
        self.hotkey_mgr.stop()
        self.hotkey_btn.configure(
            text="Pressione a tecla... (Esc cancela)",
            fg_color="#1D4ED8",
            border_color="#60A5FA",
            text_color="#FFFFFF",
        )
        self.root.bind("<KeyPress>", self._on_hotkey_keypress)
        self.root.focus_force()

    def _cancel_hotkey_capture(self) -> None:
        self._capturing_hotkey = False
        self.root.unbind("<KeyPress>")
        self._apply_global_hotkey(self.mute_hotkey, silent=True)

    def _on_hotkey_keypress(self, event) -> None:
        if not self._capturing_hotkey:
            return
        if getattr(event, "keysym", "") == "Escape":
            self._cancel_hotkey_capture()
            return
        hk = format_tk_event_to_hotkey(event)
        if hk is None:
            return
        self._capturing_hotkey = False
        self.root.unbind("<KeyPress>")
        self._apply_global_hotkey(hk, silent=False)

    def _clear_global_hotkey(self) -> None:
        if self._capturing_hotkey:
            self._capturing_hotkey = False
            self.root.unbind("<KeyPress>")
        self._apply_global_hotkey("", silent=True)

    def _apply_global_hotkey(self, hk: str, silent: bool = False) -> None:
        ok, msg = self.hotkey_mgr.set_hotkey(hk)
        if ok:
            self.mute_hotkey = hk
            label = hk if hk else "Desativado (clique p/ definir)"
            self.hotkey_btn.configure(
                text=label,
                fg_color=BG_ELEVATED,
                border_color=BORDER_SUBTLE,
                text_color="#93C5FD" if hk else FG_MUTED,
            )
            self._save_current_config()
        else:
            # Reativa o atalho anterior se o novo estiver ocupado
            if self.mute_hotkey:
                self.hotkey_mgr.set_hotkey(self.mute_hotkey)
            self.hotkey_btn.configure(
                text=self.mute_hotkey if self.mute_hotkey else "Desativado (clique p/ definir)",
                fg_color=BG_ELEVATED,
                border_color=BORDER_SUBTLE,
                text_color="#93C5FD" if self.mute_hotkey else FG_MUTED,
            )
            if not silent:
                messagebox.showwarning("Atalho indisponível", f"{msg}\n\nTente outra combinação (ex: Ctrl+Shift+M, Alt+M ou F9).")

    def _quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._save_current_config()
        if self._win_muted_by_app:
            try:
                set_windows_mic_mute(False)
            except Exception:
                pass
            self._win_muted_by_app = False
        self.hotkey_mgr.stop()
        self.router.stop()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.root.destroy()

    # --- Loop de Medidores ---

    def _update_meters_loop(self) -> None:
        if self._quitting:
            return

        # Watchdog: se a stream WASAPI cair (ex: tela bloqueada ou USB reconectado), reinicia sozinha
        if self.router.is_running and (self.router._stream is None or not self.router._stream.active):
            in_dev = self._selected_device(self.inputs, self.in_var.get())
            out_dev = self._selected_device(self.outputs, self.out_var.get())
            if in_dev and out_dev:
                try:
                    self.router.start(in_dev["index"], out_dev["index"])
                    self.router.processor.update_params(muted=self.muted, bypass=self.bypass_active)
                except Exception:
                    pass

        # Em segundo plano na bandeja: dorme 500 ms (quase 0% CPU na GUI!)
        if self.root.state() == "withdrawn":
            self.root.after(500, self._update_meters_loop)
            return

        m = self.router.processor.meter
        self.in_vu.set_level(m.input_db)
        self.out_vu.set_level(m.output_db)
        self.in_db_lbl.configure(text=f"{m.input_db:.1f} dB")
        self.out_db_lbl.configure(text=f"{m.output_db:.1f} dB")

        if self.router.is_running:
            vad_pct = int(m.speech_prob * 100)
            self.stat_vad.configure(
                text=f"{vad_pct}%",
                text_color=ACCENT_GREEN if vad_pct >= 30 else FG_MUTED,
            )
            self.stat_autolvl.configure(
                text=f"{m.auto_level_db:+.1f} dB" if self.auto_level_var.get() else "OFF",
                text_color="#93C5FD" if self.auto_level_var.get() else FG_MUTED,
            )
            self.stat_lim.configure(
                text=f"-{m.gain_reduction_db:.1f} dB",
                text_color=ACCENT_AMBER if m.gain_reduction_db > 3.0 else FG_TEXT,
            )
            self.stat_health.configure(
                text="Estável" if m.xruns == 0 else f"{m.xruns} falhas",
                text_color=ACCENT_GREEN if m.xruns == 0 else ACCENT_AMBER,
            )
        else:
            self.stat_vad.configure(text="0%", text_color=FG_MUTED)
            self.stat_autolvl.configure(text="+0.0 dB", text_color=FG_MUTED)
            self.stat_lim.configure(text="0.0 dB", text_color=FG_MUTED)
            self.stat_health.configure(text="Parado", text_color=FG_MUTED)

        # 65 ms (~15 FPS): super fluido e ~35% menos CPU que 45 ms
        self.root.after(65, self._update_meters_loop)

    def _save_current_config(self) -> None:
        params = {k: float(slider.get()) for k, (slider, _, _) in self.sliders.items()}
        params["auto_level"] = self.auto_level_var.get()
        params["deplosive"] = self.deplosive_var.get()
        params["ai_engine"] = "dpdfnet" if "DPDFNet" in self.ai_engine_var.get() else "rnnoise"
        params["gate_threshold_db"] = float(self.router.processor.params.gate_threshold_db)
        in_dev = self._selected_device(self.inputs, self.in_var.get())
        out_dev = self._selected_device(self.outputs, self.out_var.get())
        save_config(
            {
                "preset": self.active_preset_name,
                "input_name": in_dev["name"] if in_dev else "",
                "output_name": out_dev["name"] if out_dev else "",
                "auto_start": self.auto_start_var.get(),
                "mute_hotkey": self.mute_hotkey,
                "params": params,
            }
        )

    def _show_help(self) -> None:
        messagebox.showinfo(
            "Guia Rápido — Mic Booster Pro Studio",
            "• Warmth Valvulado: dá corpo e calor de microfone de estúdio mesmo em telefonia.\n"
            "• De-Esser Dinâmico: suaviza sons de 'S' e 'Ch' estridentes.\n"
            "• Auto-Leveler IA: nivela sua voz automaticamente só quando você fala (não sobe chiado).\n"
            "• Anti-Puff (P/B): segura rajadas de sopro no microfone.\n"
            "• Mute Rápido: botão Mute, Ctrl+M na janela ou clique direito no ícone da bandeja.\n\n"
            "Em qualquer app de chamadas (Cisco Jabber, Teams, Discord, Zoom, Meet, OBS):\n"
            "  • Microfone: CABLE Output (VB-Audio Virtual Cable)\n"
            "  • Alto-falante: seu fone de ouvido / headset",
        )


def main() -> None:
    start_minimized = "--minimized" in sys.argv
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    MicBoosterApp(root, start_minimized=start_minimized)
    root.mainloop()


if __name__ == "__main__":
    main()
