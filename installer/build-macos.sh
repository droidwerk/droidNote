#!/bin/bash
# DMG universal (Intel + Apple Silicon) do DroidNote: installer/out/DroidNote-universal.dmg
# Uso: installer/build-macos.sh            build completo
#      installer/build-macos.sh --backend  só monta e testa o motor (sem Tauri/DMG)
#      installer/build-macos.sh --smoke <pasta droidnote-backend>
#
# Assinatura: ad-hoc por padrão. Com APPLE_SIGNING_IDENTITY (Developer ID) usa hardened runtime;
# somando APPLE_ID + APPLE_PASSWORD + APPLE_TEAM_ID, ou APPLE_NOTARY_PROFILE
# (`xcrun notarytool store-credentials`), notariza o DMG.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
BACKEND="$ROOT/backend"
DESKTOP="$ROOT/desktop"
RES="$DESKTOP/src-tauri/resources/droidnote-backend"
CACHE="$HOME/Library/Caches/droidnote-build"
# O Tauri grava CARGO_MANIFEST_DIR no binário: compilar daqui tira o usuário desta máquina dele.
# Pasta privada do usuário: cargo e rustup herdam configuração das pastas acima, então nunca uma gravável por outros.
NEUTRAL=${DROIDNOTE_BUILD_DIR:-$(getconf DARWIN_USER_CACHE_DIR)droidnote-build}
OUT="$ROOT/installer/out/DroidNote-universal.dmg"
IDENTITY=${APPLE_SIGNING_IDENTITY:--}
export PATH="$HOME/.cargo/bin:$PATH"

# python-build-standalone (release oficial astral-sh), CPython 3.12.16, install_only.
PBS_TAG=20261124
PBS_VERSION=3.12.16
PBS_SHA_aarch64=431b99a9c2cdd37ad9b06e425be0e520d2dbce0552abe454257abef592fe3634
PBS_SHA_x86_64=ccce24cfd3f56f62561d2c9480fcc567ca3a9bac68450cd73e11aeb631befa1f
# Mesmo motor de voz (e hash) do build-windows.ps1.
VOICE_SHA=7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068
VOICE_URL=https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx

fail() { echo "ERRO: $*" >&2; exit 1; }

fetch() { # url destino sha256
    if [ ! -f "$2" ] || [ "$(shasum -a 256 "$2" | cut -d' ' -f1)" != "$3" ]; then
        curl -fL --retry 3 -o "$2" "$1"
        [ "$(shasum -a 256 "$2" | cut -d' ' -f1)" = "$3" ] || { rm -f "$2"; fail "SHA-256 não confere: $1"; }
    fi
}

# Sobe o motor como o app faz, em pasta temporária (nunca a pasta de dados real).
smoke_arch() ( # pasta_droidnote-backend arch
    native=$1
    py="$native/$2/python/bin/python3.12"
    tmp=$(mktemp -d)
    pid=
    trap '[ -z "$pid" ] || kill "$pid" 2>/dev/null || true; rm -rf "$tmp"' EXIT
    token="smoke-$(uuidgen)"
    # env -i: o mesmo ambiente pobre de um app aberto pelo Finder.
    run=(env -i HOME="$tmp" TMPDIR="$tmp" PATH=/usr/bin:/bin:/usr/sbin:/sbin
        DROIDNOTE_PACKAGED=1 DROIDNOTE_NATIVE_DIR="$native" DROIDNOTE_DATA_DIR="$tmp/data"
        DROIDNOTE_PORT=0 DROIDNOTE_TOKEN="$token" "$py" -I -B)
    cd "$native"
    "${run[@]}" -m app --selfcheck | grep -q SELFCHECK_OK || fail "$2: --selfcheck falhou"
    # O selfcheck não carrega as bibliotecas nativas pesadas; e o backend precisa se ver empacotado.
    "${run[@]}" -c '
import av, ctranslate2, faster_whisper, numpy, onnxruntime, tokenizers
from app.core.config import _is_packaged
assert _is_packaged(), "backend ignora DROIDNOTE_PACKAGED"
' || fail "$2: import nativo ou modo empacotado falhou"
    [ -x "$native/droidnote-audiotap" ] || fail "droidnote-audiotap ausente"
    [ -f "$native/voice/wespeaker_resnet34_lm.onnx" ] || fail "motor de voz ausente"

    "${run[@]}" -m app >"$tmp/out" 2>"$tmp/err" &
    pid=$!
    ready=
    for _ in $(seq 240); do
        ready=$(sed -n 's/^DROIDNOTE_READY //p' "$tmp/out")
        [ -n "$ready" ] && break
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
    done
    [ -n "$ready" ] || { cat "$tmp/err" >&2; fail "$2: sem DROIDNOTE_READY"; }
    port=$(printf '%s' "$ready" | sed 's/.*"port": *\([0-9]*\).*/\1/')
    curl -fsS -m 15 -o /dev/null -H "X-DroidNote-Token: $token" "http://127.0.0.1:$port/setup/settings" ||
        fail "$2: API não respondeu após o DROIDNOTE_READY"
    echo "Smoke $2: OK"
)

smoke() { # pasta_droidnote-backend
    smoke_arch "$1" x86_64 # em Apple Silicon roda pelo Rosetta
    if [ "$(uname -m)" = arm64 ]; then
        smoke_arch "$1" aarch64
    else
        echo "AVISO: motor aarch64 NÃO testado (esta máquina é Intel)."
    fi
}

build_backend() {
    for tool in uv curl swiftc lipo; do command -v "$tool" >/dev/null || fail "$tool não encontrado"; done
    mkdir -p "$CACHE"
    rm -rf "$RES"
    mkdir -p "$RES/voice"

    req="$CACHE/requirements.txt"
    (cd "$BACKEND" && uv export --frozen --no-emit-project --no-dev --quiet -o "$req")

    for arch in aarch64 x86_64; do
        sha=PBS_SHA_$arch
        name="cpython-$PBS_VERSION+$PBS_TAG-$arch-apple-darwin-install_only.tar.gz"
        fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/$name" "$CACHE/$name" "${!sha}"
        mkdir -p "$RES/$arch"
        tar -xzf "$CACHE/$name" -C "$RES/$arch"
        site="$RES/$arch/python/lib/python3.12/site-packages"
        # 14.0: o padrão do uv (13) recusaria o wheel arm64 do onnxruntime.
        MACOSX_DEPLOYMENT_TARGET=14.0 uv pip install --target "$site" --python-version 3.12 \
            --python-platform "$arch-apple-darwin" --only-binary :all: --require-hashes -r "$req"
        rsync -a --exclude __pycache__ "$BACKEND/app" "$site/"
        # Scripts de console levam o caminho desta máquina no shebang; headers e .o não rodam
        # e a notarização reclama de Mach-O solto.
        rm -rf "$site/bin" "$RES/$arch/python/include" "$RES/$arch/python/lib/python3.12/"config-*
    done

    # .pyc já no pacote: com -B (assinatura intacta) o motor recompilaria tudo a cada abertura.
    host=$(uname -m | sed 's/arm64/aarch64/')
    for arch in aarch64 x86_64; do
        # Alguns pacotes trazem arquivos de teste que não compilam; não é erro do build.
        "$RES/$host/python/bin/python3.12" -I -B -m compileall -qq -f -j0 --invalidation-mode unchecked-hash \
            -s "$RES/$arch" -p /droidnote "$RES/$arch/python/lib" >/dev/null || true
    done

    sh "$BACKEND/native/macos/build.sh" "$RES"
    fetch "$VOICE_URL" "$CACHE/wespeaker_resnet34_lm.onnx" "$VOICE_SHA"
    cp "$CACHE/wespeaker_resnet34_lm.onnx" "$RES/voice/"
}

sign() { # arquivo [plist de entitlements] [opções extras]
    local target=$1 entitlements=${2:-}
    shift "$(($# < 2 ? $# : 2))"
    local opts=(--force --sign "$IDENTITY")
    if [ "$IDENTITY" != - ]; then
        opts+=(--options runtime --timestamp)
        [ -z "$entitlements" ] || opts+=(--entitlements "$DESKTOP/src-tauri/$entitlements")
    fi
    codesign "${opts[@]}" "$@" "$target"
}

sign_app() { # DroidNote.app
    # De dentro para fora: todos os Mach-O (os mais fundos primeiro) e só então o .app.
    find "$1/Contents" -type f -print0 | xargs -0 file -h |
        grep -E 'Mach-O.*(executable|dynamically linked shared library|bundle)' |
        sed -E 's/( \(for architecture [^)]*\))?:.*//' | sort -u |
        awk '{ print gsub("/", "/") "\t" $0 }' | sort -rn | cut -f2- |
        while IFS= read -r bin; do
            case "$bin" in
                */Contents/MacOS/*) ;; # assinado junto com o .app
                */droidnote-audiotap) sign "$bin" Entitlements.plist --identifier app.droidnote.audiotap ;;
                */python/bin/*) sign "$bin" Entitlements.python.plist ;;
                *) sign "$bin" ;;
            esac
        done
    sign "$1" Entitlements.plist
    codesign --verify --deep --strict "$1"
}

build_app() {
    for tool in npm cargo rustup; do command -v "$tool" >/dev/null || fail "$tool não encontrado"; done
    rustup target add aarch64-apple-darwin x86_64-apple-darwin

    (cd "$DESKTOP" && npm ci && npm run build)

    [ ! -L "$NEUTRAL" ] || fail "$NEUTRAL é um link simbólico"
    mkdir -p "$NEUTRAL"
    [ -O "$NEUTRAL" ] || fail "$NEUTRAL pertence a outro usuário"
    chmod 700 "$NEUTRAL"
    # Caminho real (/var é link para /private/var): é o que o remap do rustc precisa casar.
    NEUTRAL=$(cd "$NEUTRAL" && pwd -P)
    rsync -a --delete --exclude target --exclude gen --exclude resources "$DESKTOP/src-tauri/" "$NEUTRAL/src-tauri/"
    rsync -a --delete "$DESKTOP/dist/" "$NEUTRAL/dist/"
    cp "$DESKTOP/package.json" "$NEUTRAL/"

    app="$NEUTRAL/target/universal-apple-darwin/release/bundle/macos/DroidNote.app"
    rm -rf "$app"
    sep=$'\x1f'
    # Sem as variáveis APPLE_*: o app só pode ser assinado depois de receber o motor.
    (cd "$NEUTRAL" && env -u APPLE_SIGNING_IDENTITY -u APPLE_CERTIFICATE -u APPLE_ID -u APPLE_PASSWORD \
        -u APPLE_TEAM_ID -u APPLE_API_KEY -u APPLE_API_ISSUER \
        CARGO_TARGET_DIR="$NEUTRAL/target" \
        CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo${sep}--remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=/rustup${sep}--remap-path-prefix=$NEUTRAL=/droidnote" \
        "$DESKTOP/node_modules/.bin/tauri" build --target universal-apple-darwin \
        --config '{"build":{"beforeBuildCommand":""}}' -- --locked)
    [ -d "$app" ] || fail "tauri build não gerou $app"
    lipo "$app/Contents/MacOS/"* -verify_arch x86_64 arm64 || fail "binário do app não é universal"
    ! grep -aqF "$HOME/" "$app/Contents/MacOS/"* || fail "o binário leva o caminho do usuário desta máquina"

    ditto "$RES" "$app/Contents/Resources/droidnote-backend"
    # Textos dos pedidos de permissão no idioma do sistema.
    ditto "$DESKTOP/src-tauri/macos-lproj" "$app/Contents/Resources"
    sign_app "$app"
    smoke "$app/Contents/Resources/droidnote-backend"
    codesign --verify --deep --strict "$app" # o motor rodou: nada pode ter sido gravado no pacote

    stage="$NEUTRAL/dmg"
    rm -rf "$stage"
    mkdir -p "$stage" "$(dirname "$OUT")"
    ditto "$app" "$stage/DroidNote.app"
    ln -s /Applications "$stage/Applications"
    hdiutil create -volname DroidNote -srcfolder "$stage" -ov -format UDZO "$OUT"
    rm -rf "$stage"

    if [ "$IDENTITY" = - ]; then
        echo "AVISO: assinatura ad-hoc, sem notarização. O usuário precisa liberar o app em Privacidade e Segurança."
    else
        codesign --force --timestamp --sign "$IDENTITY" "$OUT"
        auth=()
        if [ -n "${APPLE_NOTARY_PROFILE:-}" ]; then
            auth=(--keychain-profile "$APPLE_NOTARY_PROFILE")
        elif [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_PASSWORD:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ]; then
            auth=(--apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$APPLE_TEAM_ID")
        fi
        if [ ${#auth[@]} -gt 0 ]; then
            xcrun notarytool submit "$OUT" "${auth[@]}" --wait
            xcrun stapler staple "$OUT" # falha se a Apple recusou
        else
            echo "AVISO: assinado com Developer ID, mas sem credenciais: NÃO notarizado."
        fi
    fi
    echo "DMG: $OUT"
}

[ "$(uname -s)" = Darwin ] || fail "só roda no macOS"
case "${1:-}" in
    --smoke) smoke "$(cd "$2" && pwd)" ;;
    --backend) build_backend && smoke "$RES" ;;
    "") build_backend && build_app ;;
    *) fail "opção desconhecida: $1" ;;
esac
