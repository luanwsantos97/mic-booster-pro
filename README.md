# 🎙️ Mic Booster Pro — Studio Voice DSP

Aplicativo desktop gratuito e 100% offline para Windows 10/11 que transforma **qualquer microfone de headset, USB, P2 ou notebook** em áudio de estúdio em tempo real — mais alto, mais grave, com cancelamento de ruído neural nível Krisp (**DPDFNet** + **RNNoise**) e sem nunca estourar.

Funciona com **qualquer aplicativo de chamadas ou gravação**: Cisco Jabber, Microsoft Teams, Discord, Zoom, Google Meet, OBS Studio, WhatsApp Desktop, etc.

---

## 🎨 Duas Versões Disponíveis na Aba [Releases](../../releases/latest)

Ambas compartilham **exatamente o mesmo motor de áudio profissional** — escolha o visual que preferir:

| Versão | Destaque | Para quem é ideal |
| :--- | :--- | :--- |
| **Visual 2.0 (`MicBoosterPro-Visual2.0-v4.0-Portatil.zip`)** | Interface moderna em **Edge WebView2 nativo** com 3 abas, **Espectro FFT real + Curva EQ ao vivo**, **Modo Compacto (estilo Krisp)**, **Perfis Customizados**, **Diagnóstico 1-Clique**, **Alerta "Falando Mutado"** e **Bip discreto de Mute**. | Quem quer visual premium de estúdio e máxima usabilidade. |
| **Visual Clássico (`MicBoosterPro-Classico-v3.4.1-Portatil.zip`)** | Interface direta em 1 tela (`CustomTkinter`), consumo ultrabaixo (**~140 MB RAM**). | PCs mais modestos ou quem prefere tudo em uma única tela compacta. |

---

## ✨ Recursos Principais

- **Cancelamento de Ruído Neural Nível Krisp (DPDFNet + RNNoise):**
  - Motor padrão **DPDFNet (ONNX C++)** com redução real de até **-71 dB** (apaga teclado mecânico, ventilador, TV, cachorro, obra e escritório barulhento).
  - Alternância de 1 clique com **RNNoise 48 kHz** (ainda mais leve).
  - Compensação exata de fase (`2404` / `958` amostras) — **zero eco / zero som de salão**.
- **Cadeia de Voz Estilo Estúdio / Broadcast (10 estágios):**
  - **Boost limpo até +24 dB** para headsets com microfone baixo;
  - **EQ de Cabine Seca (4 bandas):** grave firme em `125 Hz`, corte de sala em `320 Hz` e `580 Hz`, clareza vocal em `3.2 kHz`;
  - **Warmth Valvulado (`95–380 Hz`):** harmônicos quentes sutis que deixam a voz cheia até em telefonia/viva-voz;
  - **De-Esser Dinâmico (`5.5–9.0 kHz`):** suaviza "S", "Z" e "Ch" estridentes;
  - **Anti-Puff / De-Plosive:** segura rajadas de ar em "P" e "B";
  - **Auto-Leveler Inteligente (IA):** mantém a voz em `-16 dBFS` atuando *somente* quando há fala;
  - **Compressor Vocal Rápido + True Peak Lookahead Limiter (`-1.5 dBFS`):** voz alta e firme, **zero distorção/clipping**.
- **Produtividade & Controle Rápido:**
  - **Atalho Global de Mute configurável** (ex.: `Ctrl+Shift+M`, `F9`, `Pause`) usando API nativa `RegisterHotKey` do Windows (sem keylogger);
  - **Funciona até sem VB-Cable para Mutar:** quando o processamento está pausado, o Mute atua direto no microfone físico via Windows Core Audio;
  - **Clique esquerdo na bandeja** muta/desmuta na hora; fechar no **`X`** mantém rodando silenciosamente perto do relógio;
  - **Verificador Automático de Atualizações** via GitHub Releases (100% silencioso se offline ou em rede corporativa);
  - Suporte à flag `--minimized` para iniciar silenciosamente junto com o Windows.

---

## 🚀 Como Usar (Versão Portátil — Sem instalar Python)

1. Instale o driver gratuito de áudio virtual **[VB-Cable](https://vb-audio.com/Cable/)** (1 única vez).
   - *Importante:* após instalar o VB-Cable, abra **Som → Reprodução** no Windows e garanta que o seu **fone de ouvido/headset** continue como **Dispositivo Padrão**.
2. Baixe o `.zip` da versão desejada na aba **[Releases](../../releases/latest)** e extraia em uma pasta local.
3. Execute **`MicBoosterPro_Visual2.exe`** (ou `MicBoosterPro.exe` na versão clássica) como usuário normal — **não precisa de Admin**.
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

# Para abrir o Visual 2.0 (Studio WebView):
.\.venv\Scripts\python.exe app_v2.py

# Ou para abrir o Visual Clássico:
.\.venv\Scripts\python.exe app.py
```

---

## 📄 Licença

Distribuído sob a licença **MIT**. Veja [LICENSE](LICENSE) para mais detalhes.
