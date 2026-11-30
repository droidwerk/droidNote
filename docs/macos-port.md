# Port do DroidNote para macOS (Intel e Apple Silicon)

Port implementado em 29/11/2026.

## Como compilar

```bash
installer/build-macos.sh
```

Gera `installer/out/DroidNote-universal.dmg` (Intel e Apple Silicon, macOS 14.2+). Com `APPLE_SIGNING_IDENTITY` e credenciais de notarização, assina com Developer ID e notariza; sem elas a assinatura é ad-hoc e o usuário precisa liberar o app em Ajustes > Privacidade e Segurança.

## Arquitetura

- Um app universal com dois Pythons embutidos (`aarch64` e `x86_64`), sem PyInstaller no mac.
- Áudio, microfone e processos que usam o mic: helper Swift `backend/native/macos/audiotap.swift` (Core Audio process tap).
- Segredos no Keychain; início com a sessão por LaunchAgent.
- `onnxruntime` 1.23.2 somente no Intel.
- Detecção de reunião segue desligada, como no Windows (`MEETING_DETECTION_ENABLED = False`).

## Antes de publicar no site

- Testar o DMG baixado pelo navegador em um Mac Apple Silicon (nunca executado) e em um Intel: permissões, gravação de microfone e de áudio do sistema, bolha sobre app em tela cheia, troca de AirPods, autostart, instalação do Ollama.
- Assinar com Developer ID e notarizar.
- Publicar: commit com `[release]` na branch `macos` (ver [RELEASING.md](RELEASING.md#macos-branch-macos)).
- Compilar e testar no Windows.
