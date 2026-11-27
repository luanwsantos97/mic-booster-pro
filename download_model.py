"""Baixa automaticamente o modelo neural DPDFNet (8.4 MB) do release oficial do sherpa-onnx."""

from pathlib import Path
import urllib.request

MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speech-enhancement-models/dpdfnet_baseline.onnx"
)


def main() -> None:
    models_dir = Path(__file__).resolve().parent / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    target = models_dir / "dpdfnet_baseline.onnx"
    if target.exists():
        print(f"Modelo já existe em: {target}")
        return
    print(f"Baixando {MODEL_URL} ...")
    urllib.request.urlretrieve(MODEL_URL, target)
    size_mb = target.stat().st_size / (1024 * 1024)
    print(f"Concluído! ({size_mb:.2f} MB) -> {target}")


if __name__ == "__main__":
    main()
