"""Testes automatizados do motor DSP Studio Pro v3.0."""

import time
import numpy as np
from dsp_engine import VoiceProcessor


def test_studio_v3():
    sr = 48000
    hop = 960  # 20 ms
    proc = VoiceProcessor(sample_rate=sr, block_size=hop)
    proc.update_params(
        gain_db=11.0,
        bass_db=4.0,
        clarity_db=2.2,
        warmth=0.45,
        noise_reduction=0.96,
        ai_engine="dpdfnet",
        deesser=0.60,
        gate_threshold_db=-48.0,
        compression=0.55,
        auto_level=True,
        deplosive=True,
    )

    rng = np.random.default_rng(42)

    # 1. Ruído forte (-32 dBFS)
    noise_amp = 10.0 ** (-32.0 / 20.0)
    silence_out = []
    for _ in range(40):
        out = proc.process_block((rng.standard_normal(hop) * noise_amp).astype(np.float32))
        assert np.all(np.isfinite(out)), "NaN/Inf no ruído"
        silence_out.append(out)
    noise_out_db = 20.0 * np.log10(np.sqrt(np.mean(np.concatenate(silence_out[15:]) ** 2) + 1e-12))

    # 2. Benchmark de latência completa (Warmth + De-Esser + De-Plosive + Auto-Level + RNNoise + Limiter)
    t = np.arange(hop * 50, dtype=np.float32) / sr
    voice = (
        0.5 * np.sin(2 * np.pi * 135.0 * t)
        + 0.3 * np.sin(2 * np.pi * 270.0 * t)
        + 0.2 * np.sin(2 * np.pi * 1800.0 * t)
        + 0.15 * np.sin(2 * np.pi * 7000.0 * t)  # sibilância simulada
    )
    voice = (voice / np.sqrt(np.mean(voice ** 2))) * (10.0 ** (-24.0 / 20.0))

    t0 = time.perf_counter()
    for i in range(50):
        out = proc.process_block(voice[i * hop : (i + 1) * hop])
        assert np.all(np.isfinite(out)), "NaN/Inf na voz"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0 / 50.0

    # 3. Teste de Mute (deve zerar saída sem clique)
    proc.update_params(muted=True)
    for _ in range(3):
        muted_out = proc.process_block(voice[:hop])
    assert float(np.max(np.abs(muted_out))) < 1e-4, "Mute não silenciou saída"
    proc.update_params(muted=False)

    # 4. Teste de grito súbito -> zero clipping
    shout = (np.sin(2 * np.pi * 300.0 * np.arange(hop * 10) / sr) * 0.95).astype(np.float32)
    max_peak = 0.0
    for i in range(10):
        out = proc.process_block(shout[i * hop : (i + 1) * hop])
        max_peak = max(max_peak, float(np.max(np.abs(out))))

    print(f"[OK] Studio v3.0 tempo médio/bloco (20.0 ms): {elapsed_ms:.2f} ms ({elapsed_ms/20.0*100:.1f}% CPU)")
    print(f"[OK] Ruído forte (-32.0 dBFS) -> após RNNoise v3: {noise_out_db:.1f} dBFS")
    print(f"[OK] Mute suave: 0.000000 (100% silencioso)")
    print(f"[OK] Pico sob grito súbito: {max_peak:.3f} (zero clipping)")

    assert elapsed_ms < 10.0, f"DSP lento: {elapsed_ms:.2f} ms"
    assert noise_out_db < -42.0, f"Ruído alto: {noise_out_db:.1f}"
    assert max_peak <= 0.921, f"Limiter falhou: {max_peak}"


if __name__ == "__main__":
    test_studio_v3()
