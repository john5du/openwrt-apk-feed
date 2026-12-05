# AGENTS.md

Instructions for AI coding agents maintaining or extending this repository.

## Project Overview

This repository builds and deploys a signed **OpenWrt / ImmortalWrt 25.12** custom `apk` v3 package feed via GitHub Actions and GitHub Pages (`https://john5du.github.io/openwrt-apk-feed/`).

- **Target platform**: ImmortalWrt / OpenWrt 25.12 (`x86/64`; accepts `x86_64` and `noarch` `.apk` packages).
- **Package format**: **apk v3** (`packages.adb`, built with `apk-tools 3.x` via `apk mkndx`), **NOT** opkg (`Packages.gz`) and **NOT** apk v2 (`APKINDEX.tar.gz`).
- **Signing**: ECDSA P-256 (`prime256v1`). Private key is injected only through GitHub Actions secret `APK_SIGN_KEY`; matching public key is committed at `keys/customfeed.pem` and published to the Pages root as `customfeed.pem`.

## Repository Map

| Path | Responsibility |
| --- | --- |
| `sources.json` | Declarative registry of target architectures, upstream GitHub repos, release filters, and regex asset rules. |
| `scripts/fetch_packages.py` | Queries GitHub Releases API (with retries & optional `GITHUB_TOKEN`), enforces exact 1-to-1 asset matching, verifies byte size & SHA-256 digest, and optionally extracts `.apk` from archives. |
| `scripts/build_feed.sh` | Orchestrates key validation/public-key cross-check, fetching, ADB metadata inspection & filename normalization, `apk mkndx` signing, strict client verification, and atomic staging to `dist/`. |
| `scripts/generate_site.py` | Produces `dist/manifest.json`, `dist/index.html`, and `dist/.nojekyll`. |
| `keys/customfeed.pem` | Committed ECDSA P-256 public key verified against the key derived from `APK_SIGN_KEY` on every non-ephemeral build. |
| `.github/workflows/build-feed.yml` | Scheduled (daily UTC 20:17), manual (`workflow_dispatch`), and `push`-triggered build + `actions/deploy-pages@v4` deployment. |

## Core Engineering Invariants (Do Not Break)

1. **Probe upstream before editing `sources.json`**: Never guess GitHub repository names, release tag conventions, or asset filenames. Always query the GitHub Releases API and inspect real `.apk` ADB headers (`apk adbdump`) first.
2. **Always normalize `.apk` filenames to `<name>-<version>.apk`**: Upstream GitHub Release asset filenames frequently differ from internal ADB `info.name` / `info.version` (e.g., `_openwrt-25.12_x86_64`, `_all`, missing `-r1`, or `~` sanitized to `.`). `apk` on the router resolves download URLs as `<name>-<version>.apk`, so `build_feed.sh` must always inspect ADB metadata and rename files accordingly.
3. **Strict `apk-tools 3.x` and real signature self-verification**: Keep the `apk-tools 3.` version assertion and post-index verification (`apk update` + `apk list --available` + `apk fetch` **without** `--allow-untrusted`). Uses native `apk` if `apk-tools 3.x` is present, otherwise `docker run --rm alpine:edge`.
4. **Fail-closed deployment**: Any single upstream failure (missing release, ambiguous asset regex, size/SHA-256 mismatch, disallowed arch, package name mismatch, or signature check failure) must exit non-zero in the `build` job so the `deploy` job never overwrites the live GitHub Pages site with a partial index.
5. **Private key hygiene**: Never commit `*.key` or private PEM files. Keep `.gitignore` blocking private keys and keep `keys/customfeed.pem` cross-checked against `APK_SIGN_KEY`.
6. **Linux Docker cleanup ownership**: In `scripts/build_feed.sh`, keep the container `EXIT` trap (`chown -R "${HOST_UID}:${HOST_GID}" /work/dist /work/indexed.json`) so non-root GitHub Linux runners (`ubuntu-latest`) never hit `Permission denied` when cleaning `$WORK_DIR`.
7. **Zero external Python dependencies**: Keep `scripts/fetch_packages.py` and `scripts/generate_site.py` Python 3 stdlib-only so they run cleanly on both macOS and `ubuntu-latest` without virtualenvs or `pip install`.

## `sources.json` Schema Quick Reference

Each entry under `architectures.<arch>.sources[]`:

- `id` (string, required): Human-readable source identifier.
- `repo` (string, required): Upstream GitHub `owner/repo`.
- `include_prerelease` (bool, default `false`): Whether to allow pre-releases.
- `tag` (string, optional): Pin to an exact release tag.
- `tag_pattern` (regex string, optional): Filter releases by tag regex.
- `assets[]`:
  - `package` (string, required): Expected internal ADB `info.name` (strictly validated).
  - `pattern` (regex string, required): Must match **exactly 1** asset in the selected release.
  - `extract_pattern` (regex string, optional): If the matched asset is `.zip`/`.tar.*`, extracts the single matching `.apk` member inside it.

## Verification Commands

Run these after modifying `sources.json`, scripts, or workflow files:

```bash
# Shell syntax check
bash -n scripts/build_feed.sh

# Full end-to-end dry run (real GitHub API fetch + alpine:edge apk mkndx + strict verification)
./scripts/build_feed.sh --ephemeral-key

# Workflow YAML syntax check
ruby -ryaml -e 'YAML.load_file(".github/workflows/build-feed.yml")'
```

## Notes on Upstream Quirks

- `luci-app-rtp2httpd` (`3.17.x`) and `luci-i18n-rtp2httpd-zh-cn` (`3.17.x`) have lower version numbers than ImmortalWrt 25.12 official LuCI packages (`26.xxx`). Router documentation intentionally recommends `@customfeed` repo tagging so `apk upgrade` tracks upstream `3.x` releases without being overwritten by official `26.xxx`.
- `dl12345/mwan3` and `dl12345/luci-app-mwan3` are separate repositories (`luci-app-mwan3` uses version `26.999.x`).
- `bandix-plus` OpenWrt `.apk` releases are published in `timsaya/openwrt-bandix-plus` (core) and `timsaya/luci-app-bandix-plus` (LuCI + i18n), not `timsaya/bandix-plus` (which publishes raw Linux tarballs).
