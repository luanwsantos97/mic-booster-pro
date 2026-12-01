"""
Motor DSP Broadcast v3.0 Studio Pro — Tratamento profissional de voz em tempo real
(Redragon H510-PRO / Cisco Jabber).

Cadeia de processamento (48 kHz, mono interno, bloco de 960 amostras = 20 ms):
  1. Mute suave (fade 5 ms, zero cliques)
  2. Passa-Alta (85 Hz) + Anti-Puff / De-Plosive dinâmico (segura "P"/"B" explosivos)
  3. RNNoise (Rede Neural via rnnoise.dll) + Alinhamento exato de fase (958 amostras -> zero eco)
  4. Passa-Baixa suave (11 kHz)
  5. Soft Expander (atenua fundo entre frases sem cortar palavras)
  6. EQ de Estúdio Seco 4 bandas (125 Hz grave, 320 Hz e 580 Hz corte de sala, 3.2 kHz presença)
  7. Warmth / Exciter Valvulado (harmônicos pares sutis em 95-380 Hz -> voz cheia até em telefone)
  8. De-Esser Dinâmico (split-band 5.5-9.0 kHz -> remove "S"/"Ch" ardido sem abafar)
  9. Ganho Manual + Auto-Leveler Inteligente guiado pela IA (alvo -16 dBFS, só atua na voz!)
 10. Compressor Vocal Rápido (2 ms) + True Peak Lookahead Limiter (5 ms, teto -1.5 dBFS)
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi
import sounddevice as sd

try:
    import sherpa_onnx
except Exception:
    sherpa_onnx = None


def _find_dpdfnet_model() -> Optional[Path]:
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        candidates.append(meipass / "models" / "dpdfnet_baseline.onnx")
        candidates.append(meipass / "dpdfnet_baseline.onnx")
    here = Path(__file__).resolve().parent
    candidates.append(here / "models" / "dpdfnet_baseline.onnx")
    for p in candidates:
        if p.exists():
            return p
    return None


class DPDFNetEngine:
    """
    Motor de cancelamento de ruído neural nível Krisp (DPDFNet via ONNX C++).
    - Atenuação real de até -71 dB (apaga teclado mecânico, cachorro, obra, TV, escritório)
    - 16 kHz Wideband HD (ideal para Cisco Jabber / telefonia HD) com resample contínuo 48k<->16k
    - Compensação exata de fase (2404 amostras) -> zero eco / zero som de salão
    """

    def __init__(self, sample_rate: int = 48000):
        self.fs = sample_rate
        self.available = False
        self._denoiser = None
        model_path = _find_dpdfnet_model()
        if sherpa_onnx is None or model_path is None:
            return

        cfg = sherpa_onnx.OnlineSpeechDenoiserConfig(
            model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                dpdfnet=sherpa_onnx.OfflineSpeechDenoiserDpdfNetModelConfig(
                    model=str(model_path)
                ),
                num_threads=1,
                provider="cpu",
            )
        )
        self._denoiser = sherpa_onnx.OnlineSpeechDenoiser(cfg)
        self._aa_down = butter(4, 7200.0, btype="lowpass", fs=self.fs, output="sos")
        self._aa_up = butter(4, 7200.0, btype="lowpass", fs=self.fs, output="sos")
        self._zi_down = sosfilt_zi(self._aa_down) * 0.0
        self._zi_up = sosfilt_zi(self._aa_up) * 0.0
        self._fifo = np.zeros(0, dtype=np.float32)
        self._latency = int(round(2404 * self.fs / 48000.0))
        self._dry_delay = np.zeros(self._latency, dtype=np.float32)
        self._up_buf = np.zeros(960, dtype=np.float64)
        self._x_aligned_buf = np.empty(960, dtype=np.float32)
        self.available = True

    def reset(self) -> None:
        if not self.available:
            return
        self._zi_down.fill(0.0)
        self._zi_up.fill(0.0)
        self._fifo = np.zeros(0, dtype=np.float32)
        self._dry_delay.fill(0.0)

    def process(self, x: np.ndarray, strength: float) -> tuple[np.ndarray, float]:
        if not self.available or strength <= 0.01:
            return x, 1.0

        n = len(x)
        # Downsample contínuo 48kHz -> 16kHz (fator exato 3:1, zero clique de borda)
        if self.fs == 48000 and (n % 3 == 0):
            filt, self._zi_down = sosfilt(self._aa_down, x.astype(np.float64), zi=self._zi_down)
            x16 = np.ascontiguousarray(filt[::3], dtype=np.float32)
            need = len(x16)
            res = self._denoiser.run(x16, 16000)
            y16 = np.asarray(res.samples, dtype=np.float32)
            if len(self._fifo) == 0 and len(y16) == need:
                # Caminho rápido sem concatenação/alocação (99% dos blocos!)
                c16 = y16
            else:
                if len(y16) > 0:
                    self._fifo = np.concatenate((self._fifo, y16))
                if len(self._fifo) >= need:
                    c16 = self._fifo[:need]
                    self._fifo = self._fifo[need:]
                else:
                    c16 = np.pad(self._fifo, (need - len(self._fifo), 0))
                    self._fifo = np.zeros(0, dtype=np.float32)

            # Upsample contínuo 16kHz -> 48kHz usando buffer pré-alocado
            if len(self._up_buf) != n:
                self._up_buf = np.zeros(n, dtype=np.float64)
            else:
                self._up_buf.fill(0.0)
            self._up_buf[::3] = c16 * 3.0
            clean64, self._zi_up = sosfilt(self._aa_up, self._up_buf, zi=self._zi_up)
            clean = clean64.astype(np.float32)
        else:
            res = self._denoiser.run(x.astype(np.float32), self.fs)
            y = np.asarray(res.samples, dtype=np.float32)
            clean = y[:n] if len(y) >= n else np.pad(y, (0, n - len(y)))

        # Estima probabilidade de voz pela energia limpa (DPDFNet zera ruído em -97 dBFS)
        clean_rms = float(np.sqrt(np.mean(clean * clean) + 1e-12))
        clean_db = 20.0 * math.log10(clean_rms + 1e-12)
        speech_prob = max(0.0, min(1.0, (clean_db + 52.0) / 18.0))

        # Caminho rápido: em >= 96% não precisa copiar/misturar dry delay!
        if strength >= 0.96:
            return clean, speech_prob

        # Dry/Wet alinhado em fase exata (2404 amostras) -> ZERO eco!
        d = self._latency
        if len(self._x_aligned_buf) != n:
            self._x_aligned_buf = np.empty(n, dtype=np.float32)
        x_aligned = self._x_aligned_buf
        if n >= d:
            x_aligned[:d] = self._dry_delay
            x_aligned[d:] = x[: n - d]
            self._dry_delay[:] = x[n - d :]
        else:
            x_aligned[:] = self._dry_delay[:n]
            self._dry_delay[:-n] = self._dry_delay[n:]
            self._dry_delay[-n:] = x

        return (1.0 - strength) * x_aligned + strength * clean, speech_prob


def _load_rnnoise_dll() -> ctypes.CDLL:
    """Carrega rnnoise.dll diretamente via ctypes (evita empacotar matplotlib/av no .exe)."""
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        candidates.append(meipass / "rnnoise.dll")
        candidates.append(meipass / "pyrnnoise" / "rnnoise.dll")
    here = Path(__file__).resolve().parent
    candidates.append(here / "rnnoise.dll")
    for sp in sys.path:
        p = Path(sp) / "pyrnnoise" / "rnnoise.dll"
        if p.exists():
            candidates.append(p)
            break

    for path in candidates:
        if path.exists():
            lib = ctypes.CDLL(str(path))
            lib.rnnoise_create.argtypes = [ctypes.c_void_p]
            lib.rnnoise_create.restype = ctypes.c_void_p
            lib.rnnoise_destroy.argtypes = [ctypes.c_void_p]
            lib.rnnoise_get_frame_size.restype = ctypes.c_int
            lib.rnnoise_process_frame.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float),
                ctypes.POINTER(ctypes.c_float),
            ]
            lib.rnnoise_process_frame.restype = ctypes.c_float
            return lib
    raise OSError("rnnoise.dll não encontrada.")


_RNN_LIB = _load_rnnoise_dll()
_RNN_FRAME_SIZE = int(_RNN_LIB.rnnoise_get_frame_size())  # 480 amostras @ 48 kHz


@dataclass
class DSPParams:
    gain_db: float = 11.0             # 0 a +24 dB
    bass_db: float = 4.0              # -6 a +10 dB (125 Hz)
    clarity_db: float = 2.0           # -6 a +8 dB (3.2 kHz)
    warmth: float = 0.35              # 0.0 a 1.0 (Exciter/Warmth valvulado)
    noise_reduction: float = 0.95     # 0.0 a 1.0 (DPDFNet/RNNoise)
    ai_engine: str = "dpdfnet"        # "dpdfnet" (Krisp-Grade) ou "rnnoise" (48kHz leve)
    deesser: float = 0.50             # 0.0 a 1.0 (De-Esser dinâmico 5.5-9kHz)
    gate_threshold_db: float = -48.0  # -65 a -20 dBFS (Expander suave)
    compression: float = 0.55         # 0.0 a 1.0
    auto_level: bool = True           # Auto-Leveler guiado pela IA (-16 dBFS)
    deplosive: bool = True            # Anti-Puff dinâmico (P/B explosivos)
    muted: bool = False
    bypass: bool = False


@dataclass
class MeterState:
    input_db: float = -60.0
    output_db: float = -60.0
    gain_reduction_db: float = 0.0
    auto_level_db: float = 0.0
    deesser_db: float = 0.0
    speech_prob: float = 0.0
    gate_open: bool = False
    xruns: int = 0
    spectrum: tuple[float, ...] = (0.0,) * 32


def _biquad_peaking(freq: float, fs: float, gain_db: float, q: float = 1.0) -> np.ndarray:
    if abs(gain_db) < 0.05:
        return np.array([[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]], dtype=np.float64)
    a_amp = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / fs
    alpha = math.sin(w0) / (2.0 * q)
    cos_w0 = math.cos(w0)

    b0 = 1.0 + alpha * a_amp
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * a_amp
    a0 = 1.0 + alpha / a_amp
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / a_amp

    return np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]], dtype=np.float64)


class LookaheadLimiter:
    """True Peak Lookahead Limiter (5 ms de antecipação, teto -1.5 dBFS -> zero estouro)."""

    def __init__(self, sample_rate: int = 48000, lookahead_ms: float = 5.0, ceiling_db: float = -1.5):
        self.fs = sample_rate
        self.delay = max(1, int(sample_rate * lookahead_ms / 1000.0))
        self.ceiling = 10.0 ** (ceiling_db / 20.0)
        self._delay_buf = np.zeros(self.delay, dtype=np.float32)
        self._gain = 1.0
        self._attack_coeff = math.exp(-1.0 / max(1.0, self.delay * 0.45))
        self._release_coeff = math.exp(-1.0 / max(1.0, sample_rate * 0.120))

    def process(self, x: np.ndarray) -> tuple[np.ndarray, float]:
        n = len(x)
        delayed = np.empty(n, dtype=np.float32)
        if n >= self.delay:
            delayed[: self.delay] = self._delay_buf
            delayed[self.delay :] = x[: n - self.delay]
            self._delay_buf[:] = x[n - self.delay :]
        else:
            delayed[:] = self._delay_buf[:n]
            self._delay_buf[:-n] = self._delay_buf[n:]
            self._delay_buf[-n:] = x

        step = max(1, self.fs // 1000)
        n_steps = (n + step - 1) // step
        pad = n_steps * step - n
        if pad:
            x_p = np.pad(np.abs(x), (0, pad))
            d_p = np.pad(np.abs(delayed), (0, pad))
        else:
            x_p = np.abs(x)
            d_p = np.abs(delayed)
        peaks = np.maximum(x_p.reshape(n_steps, step).max(axis=1), d_p.reshape(n_steps, step).max(axis=1))

        gains = np.empty(n, dtype=np.float32)
        g = self._gain
        min_g = 1.0
        ceil = self.ceiling
        att = self._attack_coeff ** step
        rel = self._release_coeff ** step

        for idx in range(n_steps):
            start = idx * step
            end = min(n, start + step)
            peak = float(peaks[idx])
            target_g = (ceil / peak) if peak > ceil else 1.0
            prev_g = g
            if target_g < g:
                g = min(target_g, att * g + (1.0 - att) * target_g)
            else:
                g = rel * g + (1.0 - rel) * target_g
            gains[start:end] = np.linspace(prev_g, g, end - start, dtype=np.float32)
            if g < min_g:
                min_g = g

        self._gain = g
        out = np.clip(delayed * gains, -0.92, 0.92)
        gr_db = -20.0 * math.log10(max(min_g, 1e-4))
        return out, gr_db


class VoiceProcessor:
    """Processador Broadcast v3.0 Studio Pro (960 amostras = 20 ms @ 48 kHz)."""

    def __init__(self, sample_rate: int = 48000, block_size: int = 960):
        self.fs = sample_rate
        self.hop = block_size
        self.params = DSPParams()
        self.meter = MeterState()
        self._lock = threading.Lock()
        self._mute_gain = 1.0

        # 1. Passa-Alta (85 Hz) + Passa-Baixa suave (11 kHz)
        self._hp_sos = butter(2, 85.0, btype="highpass", fs=self.fs, output="sos")
        self._hp_zi = sosfilt_zi(self._hp_sos) * 0.0
        lp_cutoff = min(11000.0, self.fs * 0.42)
        self._lp_sos = butter(2, lp_cutoff, btype="lowpass", fs=self.fs, output="sos")
        self._lp_zi = sosfilt_zi(self._lp_sos) * 0.0

        # 2. Anti-Puff / De-Plosive (detecta rajadas de ar em 50-135 Hz)
        self._plosive_sos = butter(2, [50.0, 135.0], btype="bandpass", fs=self.fs, output="sos")
        self._plosive_zi = sosfilt_zi(self._plosive_sos) * 0.0
        self._plosive_att = 0.0

        # 3. Motores de IA em Lazy-Load (só carrega na RAM o motor realmente usado!)
        self._dpdfnet: Optional[DPDFNetEngine] = None
        self._dpdfnet_checked = False
        self._rnn_state = None
        self._rnn_pre_gain = 10.0 ** (6.0 / 20.0)
        self._rnn_inv_gain = 1.0 / self._rnn_pre_gain
        self._rnn_latency = int(round(958 * self.fs / 48000.0))
        self._rnn_dry_delay = np.zeros(self._rnn_latency, dtype=np.float32)
        self._speech_prob_smooth = 0.0

        # 4. Soft Expander
        self._exp_gain = 1.0
        self._exp_hold_blocks = 0
        self._gate_open = False

        # 5. EQ de Estúdio Seco (4 bandas)
        self._eq_bass_db = None
        self._eq_clarity_db = None
        self._eq_sos = np.zeros((4, 6), dtype=np.float64)
        self._eq_zi = np.zeros((4, 2), dtype=np.float64)
        self._update_eq_filters(force=True)

        # 6. Warmth / Exciter Valvulado (banda 95-380 Hz)
        self._warmth_sos = butter(2, [95.0, 380.0], btype="bandpass", fs=self.fs, output="sos")
        self._warmth_zi = sosfilt_zi(self._warmth_sos) * 0.0

        # 7. De-Esser Dinâmico (banda sibilante 5.5-9.0 kHz)
        sib_hi = min(9000.0, self.fs * 0.40)
        self._deess_sos = butter(2, [5500.0, sib_hi], btype="bandpass", fs=self.fs, output="sos")
        self._deess_zi = sosfilt_zi(self._deess_sos) * 0.0
        self._deess_gain = 1.0

        # 8. Auto-Leveler Inteligente (guiado pela IA, alvo -16 dBFS)
        self._auto_lvl_db = 0.0

        # 9. Compressor Vocal Rápido (2 ms)
        self._comp_env = 0.0
        self._comp_gr_db = 0.0

        # 10. True Peak Lookahead Limiter (-1.5 dBFS)
        self._limiter = LookaheadLimiter(sample_rate=self.fs, lookahead_ms=5.0, ceiling_db=-1.5)

        # 11. Analisador de espectro FFT 32 bandas (só computa quando GUI visível -> 0% CPU na bandeja)
        self.compute_spectrum = False
        self._spec_win = np.hanning(self.hop).astype(np.float32)
        freqs = np.fft.rfftfreq(self.hop, d=1.0 / self.fs)
        edges = np.geomspace(60.0, min(12000.0, self.fs * 0.45), 33)
        self._spec_slices: list[tuple[int, int]] = []
        for i in range(32):
            idx = np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0]
            if len(idx) == 0:
                nearest = int(np.argmin(np.abs(freqs - edges[i])))
                self._spec_slices.append((nearest, nearest + 1))
            else:
                self._spec_slices.append((int(idx[0]), int(idx[-1]) + 1))
        self._spec_smooth = np.zeros(32, dtype=np.float32)

    def __del__(self):
        state = getattr(self, "_rnn_state", None)
        if state:
            try:
                _RNN_LIB.rnnoise_destroy(state)
            except Exception:
                pass
            self._rnn_state = None

    def update_params(self, **kwargs) -> None:
        with self._lock:
            for k, v in kwargs.items():
                if hasattr(self.params, k):
                    setattr(self.params, k, v)
            self._update_eq_filters(force=False)

    def _update_eq_filters(self, force: bool = False) -> None:
        bass = round(self.params.bass_db, 2)
        clarity = round(self.params.clarity_db, 2)
        if not force and bass == self._eq_bass_db and clarity == self._eq_clarity_db:
            return
        self._eq_bass_db = bass
        self._eq_clarity_db = clarity

        sos_bass = _biquad_peaking(125.0, self.fs, bass, q=1.05)
        room_cut = -3.2 - 0.25 * max(0.0, bass)
        sos_room1 = _biquad_peaking(320.0, self.fs, room_cut, q=1.35)
        sos_room2 = _biquad_peaking(580.0, self.fs, -1.8, q=1.4)
        sos_clarity = _biquad_peaking(3200.0, self.fs, clarity, q=1.05)

        self._eq_sos = np.vstack([sos_bass, sos_room1, sos_room2, sos_clarity])
        if force:
            self._eq_zi = np.zeros((4, 2), dtype=np.float64)

    def _apply_deplosive(self, x: np.ndarray, enabled: bool) -> np.ndarray:
        """Anti-Puff dinâmico: segura rajadas súbitas de ar (<135 Hz) em 'P' e 'B' sem tirar graves da voz."""
        if not enabled:
            self._plosive_att = 0.0
            return x

        sub64, self._plosive_zi = sosfilt(self._plosive_sos, x.astype(np.float64), zi=self._plosive_zi)
        sub = sub64.astype(np.float32)

        sub_rms = float(np.sqrt(np.mean(sub * sub) + 1e-12))
        tot_rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        ratio = sub_rms / (tot_rms + 1e-6)

        # Sopro de P/B concentra >62% da energia total abaixo de 135 Hz com amplitude relevante
        if ratio > 0.62 and sub_rms > 0.015:
            target_att = min(0.85, (ratio - 0.58) * 2.5)
        else:
            target_att = 0.0

        prev_att = self._plosive_att
        coeff = 0.75 if target_att > self._plosive_att else 0.22
        self._plosive_att = prev_att + coeff * (target_att - prev_att)

        if self._plosive_att < 0.01 and prev_att < 0.01:
            return x
        ramp = np.linspace(prev_att, self._plosive_att, len(x), dtype=np.float32)
        return x - sub * ramp

    def reset_states(self) -> None:
        """Zera buffers internos ao reiniciar stream SEM recarregar o modelo ONNX na RAM."""
        with self._lock:
            self._hp_zi.fill(0.0)
            self._lp_zi.fill(0.0)
            self._plosive_zi.fill(0.0)
            self._eq_zi.fill(0.0)
            self._warmth_zi.fill(0.0)
            self._deess_zi.fill(0.0)
            self._rnn_dry_delay.fill(0.0)
            if self._dpdfnet is not None:
                self._dpdfnet.reset()
            self._exp_gain = 1.0
            self._exp_hold_blocks = 0
            self._gate_open = False
            self._comp_env = 0.0
            self._comp_gr_db = 0.0
            self._auto_lvl_db = 0.0
            self._deess_gain = 1.0
            self._plosive_att = 0.0
            self._limiter = LookaheadLimiter(sample_rate=self.fs, lookahead_ms=5.0, ceiling_db=-1.5)

    def _get_dpdfnet(self) -> Optional[DPDFNetEngine]:
        if not self._dpdfnet_checked:
            self._dpdfnet_checked = True
            eng = DPDFNetEngine(sample_rate=self.fs)
            self._dpdfnet = eng if eng.available else None
        return self._dpdfnet

    def _ensure_rnnoise(self) -> None:
        if self._rnn_state is None:
            self._rnn_state = _RNN_LIB.rnnoise_create(None)

    def _apply_rnnoise(self, x: np.ndarray, strength: float) -> tuple[np.ndarray, float]:
        """Processa RNNoise direto na DLL nativa com compensação exata de fase (958 amostras)."""
        if strength <= 0.01:
            return x, 1.0
        self._ensure_rnnoise()

        boosted = np.clip(x * self._rnn_pre_gain, -0.95, 0.95)
        scaled = np.ascontiguousarray(boosted * 32767.0, dtype=np.float32)

        fsz = _RNN_FRAME_SIZE
        n = len(scaled)
        clean_scaled = np.empty(n, dtype=np.float32)
        max_prob = 0.0

        pos = 0
        while pos < n:
            end = min(n, pos + fsz)
            chunk_len = end - pos
            if chunk_len == fsz:
                buf = scaled[pos:end].copy()
            else:
                buf = np.zeros(fsz, dtype=np.float32)
                buf[:chunk_len] = scaled[pos:end]
            ptr = buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            prob = float(_RNN_LIB.rnnoise_process_frame(self._rnn_state, ptr, ptr))
            if prob > max_prob:
                max_prob = prob
            clean_scaled[pos:end] = buf[:chunk_len]
            pos = end

        clean = (clean_scaled / 32767.0) * self._rnn_inv_gain
        speech_prob = max_prob

        # Alinha o sinal dry exatamente pela latência do RNNoise (958 amostras) -> ZERO eco!
        d = self._rnn_latency
        x_aligned = np.empty(n, dtype=np.float32)
        if n >= d:
            x_aligned[:d] = self._rnn_dry_delay
            x_aligned[d:] = x[: n - d]
            self._rnn_dry_delay[:] = x[n - d :]
        else:
            x_aligned[:] = self._rnn_dry_delay[:n]
            self._rnn_dry_delay[:-n] = self._rnn_dry_delay[n:]
            self._rnn_dry_delay[-n:] = x

        voice_blend = max(0.0, min(1.0, (speech_prob - 0.15) / 0.35))
        silence_strength = min(1.0, strength * 1.35)
        eff_strength = silence_strength * (1.0 - voice_blend) + strength * voice_blend

        out = (1.0 - eff_strength) * x_aligned + eff_strength * clean
        return out, speech_prob

    def _apply_soft_expander(self, x: np.ndarray, threshold_db: float, speech_prob: float) -> np.ndarray:
        rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        level_db = 20.0 * math.log10(rms + 1e-12)

        if speech_prob > self._speech_prob_smooth:
            self._speech_prob_smooth = 0.70 * speech_prob + 0.30 * self._speech_prob_smooth
        else:
            self._speech_prob_smooth = 0.20 * speech_prob + 0.80 * self._speech_prob_smooth

        hold_blocks = max(1, int(0.32 * self.fs / self.hop))
        voice_present = (level_db >= threshold_db) or (
            self._speech_prob_smooth >= 0.25 and level_db >= (threshold_db - 10.0)
        )

        if voice_present:
            self._gate_open = True
            self._exp_hold_blocks = hold_blocks
        elif self._gate_open:
            if self._exp_hold_blocks > 0:
                self._exp_hold_blocks -= 1
            else:
                self._gate_open = False

        target_gain = 1.0 if self._gate_open else 0.04
        coeff = 0.85 if target_gain > self._exp_gain else 0.12
        next_gain = self._exp_gain + coeff * (target_gain - self._exp_gain)
        ramp = np.linspace(self._exp_gain, next_gain, len(x), dtype=np.float32)
        self._exp_gain = next_gain
        return x * ramp

    def _apply_tube_warmth(self, x: np.ndarray, amount: float) -> np.ndarray:
        """
        Warmth / Exciter Valvulado (95-380 Hz):
        Adiciona harmônicos pares sutis nos graves/médio-graves para dar corpo
        de microfone de estúdio (SM7B) mesmo em alto-falantes pequenos/telefonia.
        """
        if amount <= 0.01:
            return x

        low64, self._warmth_zi = sosfilt(self._warmth_sos, x.astype(np.float64), zi=self._warmth_zi)
        low = low64.astype(np.float32)

        # Saturação valvulada suave com leve componente de 2ª harmônica (remove DC)
        drive = 1.8 + 3.2 * amount
        sat = np.tanh(low * drive) / drive
        even_harm = (low * low) * 0.45
        even_harm -= float(np.mean(even_harm))
        warm_sig = (sat - low) + even_harm

        # Mistura controlada (máximo ~35% de adição harmônica -> rico sem distorcer)
        return x + warm_sig * (0.45 * amount)

    def _apply_deesser(self, x: np.ndarray, amount: float) -> tuple[np.ndarray, float]:
        """
        De-Esser Dinâmico split-band (5.5-9.0 kHz):
        Só atenua a banda sibilante nos instantes exatos de 'S', 'Z', 'X', 'Ch'.
        """
        if amount <= 0.01:
            self._deess_gain = 1.0
            return x, 0.0

        sib64, self._deess_zi = sosfilt(self._deess_sos, x.astype(np.float64), zi=self._deess_zi)
        sib = sib64.astype(np.float32)

        sib_rms = float(np.sqrt(np.mean(sib * sib) + 1e-12))
        tot_rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        sib_ratio = sib_rms / (tot_rms + 1e-6)

        # Limiar adaptativo: quanto maior `amount`, mais sensível ao 'S'
        thresh_ratio = 0.28 - 0.14 * amount  # 0.28 a 0.14
        if sib_ratio > thresh_ratio and sib_rms > 0.002:
            excess = (sib_ratio - thresh_ratio) / max(0.05, thresh_ratio)
            # Redução máxima de -10 dB na banda sibilante
            red_db = min(10.0 * amount, excess * 6.5 * amount)
            target_g = 10.0 ** (-red_db / 20.0)
        else:
            target_g = 1.0

        prev_g = self._deess_gain
        coeff = 0.72 if target_g < prev_g else 0.22
        next_g = prev_g + coeff * (target_g - prev_g)
        self._deess_gain = next_g

        ramp = np.linspace(prev_g, next_g, len(x), dtype=np.float32)
        # Substitui apenas a banda sibilante atenuada, mantendo o resto da voz intacto!
        out = x - sib * (1.0 - ramp)
        gr_db = -20.0 * math.log10(max(next_g, 1e-4))
        return out, gr_db

    def _apply_auto_leveler(self, x: np.ndarray, enabled: bool, speech_prob: float) -> tuple[np.ndarray, float]:
        """
        Auto-Leveler Inteligente (Broadcast AGC guiado pela IA):
        - Só ajusta o ganho quando a IA confirma voz humana (speech_prob >= 0.55)
        - NUNCA amplifica ruído de fundo no silêncio!
        - Mantém a voz suavemente próxima de -16 dBFS (faixa -6 dB a +9 dB)
        """
        if not enabled:
            self._auto_lvl_db *= 0.90
            return x, self._auto_lvl_db

        rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        level_db = 20.0 * math.log10(rms + 1e-12)

        prev_db = self._auto_lvl_db
        if speech_prob >= 0.55 and level_db > -38.0:
            target_db = -16.0
            error_db = target_db - level_db
            desired_db = max(-6.0, min(9.0, prev_db + error_db * 0.25))
            # Sobe devagar (~800 ms) para não bombear, abaixa mais rápido (~250 ms)
            coeff = 0.035 if desired_db > prev_db else 0.09
            self._auto_lvl_db = prev_db + coeff * (desired_db - prev_db)

        g0 = 10.0 ** (prev_db / 20.0)
        g1 = 10.0 ** (self._auto_lvl_db / 20.0)
        ramp = np.linspace(g0, g1, len(x), dtype=np.float32)
        return x * ramp, self._auto_lvl_db

    def _apply_vocal_compressor(self, x: np.ndarray, comp_amount: float) -> tuple[np.ndarray, float]:
        if comp_amount <= 0.01:
            self._comp_gr_db = 0.0
            return x, 0.0

        threshold_db = -14.0 - 10.0 * comp_amount
        ratio = 1.5 + 2.5 * comp_amount
        knee_db = 8.0
        makeup_db = comp_amount * 2.0

        n = len(x)
        step = max(1, self.fs // 500)
        gains = np.empty(n, dtype=np.float32)
        att = math.exp(-step / (self.fs * 0.006))
        rel = math.exp(-step / (self.fs * 0.160))

        env = self._comp_env
        gr_db = self._comp_gr_db
        max_gr = 0.0

        for start in range(0, n, step):
            end = min(n, start + step)
            seg = x[start:end]
            rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
            env = (att * env + (1.0 - att) * rms) if rms > env else (rel * env + (1.0 - rel) * rms)
            env_db = 20.0 * math.log10(env + 1e-12)
            over_db = env_db - threshold_db
            if over_db <= -knee_db / 2.0:
                target_gr = 0.0
            elif over_db >= knee_db / 2.0:
                target_gr = over_db * (1.0 - 1.0 / ratio)
            else:
                kx = over_db + knee_db / 2.0
                target_gr = ((1.0 - 1.0 / ratio) * (kx * kx)) / (2.0 * knee_db)

            prev_g = 10.0 ** ((-gr_db + makeup_db) / 20.0)
            gr_db = 0.5 * gr_db + 0.5 * target_gr
            next_g = 10.0 ** ((-gr_db + makeup_db) / 20.0)
            gains[start:end] = np.linspace(prev_g, next_g, end - start, dtype=np.float32)
            if gr_db > max_gr:
                max_gr = gr_db

        self._comp_env = env
        self._comp_gr_db = gr_db
        return x * gains, max_gr

    def process_block(self, mono_in: np.ndarray) -> np.ndarray:
        """Processa um bloco mono float32 de 960 amostras (20 ms @ 48 kHz)."""
        x = np.asarray(mono_in, dtype=np.float32)
        in_rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        in_db = max(-60.0, min(0.0, 20.0 * math.log10(in_rms + 1e-12)))

        with self._lock:
            p = DSPParams(
                gain_db=self.params.gain_db,
                bass_db=self.params.bass_db,
                clarity_db=self.params.clarity_db,
                warmth=self.params.warmth,
                noise_reduction=self.params.noise_reduction,
                ai_engine=self.params.ai_engine,
                deesser=self.params.deesser,
                gate_threshold_db=self.params.gate_threshold_db,
                compression=self.params.compression,
                auto_level=self.params.auto_level,
                deplosive=self.params.deplosive,
                muted=self.params.muted,
                bypass=self.params.bypass,
            )

            # Mute suave sem clique (mantém medidor de entrada ativo!)
            target_mute = 0.0 if p.muted else 1.0
            if p.muted and self._mute_gain < 1e-4:
                out = np.zeros_like(x)
                total_gr_db = 0.0
                auto_db = self._auto_lvl_db
                deess_db = 0.0
                gate_open = False
                speech_prob = 0.0
            elif p.bypass:
                out = x
                total_gr_db = 0.0
                auto_db = 0.0
                deess_db = 0.0
                gate_open = True
                speech_prob = 1.0
            else:
                # 1. Passa-Alta 85 Hz
                y64, self._hp_zi = sosfilt(self._hp_sos, x.astype(np.float64), zi=self._hp_zi)
                y = y64.astype(np.float32)

                # 2. Anti-Puff / De-Plosive (P/B explosivos)
                y = self._apply_deplosive(y, p.deplosive)

                # 3. Cancelamento de Ruído Neural (DPDFNet Krisp-Grade ou RNNoise 48kHz - Lazy Load)
                dpdf = self._get_dpdfnet() if p.ai_engine == "dpdfnet" else None
                if dpdf is not None:
                    y, speech_prob = dpdf.process(y, p.noise_reduction)
                else:
                    y, speech_prob = self._apply_rnnoise(y, p.noise_reduction)

                # 4. Passa-Baixa suave 11 kHz (desnecessário se DPDFNet 16kHz já filtrou em 7.2kHz!)
                if dpdf is None:
                    y64, self._lp_zi = sosfilt(self._lp_sos, y.astype(np.float64), zi=self._lp_zi)
                    y = y64.astype(np.float32)

                # 5. Soft Expander
                y = self._apply_soft_expander(y, p.gate_threshold_db, speech_prob)
                gate_open = self._gate_open

                # Fast-path de silêncio: quando o gate está fechado e a saída está abaixo de -62 dBFS,
                # pula Warmth, De-Esser, Auto-Leveler e Compressor (economiza CPU ouvindo o cliente!)
                if not gate_open and self._exp_gain <= 0.05 and float(np.max(np.abs(y))) < 0.001:
                    out = y
                    deess_db = 0.0
                    auto_db = self._auto_lvl_db
                    total_gr_db = 0.0
                else:
                    # 6. EQ de Estúdio Seco (4 bandas)
                    y64, self._eq_zi = sosfilt(self._eq_sos, y.astype(np.float64), zi=self._eq_zi)
                    y = y64.astype(np.float32)

                    # 7. Warmth / Exciter Valvulado
                    y = self._apply_tube_warmth(y, p.warmth)

                    # 8. De-Esser Dinâmico (tira "S"/"Ch" ardido)
                    y, deess_db = self._apply_deesser(y, p.deesser)

                    # 9. Ganho Manual + Auto-Leveler Inteligente (IA)
                    y = y * (10.0 ** (p.gain_db / 20.0))
                    y, auto_db = self._apply_auto_leveler(y, p.auto_level, speech_prob)

                    # 10. Compressor Vocal + Lookahead Limiter (-1.5 dBFS)
                    y, comp_gr = self._apply_vocal_compressor(y, p.compression)
                    out, lim_gr = self._limiter.process(y)
                    total_gr_db = comp_gr + lim_gr

            # Aplica rampa suave de mute/unmute
            if abs(self._mute_gain - target_mute) > 1e-4:
                ramp = np.linspace(self._mute_gain, target_mute, len(out), dtype=np.float32)
                out = out * ramp
                self._mute_gain = target_mute

            out_rms = float(np.sqrt(np.mean(out * out) + 1e-12))
            out_db = max(-60.0, min(0.0, 20.0 * math.log10(out_rms + 1e-12)))

            self.meter.input_db = 0.55 * self.meter.input_db + 0.45 * in_db
            self.meter.output_db = 0.55 * self.meter.output_db + 0.45 * out_db
            self.meter.gain_reduction_db = total_gr_db
            self.meter.auto_level_db = auto_db
            self.meter.deesser_db = deess_db
            self.meter.speech_prob = speech_prob
            self.meter.gate_open = gate_open

            if self.compute_spectrum and len(out) == self.hop:
                mag = np.abs(np.fft.rfft(out * self._spec_win)) * (2.0 / self.hop)
                bands = np.empty(32, dtype=np.float32)
                for bi, (s0, s1) in enumerate(self._spec_slices):
                    v = float(np.max(mag[s0:s1]))
                    db = 20.0 * math.log10(v + 1e-6)
                    bands[bi] = max(0.0, min(1.0, (db + 64.0) / 56.0))
                self._spec_smooth = 0.55 * self._spec_smooth + 0.45 * bands
                self.meter.spectrum = tuple(round(float(v), 3) for v in self._spec_smooth)

        return out


class AudioRouter:
    """Gerencia a stream de áudio em tempo real com buffer estável anti-picote."""

    def __init__(self, sample_rate: int = 48000, block_size: int = 960):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.processor = VoiceProcessor(sample_rate=sample_rate, block_size=block_size)
        self._stream: Optional[sd.Stream] = None
        self._running = False
        self._out_channels = 1
        self._rec_lock = threading.Lock()
        self._rec_remaining = 0
        self._rec_chunks: list[np.ndarray] = []
        self._rec_done_cb: Optional[Callable[[np.ndarray, int], None]] = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_recording_test(self) -> bool:
        return self._rec_remaining > 0

    def start_test_recording(self, seconds: float, on_done: Callable[[np.ndarray, int], None]) -> None:
        with self._rec_lock:
            self._rec_chunks = []
            self._rec_remaining = max(1, int(seconds * self.sample_rate))
            self._rec_done_cb = on_done

    @staticmethod
    def play_audio_buffer(samples: np.ndarray, sample_rate: int, output_device: Optional[int] = None) -> None:
        if output_device is not None:
            out_info = sd.query_devices(output_device)
            ch = min(2, int(out_info["max_output_channels"]))
        else:
            ch = 2
        buf = np.column_stack((samples, samples)).astype(np.float32) if ch == 2 else samples.astype(np.float32)
        sd.play(buf, samplerate=sample_rate, device=output_device)

    @staticmethod
    def play_mute_beep(muted: bool, output_device: Optional[int] = None) -> None:
        """Toca um bip super discreto e suave (55 ms) no fone ao mutar/desmutar."""
        sr = 48000
        dur = 0.055
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float32) / sr
        f0, f1 = (540.0, 360.0) if muted else (420.0, 660.0)
        freq = np.linspace(f0, f1, n, dtype=np.float32)
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        env = np.sin(np.pi * np.linspace(0.0, 1.0, n, dtype=np.float32)) ** 1.5
        beep = (0.09 * np.sin(phase) * env).astype(np.float32)
        try:
            AudioRouter.play_audio_buffer(beep, sr, output_device=output_device)
        except Exception:
            pass

    @staticmethod
    def list_devices() -> tuple[list[dict], list[dict]]:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()

        api_rank = {"Windows WASAPI": 0, "Windows DirectSound": 1, "MME": 2}
        seen_in = {}
        seen_out = {}

        for idx, dev in enumerate(devices):
            api_name = hostapis[dev["hostapi"]]["name"]
            if api_name not in api_rank:
                continue
            rank = api_rank[api_name]
            name = dev["name"].strip()
            if "cable in 16ch" in name.lower():
                continue

            if dev["max_input_channels"] > 0:
                key = name[:26].lower()
                item = {
                    "index": idx,
                    "name": name,
                    "api": api_name,
                    "channels": int(dev["max_input_channels"]),
                    "samplerate": int(dev["default_samplerate"]),
                    "rank": rank,
                }
                if key not in seen_in or rank < seen_in[key]["rank"]:
                    seen_in[key] = item

            if dev["max_output_channels"] > 0:
                key = name[:26].lower()
                item = {
                    "index": idx,
                    "name": name,
                    "api": api_name,
                    "channels": int(dev["max_output_channels"]),
                    "samplerate": int(dev["default_samplerate"]),
                    "rank": rank,
                }
                if key not in seen_out or rank < seen_out[key]["rank"]:
                    seen_out[key] = item

        inputs = sorted(seen_in.values(), key=lambda d: (d["rank"], d["name"].lower()))
        outputs = sorted(seen_out.values(), key=lambda d: (d["rank"], d["name"].lower()))
        return inputs, outputs

    def start(
        self,
        input_device: int,
        output_device: int,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.stop()
        in_info = sd.query_devices(input_device)
        out_info = sd.query_devices(output_device)

        in_ch = 1
        out_ch = min(2, int(out_info["max_output_channels"]))
        self._out_channels = out_ch

        sr = 48000
        try:
            sd.check_input_settings(device=input_device, channels=in_ch, samplerate=sr, dtype="float32")
            sd.check_output_settings(device=output_device, channels=out_ch, samplerate=sr, dtype="float32")
        except Exception:
            sr = int(in_info["default_samplerate"]) or 44100

        self.sample_rate = sr
        # Reaproveita o VoiceProcessor (e a sessão ONNX já na RAM!) se a taxa for a mesma
        if self.processor.fs == sr and self.processor.hop == self.block_size:
            self.processor.reset_states()
        else:
            current_params = self.processor.params
            self.processor = VoiceProcessor(sample_rate=sr, block_size=self.block_size)
            self.processor.params = current_params
            self.processor._update_eq_filters(force=True)

        def callback(indata, outdata, frames, time_info, status):
            if status:
                self.processor.meter.xruns += 1
            mono_in = indata[:, 0]
            processed = self.processor.process_block(mono_in)
            if self._out_channels == 1:
                outdata[:, 0] = processed
            else:
                outdata[:, 0] = processed
                outdata[:, 1] = processed

            done_cb = None
            audio_ready = None
            with self._rec_lock:
                if self._rec_remaining > 0:
                    take = min(self._rec_remaining, len(processed))
                    self._rec_chunks.append(processed[:take].copy())
                    self._rec_remaining -= take
                    if self._rec_remaining == 0 and self._rec_done_cb is not None:
                        done_cb = self._rec_done_cb
                        self._rec_done_cb = None
                        audio_ready = np.concatenate(self._rec_chunks)
                        self._rec_chunks = []
            if done_cb is not None and audio_ready is not None:
                threading.Thread(
                    target=done_cb,
                    args=(audio_ready, self.sample_rate),
                    daemon=True,
                ).start()

        try:
            self._stream = sd.Stream(
                device=(input_device, output_device),
                samplerate=sr,
                blocksize=self.block_size,
                dtype="float32",
                channels=(in_ch, out_ch),
                latency=0.05,
                callback=callback,
            )
            self._stream.start()
            self._running = True
        except Exception as exc:
            self._running = False
            self._stream = None
            if on_error:
                on_error(str(exc))
            raise

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.processor.meter = MeterState()
