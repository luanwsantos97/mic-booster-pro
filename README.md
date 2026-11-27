# 🎙️ Mic Booster Pro — Studio Voice DSP

Aplicativo desktop leve e 100% offline para Windows 10/11 que transforma **qualquer microfone de headset, USB, P2 ou notebook** em áudio de estúdio em tempo real — mais alto, mais grave, com cancelamento de ruído neural nível Krisp (**DPDFNet** + **RNNoise**) e sem nunca estourar.

Funciona com **qualquer aplicativo de chamadas ou gravação**: Cisco Jabber, Microsoft Teams, Discord, Zoom, Google Meet, OBS Studio, WhatsApp Desktop, etc.

---

## ✨ Recursos Principais

- **Cancelamento de Ruído Neural Nível Krisp (DPDFNet + RNNoise):**
  - Motor padrão **DPDFNet (ONNX C++)** com redução real de até **-71 dB** (apaga teclado mecânico, ventilador, TV, cachorro, obra e escritório barulhento).
  - Seletor de 1 clique para alternar com **RNNoise 48 kHz** (ainda mais leve).
  - Compensação exata de fase (`2404` / `958` amostras) — **zero eco / zero som de salão**.
- **Cadeia de Voz Estilo Estúdio / Broadcast:**
  - **Boost limpo até +24 dB** para headsets com microfone baixo;
  - **EQ de Cabine Seca (4 bandas):** grave firme em `125 Hz`, corte de ressonância de sala em `320 Hz` e `580 Hz`, clareza vocal em `3.2 kHz`;
  - **Warmth Valvulado (`95–380 Hz`):** harmônicos quentes sutis que deixam a voz cheia até em telefonia/viva-voz;
  - **De-Esser Dinâmico (`5.5–9.0 kHz`):** suaviza "S", "Z" e "Ch" estridentes;
  - **Anti-Puff / De-Plosive:** segura rajadas de ar em "P" e "B";
  - **Auto-Leveler Inteligente (IA):** mantém a voz em `-16 dBFS` atuando *somente* quando há fala (nunca amplifica ruído no silêncio);
  - **Compressor Vocal Rápido + True Peak Lookahead Limiter (`-1.5 dBFS`):** voz alta e firme, **zero distorção/clipping**.
- **Usabilidade & Baixo Consumo (~140 MB RAM):**
  - Interface **Studio Dark** em 2 colunas com VU Meters segmentados + peak-hold + marcação da Zona Ideal de Voz;
  - Botão **🎧 Testar 4s no Fone** para ouvir exatamente como sua voz chega na chamada;
  - **Auto-início** com VB-Cable, **Mute rápido** (`Ctrl+M` ou bandeja) e execução silenciosa na **bandeja do sistema** ao fechar no `X`.
- **Privacidade & Segurança:**
  - 100% offline — zero telemetria, zero conexões de rede, zero escrita no Registro do Windows, zero privilégios de Administrador para rodar.

---

## 🚀 Como Usar (Versão Portátil — Sem instalar Python)

1. Instale o driver gratuito de áudio virtual **[VB-Cable](https://vb-audio.com/Cable/)** (1 única vez).
   - *Importante:* após instalar o VB-Cable, abra as configurações de **Som → Reprodução** do Windows e garanta que o seu **fone de ouvido/headset** continue como **Dispositivo Padrão**.
2. Baixe o **`MicBoosterPro-v3.2-Portatil.zip`** na aba **[Releases](../../releases)** e extraia em uma pasta local.
3. Execute **`MicBoosterPro.exe`** (não precisa de Admin) — ele já conecta automaticamente seu microfone no `CABLE Input`.
4. No seu app de chamadas (**Cisco Jabber, Teams, Discord, Zoom, Meet, OBS**):
   - **Microfone (Entrada):** `CABLE Output (VB-Audio Virtual Cable)`
   - **Alto-falante (Saída):** seu fone de ouvido / headset.

---

## 🛠️ Rodar pelo Código-Fonte (Desenvolvedores)

Requisitos: **Python 3.11+** (Windows 10/11).

```powershell
git clone https://github.com/luanwsantos97/mic-booster-pro.git
cd mic-booster-pro
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download_model.py
.\.venv\Scripts\python.exe app.py
```

Para rodar os testes do motor DSP:
```powershell
.\.venv\Scripts\python.exe test_dsp.py
```

---

## 📄 Licença

Distribuído sob a licença **MIT**. Veja [LICENSE](LICENSE) para mais detalhes.
