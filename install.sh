#!/bin/bash
# Instala o DroidNote no macOS (14.2+, Intel ou Apple Silicon) sem cliques:
#
#   curl -fsSL https://raw.githubusercontent.com/droidwerk/droidNote/macos/install.sh | bash
#
# 1. Baixa o DroidNote-universal.dmg e o SHA256SUMS.txt da última release macos-v*.
# 2. Confere o SHA-256; se diferir, nada é instalado.
# 3. Copia o app para /Applications (ou ~/Applications) e confere a assinatura.
# 4. Deixa o recado da primeira abertura (pula o assistente e prepara os modelos locais).
# 5. Abre o DroidNote.
#
# O app ainda não é notarizado pela Apple. Baixado pelo curl ele não recebe a marca de
# quarentena, então o macOS não pede "Abrir Mesmo Assim". O passo 2 só detecta download
# corrompido; não prova a autoria (o checksum vem da mesma release).
#
# Opções (variáveis de ambiente): DROIDNOTE_NO_LAUNCH=1, DROIDNOTE_LANGUAGE=pt, DROIDNOTE_AGENT=nome
set -euo pipefail

REPO=droidwerk/droidNote
DMG=DroidNote-universal.dmg
WORK=

step() { echo "  > $1"; }
fail() { echo; echo "DroidNote was not installed: $1" >&2; exit 1; }

cleanup() {
    [ -n "$WORK" ] || return 0
    hdiutil detach -quiet "$WORK/mnt" 2>/dev/null || true
    rm -rf "$WORK"
}

# Maior versão entre as releases publicadas com tag macos-vX.Y.Z.
latest_version() { # releases.json
    local i=0 tag
    while tag=$(plutil -extract "$i.tag_name" raw -o - "$1" 2>/dev/null); do
        if [[ $tag =~ ^macos-v[0-9]+\.[0-9]+\.[0-9]+$ ]] &&
            [ "$(plutil -extract "$i.prerelease" raw -o - "$1" 2>/dev/null)" != true ]; then
            echo "${tag#macos-v}"
        fi
        i=$((i + 1))
    done | sort -t. -k1,1n -k2,2n -k3,3n | tail -1
}

# Não encerrar sozinho: pode haver uma gravação em andamento.
ensure_closed() {
    if pgrep -f "DroidNote.app/Contents/MacOS/" >/dev/null; then
        fail "DroidNote is open. Quit it (menu bar icon > Quit) and run this again."
    fi
}

# Tudo dentro de main: com `curl | bash`, um download cortado não executa pela metade.
main() {
    local os major minor version base expected actual apps new old data language agent

    echo
    echo "DroidNote installer (macOS)"
    echo

    [ "$(uname -s)" = Darwin ] || fail "this script is for macOS. On Windows use install.ps1."
    os=$(sw_vers -productVersion)
    IFS=. read -r major minor _ <<<"$os.0"
    if [ "$major" -lt 14 ] || { [ "$major" -eq 14 ] && [ "$minor" -lt 2 ]; }; then
        fail "DroidNote needs macOS 14.2 or newer (this Mac has $os)."
    fi
    ensure_closed

    WORK=$(mktemp -d)
    trap cleanup EXIT

    # shortcut: só as 100 releases mais recentes; paginar se o Windows publicar 100 sem uma do Mac.
    curl -fsSL -H "User-Agent: DroidNote-install" -o "$WORK/releases.json" \
        "https://api.github.com/repos/$REPO/releases?per_page=100" ||
        fail "could not list the releases on GitHub."
    version=$(latest_version "$WORK/releases.json")
    [ -n "$version" ] || fail "no macOS release found at https://github.com/$REPO/releases."

    step "Downloading DroidNote $version"
    base="https://github.com/$REPO/releases/download/macos-v$version"
    curl -fL --retry 3 --progress-bar -o "$WORK/$DMG" "$base/$DMG" || fail "the download failed."
    curl -fsSL --retry 3 -o "$WORK/SHA256SUMS.txt" "$base/SHA256SUMS.txt" || fail "SHA256SUMS.txt is missing."

    step "Checking the SHA-256"
    expected=$(awk -v name="$DMG" '$2 == name || $2 == "*" name { print $1 }' "$WORK/SHA256SUMS.txt")
    actual=$(shasum -a 256 "$WORK/$DMG" | cut -d' ' -f1)
    [ -n "$expected" ] && [ "$expected" = "$actual" ] ||
        fail "the download does not match the published checksum. Nothing was installed."

    apps=/Applications
    if [ ! -w "$apps" ]; then
        apps="$HOME/Applications"
        mkdir -p "$apps"
    fi
    step "Installing into $apps"
    mkdir "$WORK/mnt"
    hdiutil attach -nobrowse -readonly -quiet -mountpoint "$WORK/mnt" "$WORK/$DMG" || fail "could not open the DMG."
    # Copia ao lado e só então troca: uma cópia interrompida não estraga o app atual.
    new="$apps/.DroidNote.app.new"
    rm -rf "$new"
    ditto "$WORK/mnt/DroidNote.app" "$new" || fail "could not copy the app to $apps."
    codesign --verify --deep --strict "$new" || { rm -rf "$new"; fail "the app's signature is broken."; }
    ensure_closed
    # O app atual só é apagado depois que o novo está no lugar.
    old="$apps/.DroidNote.app.old"
    rm -rf "$old"
    if [ -d "$apps/DroidNote.app" ]; then
        mv "$apps/DroidNote.app" "$old" || fail "could not replace $apps/DroidNote.app."
    fi
    if ! mv "$new" "$apps/DroidNote.app"; then
        [ ! -d "$old" ] || mv "$old" "$apps/DroidNote.app"
        fail "could not move the app into $apps."
    fi
    rm -rf "$old" || true

    step "Preparing the first start"
    data="$HOME/Library/Application Support/DroidNote"
    mkdir -p "$data"
    language=${DROIDNOTE_LANGUAGE:-$(defaults read -g AppleLocale 2>/dev/null || echo en)}
    language=$(printf '%s' "$language" | tr 'A-Z' 'a-z' | cut -c1-2 | tr -cd 'a-z')
    agent=$(printf '%s' "${DROIDNOTE_AGENT:-install.sh}" | tr -cd 'A-Za-z0-9._-' | cut -c1-60)
    printf '{"provider":"neste_pc","language":"%s","agent":"%s","version":"%s","created_at":"%s"}' \
        "$language" "$agent" "$version" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$data/unattended.json"

    echo
    echo "DroidNote installed."
    echo "  App:  $apps/DroidNote.app"
    echo "  Data: $data"
    echo
    echo "On first start DroidNote prepares the local models (a few GB)."
    echo "macOS asks for microphone and system audio permission when you first record."

    if [ "${DROIDNOTE_NO_LAUNCH:-}" != 1 ]; then
        step "Opening DroidNote"
        open "$apps/DroidNote.app"
    fi
}

main "$@"
