# Releasing

DroidNote ships continuously: **every push to `main` becomes a release** that users receive through the in-app update notice. This page says how the numbers work and what happens between the push and the download.

## Version numbers

[Semantic Versioning](https://semver.org): `MAJOR.MINOR.PATCH`, tagged `vX.Y.Z`.

| Part | When | How to trigger |
| --- | --- | --- |
| **patch** | Fixes, small adjustments, text, dependency updates | Default for any push |
| **minor** | A new feature or a visible change in behaviour | `[release minor]` in the merge commit message, or *Run workflow → minor* |
| **major** | Data format or settings that older versions cannot read, dropped platforms | `[release major]` in the merge commit message, or *Run workflow → major* |

A push that only touches Markdown files, `docs/`, `LICENSE` or the issue templates does not release (the workflow's `paths-ignore`), and `[skip release]` in the commit message skips it for anything else. The automated version commit carries `[skip ci]` so it does not trigger itself.

The version lives in eight files that must agree (`tauri.conf.json` is the source of truth); `installer/bump_version.py` updates all of them and fails if any copy is missing.

## What the workflow does

[`.github/workflows/release.yml`](../.github/workflows/release.yml), two jobs:

1. **build** (Windows runner, read-only): checks out the current `main`, runs the backend tests, computes the next version, builds the NSIS installer and the bootstrap `DroidNote-Setup.exe`, uploads both as an artifact.
2. **release** (Linux runner, the only job with write permission): re-applies the same version bump on the same commit, rolls the changelog, commits `release: DroidNote X.Y.Z [skip ci]`, tags `vX.Y.Z`, pushes, and publishes the GitHub release with the two installers and the notes from the changelog.

Runs are serialised (`concurrency: release-main`), so two quick pushes produce two releases in order, each on top of the previous version commit.

## Changelog

[`CHANGELOG.md`](../CHANGELOG.md) follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Write entries under **Unreleased** as part of the change itself, in the user's words (what they can see or do now), grouped as *Added / Changed / Fixed / Removed / Security*.

At release time `scripts/release_changelog.py` renames **Unreleased** to the new version with the date, opens an empty Unreleased section, fixes the compare links and hands the section to `gh release create --notes-file`. The workflow warns when Unreleased is empty and publishes the release with a placeholder note. Preview what the next release will say with:

```bash
python scripts/release_changelog.py --check
```

## Checklist for a release-worthy merge

- [ ] `cd backend && python -m pytest -q` and `cd desktop && npx tsc --noEmit` pass locally.
- [ ] `CHANGELOG.md` has the entries under Unreleased.
- [ ] Texts exist in all seven language catalogs.
- [ ] `desktop/src/shared/lib/whatsNew.ts` has the exact key `X.Y.Z` of the version this merge produces. A list of ids shows the "what's new" popup; an empty list `[]` means no popup, on purpose. A minor or a major also gets the `X.Y` key. Every id has its `whatsNew.items.*` text in the seven catalogs. Without the key the release build stops at "Testes do frontend".
- [ ] If settings or the database schema changed: the migration runs on an existing `%APPDATA%\DroidNote\droidnote.db` and the old app can still be uninstalled cleanly.
- [ ] If the local model catalog changed: the model ids exist on the Ollama registry and `OLLAMA_DOWNLOAD_GB` has their sizes.
- [ ] Decide the bump: patch by default, `[release minor]` for features.

## Pre-releases

For a build that testers should try before everyone gets it, run the workflow manually and publish the release as a pre-release (`gh release edit vX.Y.Z --prerelease`). The in-app update check ignores pre-releases, so only people who download from the releases page receive them. Promote it by clearing the flag; no rebuild is needed.

## macOS sync

The macOS port lives on the `macos` branch; its own build is `release-macos.yml` (on that branch only). Three pieces keep it close to `main`:

- **Robot** ([`sync-macos.yml`](../.github/workflows/sync-macos.yml)). After every successful *Release* run on `main` (a push run is skipped when its commit message has `[skip release]`; a manual Release run always counts), or *Run workflow*, it merges `main` into `macos` as `merge: DroidNote vX.Y.Z into macos`, pushes, and starts `release-macos.yml` by dispatch, which builds the DMG and a **draft** release `macos-vX.Y.Z`. Nothing to merge: it stops. A conflict, or a merge that changes files under `.github/workflows/` (the `GITHUB_TOKEN` cannot push those), pushes nothing: it opens an issue (or comments on the open one) with the file list and the run link, and the job fails. Set the repository variable `MACOS_SYNC_ASSIGNEE` to a login to have new issues assigned.
- **Early warning on `ci/*`** ([`macos-check.yml`](../.github/workflows/macos-check.yml)). A push to a `ci/*` branch, or *Run workflow* with a ref, trial-merges that commit into `macos` (conflicts go to the run summary) and runs the macOS test job on Apple Silicon and Intel with the merge applied. Read-only, no secrets, nothing pushed.
- **Local check** (`scripts/check-macos.ps1`). Before merging to `main`:

  ```powershell
  powershell -File scripts/check-macos.ps1            # current HEAD
  powershell -File scripts/check-macos.ps1 -Ref main
  ```

  It trial-merges the ref into `origin/macos` in a temporary worktree (your checkout is not touched), lists conflicts, and lists the files the ref changed that also have a Mac-specific version, since the Mac copy may need the same change. Exit code 1 means conflict.

**One-time manual merge.** The first merge after these files land on `main` brings new workflow files into `macos`, so the robot opens the "manual merge needed" issue. Merge by hand once (`git checkout macos && git merge --no-ff main`, resolve, push); later merges run on their own until a change under `.github/workflows/` comes again. The same manual merge resolves any conflict issue.

**Publishing stays manual.** The robot only produces a draft. Someone installs the DMG on a real Mac and tests it before publishing the draft with `--latest=false`, so `releases/latest` stays on the Windows installer.

## Hotfix

A hotfix is an ordinary push to `main` with a `fix:` commit. There are no release branches; the previous release is always the parent of the next one.

## Signing

Installers are not Authenticode-signed yet; Windows shows the SmartScreen warning on first run. Signing is on the [roadmap](ROADMAP.md) and will not change this flow beyond one extra step in the build job.

## macOS (branch `macos`)

The macOS port lives on the `macos` branch and releases on its own, through [`release-macos.yml`](../.github/workflows/release-macos.yml). The `main` flow above is unchanged.

| Push to `macos` | What happens |
| --- | --- |
| any commit | backend and app tests on Apple Silicon and Intel runners; no DMG is built |
| head commit message contains `[release]` | the same, plus the universal DMG (workflow artifact for 7 days) and a **draft** release `macos-vX.Y.Z` with `DroidNote-universal.dmg` and `SHA256SUMS.txt` |

Nothing is public until a person publishes the draft:

1. Download the DMG from the draft (Releases page, write access needed).
2. Install it and test on your own Mac: permissions, microphone and system audio recording.
3. Approved: publish that same draft. Always pass `--latest=false`, or the Windows download breaks (in the web page, untick *Set as the latest release*):

   ```bash
   gh release edit macos-vX.Y.Z --draft=false --latest=false --repo droidwerk/droidNote
   ```

4. Rejected: delete the draft before building the next candidate (`gh release delete macos-vX.Y.Z --repo droidwerk/droidNote`).

- The version is the one in the code, or one patch above the last `macos-v*` tag, whichever is higher. It is stamped at build time and never committed, so merging `main` into `macos` does not conflict on version files.
- macOS releases are published with `--latest=false`: `releases/latest` stays on the Windows installer. The Mac app and `install.sh` look for the `macos-v*` tags instead.
- A merge from `main` whose head commit carries `[skip ci]` does not run the workflow; push a commit on top.
- The app is ad-hoc signed. Developer ID signing and notarization are supported by `installer/build-macos.sh` but not wired into the workflow.

Before the first macOS release:

- **Token.** The `GITHUB_TOKEN` cannot create a release for a commit whose workflow files differ from the ones on `main`. Either create the repository secret `MACOS_RELEASE_TOKEN` (fine-grained token, Contents and Workflows write), or add an identical `release-macos.yml` to `main` (it stays inert there) and keep `.github/workflows/` equal in both branches.
- **Protect the branch.** `install.sh` and the agent guide are served straight from `macos`: add a ruleset that blocks force-push and deletion and requires pull requests, and protect the `macos-v*` tags.
- Do not quote the release tag in square brackets in a commit message unless you want a draft release.
