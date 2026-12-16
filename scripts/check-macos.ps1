# Aviso antes da release: testa se <Ref> entra na branch macos sem conflito e lista os
# arquivos que <Ref> mudou e que têm versão própria no Mac (podem precisar da mesma mudança).
# Trabalha numa worktree temporária: não mexe na sua pasta de trabalho nem envia nada.
# Uso: powershell -File scripts/check-macos.ps1 [-Ref HEAD]
param([string]$Ref = 'HEAD')

$sha = git rev-parse --verify --quiet ($Ref + '^{commit}')
if ($LASTEXITCODE -ne 0) { Write-Host "Ref não encontrada: $Ref"; exit 2 }

git fetch --quiet origin macos
if ($LASTEXITCODE -ne 0) { Write-Host "Falha ao buscar origin/macos."; exit 2 }

$tmp = Join-Path $env:TEMP ('droidnote-check-macos-' + [guid]::NewGuid().ToString('N'))
git worktree add --quiet --detach $tmp origin/macos
if ($LASTEXITCODE -ne 0) { Write-Host "Falha ao criar a worktree temporária."; exit 2 }

try {
    git -C $tmp -c user.name=check -c user.email=check@localhost merge --quiet --no-commit --no-ff $sha *> $null
    $conflicts = @(git -C $tmp diff --name-only --diff-filter=U)

    $base = git merge-base $sha origin/macos
    # Versão própria no Mac = o que a macos mudou desde a base comum.
    $macFiles = @(git diff --name-only $base origin/macos)
    $touched = @(git diff --name-only $base $sha | Where-Object { $macFiles -contains $_ })

    Write-Host "Merge de $Ref ($($sha.Substring(0, 8))) na origin/macos:"
    if ($conflicts.Count) {
        Write-Host "  CONFLITO em $($conflicts.Count) arquivo(s):"
        $conflicts | ForEach-Object { Write-Host "    $_" }
    } else {
        Write-Host "  sem conflito."
    }
    if ($touched.Count) {
        Write-Host "Atenção: $Ref mudou arquivos que têm versão própria no Mac; a versão do Mac pode precisar da mesma mudança:"
        $touched | ForEach-Object { Write-Host "    $_" }
    }
} finally {
    git worktree remove --force $tmp
    if (Test-Path -LiteralPath $tmp) { Remove-Item -Recurse -Force -LiteralPath $tmp }
    git worktree prune
}

if ($conflicts.Count) { exit 1 }
exit 0
