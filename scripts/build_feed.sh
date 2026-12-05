#!/usr/bin/env bash
set -euo pipefail

# Build and sign an OpenWrt / ImmortalWrt 25.12 apk v3 static feed.
#
# Usage:
#   scripts/build_feed.sh [--config sources.json] [--dist dist] [--sign-key path/to/key] [--ephemeral-key]
#
# Signing key precedence:
#   1. --sign-key <file>
#   2. APK_SIGN_KEY environment variable (PEM content, recommended for GitHub Actions)
#   3. --ephemeral-key (generates a temporary ECDSA P-256 keypair; for local dry-runs only!)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

CONFIG_PATH="${REPO_ROOT}/sources.json"
DIST_DIR="${REPO_ROOT}/dist"
SIGN_KEY_PATH=""
EPHEMERAL_KEY=0
ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:edge}"
SITE_URL="${SITE_URL:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config)
      CONFIG_PATH="$2"
      shift 2
      ;;
    --dist)
      DIST_DIR="$2"
      shift 2
      ;;
    --sign-key)
      SIGN_KEY_PATH="$2"
      shift 2
      ;;
    --ephemeral-key)
      EPHEMERAL_KEY=1
      shift
      ;;
    --site-url)
      SITE_URL="$2"
      shift 2
      ;;
    -h|--help)
      sed -n '3,13p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

CONFIG_PATH="$(cd "$(dirname "$CONFIG_PATH")" && pwd)/$(basename "$CONFIG_PATH")"
mkdir -p "$(dirname "$DIST_DIR")"
DIST_DIR="$(cd "$(dirname "$DIST_DIR")" && pwd)/$(basename "$DIST_DIR")"

for cmd in python3 openssl; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: Required command not found: $cmd" >&2
    exit 1
  fi
done

WORK_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

KEY_DIR="${WORK_DIR}/keys"
mkdir -p "$KEY_DIR"
chmod 700 "$KEY_DIR"
PRIV_KEY="${KEY_DIR}/signing.key"

KEY_NAME="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["feed"]["key_name"])' "$CONFIG_PATH")"
FEED_DESC="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["feed"]["description"])' "$CONFIG_PATH")"

if [[ -n "$SIGN_KEY_PATH" ]]; then
  if [[ ! -f "$SIGN_KEY_PATH" ]]; then
    echo "ERROR: Signing key file does not exist: $SIGN_KEY_PATH" >&2
    exit 1
  fi
  cp "$SIGN_KEY_PATH" "$PRIV_KEY"
elif [[ -n "${APK_SIGN_KEY:-}" ]]; then
  printf '%s\n' "$APK_SIGN_KEY" > "$PRIV_KEY"
elif [[ "$EPHEMERAL_KEY" -eq 1 ]]; then
  echo "WARNING: Generating ephemeral ECDSA P-256 keypair (local dry-run mode)."
  openssl ecparam -name prime256v1 -genkey -noout -out "$PRIV_KEY"
else
  echo "ERROR: No signing key provided. Set APK_SIGN_KEY secret, pass --sign-key <file>, or use --ephemeral-key for local testing." >&2
  exit 1
fi
chmod 600 "$PRIV_KEY"

# Validate key is a valid ECDSA P-256 (prime256v1) private key and derive its public PEM.
KEY_TEXT="$(openssl pkey -in "$PRIV_KEY" -text -noout 2>/dev/null || true)"
if ! printf '%s' "$KEY_TEXT" | grep -q "prime256v1"; then
  echo "ERROR: Signing key must be a valid ECDSA P-256 (prime256v1) PEM private key." >&2
  exit 1
fi

PUB_KEY="${KEY_DIR}/${KEY_NAME}"
openssl pkey -in "$PRIV_KEY" -pubout -out "$PUB_KEY"

# If keys/<key_name> is committed in the repository (and not in ephemeral mode), verify exact match.
REPO_PUB_KEY="${REPO_ROOT}/keys/${KEY_NAME}"
if [[ "$EPHEMERAL_KEY" -eq 0 && -f "$REPO_PUB_KEY" ]]; then
  if ! diff -u <(tr -d '\r' < "$REPO_PUB_KEY") <(tr -d '\r' < "$PUB_KEY") >/dev/null; then
    echo "ERROR: Derived public key from APK_SIGN_KEY does not match committed keys/${KEY_NAME}!" >&2
    exit 1
  fi
  echo "Verified derived public key matches keys/${KEY_NAME}."
fi

# Step 1: Fetch and verify all upstream release assets.
python3 "${SCRIPT_DIR}/fetch_packages.py" \
  --config "$CONFIG_PATH" \
  --work-dir "$WORK_DIR"

# Prepare clean staging output inside WORK_DIR; only replace DIST_DIR after everything passes.
STAGE_DIR="${WORK_DIR}/dist"
mkdir -p "$STAGE_DIR"
cp "$PUB_KEY" "${STAGE_DIR}/${KEY_NAME}"

# Write helper script executed in apk-tools 3.x environment (either native apk 3.x or alpine:edge container).
cat <<'PYEOF' > "${WORK_DIR}/index_and_verify.py"
#!/usr/bin/env python3
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile


def run(cmd: list[str], cwd: pathlib.Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def parse_apk_info(apk_path: pathlib.Path) -> dict[str, str]:
    dump = run(["apk", "adbdump", str(apk_path)])
    in_info = False
    info: dict[str, str] = {}
    for line in dump.splitlines():
        if line == "info:":
            in_info = True
            continue
        if in_info:
            if not line.startswith("  "):
                break
            if line.startswith("    "):
                continue
            stripped = line.strip()
            if ":" in stripped:
                key, val = stripped.split(":", 1)
                val = val.strip()
                if val and val != "|":
                    info[key.strip()] = val
    for required in ("name", "version", "arch"):
        if not info.get(required):
            raise RuntimeError(f"Missing ADB field {required!r} in {apk_path}")
    return info


def main() -> int:
    work_dir = pathlib.Path(sys.argv[1])
    stage_dir = pathlib.Path(sys.argv[2])
    priv_key = pathlib.Path(sys.argv[3])
    pub_key = pathlib.Path(sys.argv[4])
    feed_desc = sys.argv[5]

    apk_ver = run(["apk", "--version"]).strip().splitlines()[0]
    print(f"Using {apk_ver}")
    if not apk_ver.startswith("apk-tools 3."):
        raise RuntimeError(f"Expected apk-tools 3.x, got: {apk_ver}")

    fetched = json.loads((work_dir / "fetched.json").read_text(encoding="utf-8"))
    indexed_report = {
        "feed": fetched["feed"],
        "apk_tools_version": apk_ver,
        "architectures": {},
    }

    for arch, arch_data in fetched["architectures"].items():
        allowed_arches = set(arch_data["allowed_apk_arches"])
        arch_out = stage_dir / arch
        arch_out.mkdir(parents=True, exist_ok=True)

        packages = []
        seen_names: set[str] = set()
        apk_filenames: list[str] = []

        print(f"=== Inspecting & normalizing packages for {arch} ===")
        for item in arch_data["items"]:
            raw_path = work_dir / item["raw_file"]
            info = parse_apk_info(raw_path)

            pkg_name = info["name"]
            pkg_ver = info["version"]
            pkg_arch = info["arch"]
            expected_pkg = item["expected_package"]

            if pkg_name != expected_pkg:
                raise RuntimeError(
                    f"Package name mismatch for {raw_path.name}: "
                    f"expected {expected_pkg!r}, found {pkg_name!r}"
                )
            if pkg_arch not in allowed_arches:
                raise RuntimeError(
                    f"Package {pkg_name}-{pkg_ver} has disallowed arch {pkg_arch!r} "
                    f"(allowed: {sorted(allowed_arches)})"
                )
            if pkg_name in seen_names:
                raise RuntimeError(f"Duplicate package {pkg_name!r} in {arch}")
            seen_names.add(pkg_name)

            canonical_name = f"{pkg_name}-{pkg_ver}.apk"
            dest_apk = arch_out / canonical_name
            shutil.copy2(raw_path, dest_apk)
            apk_filenames.append(canonical_name)

            # Recompute sha256 on staged file to be 100% certain
            sha256_hex = hashlib.sha256(dest_apk.read_bytes()).hexdigest()
            print(f"  * {pkg_name} {pkg_ver} [{pkg_arch}] -> {canonical_name}")

            packages.append(
                {
                    "name": pkg_name,
                    "version": pkg_ver,
                    "arch": pkg_arch,
                    "filename": canonical_name,
                    "size": dest_apk.stat().st_size,
                    "sha256": sha256_hex,
                    "description": info.get("description", ""),
                    "license": info.get("license", ""),
                    "upstream": item["upstream"],
                }
            )

        if not apk_filenames:
            raise RuntimeError(f"No .apk files staged for {arch}")

        apk_filenames.sort()
        packages.sort(key=lambda p: p["name"])

        print(f"=== Building & signing {arch}/packages.adb ===")
        mkndx_out = run(
            [
                "apk",
                "mkndx",
                "--allow-untrusted",
                "--description",
                f"{feed_desc} ({arch})",
                "--sign-key",
                str(priv_key),
                "--output",
                "packages.adb",
                *apk_filenames,
            ],
            cwd=arch_out,
        )
        print(mkndx_out.strip())

        adb_path = arch_out / "packages.adb"
        if not adb_path.exists() or adb_path.stat().st_size == 0:
            raise RuntimeError(f"Generated {adb_path} is missing or empty")

        # Self-verify signature, index completeness, and package fetch resolution with NO --allow-untrusted!
        print(f"=== Verifying signed {arch}/packages.adb with apk-tools 3.x ===")
        with tempfile.TemporaryDirectory() as verify_root:
            vroot = pathlib.Path(verify_root)
            keys_dir = vroot / "etc" / "apk" / "keys"
            keys_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pub_key, keys_dir / pub_key.name)
            dl_dir = vroot / "dl"
            dl_dir.mkdir(parents=True, exist_ok=True)

            run(["apk", "--root", str(vroot), "--arch", arch, "add", "--initdb", "--no-network"])
            (vroot / "etc" / "apk" / "repositories").write_text(f"{adb_path}\n", encoding="utf-8")

            # Strict signature verification (NO --allow-untrusted!)
            update_out = run(["apk", "--root", str(vroot), "--arch", arch, "update"])
            print(update_out.strip())

            avail_out = run(["apk", "--root", str(vroot), "--arch", arch, "list", "--available"])
            avail_lines = [ln.strip() for ln in avail_out.splitlines() if ln.strip()]
            print("Available packages in verified index:")
            for ln in avail_lines:
                print(f"  - {ln}")

            expected_specs = {f"{p['name']}-{p['version']}" for p in packages}
            found_specs = {ln.split()[0] for ln in avail_lines}
            if expected_specs != found_specs:
                raise RuntimeError(
                    f"Index verification mismatch for {arch}!\n"
                    f"Expected: {sorted(expected_specs)}\nFound:    {sorted(found_specs)}"
                )

            # Verify every single package can be fetched & integrity-checked by apk from the index
            run(
                [
                    "apk",
                    "--root",
                    str(vroot),
                    "--arch",
                    arch,
                    "fetch",
                    "--output",
                    str(dl_dir),
                    *[p["name"] for p in packages],
                ]
            )
            fetched_files = sorted(p.name for p in dl_dir.glob("*.apk"))
            if fetched_files != apk_filenames:
                raise RuntimeError(
                    f"apk fetch file verification mismatch!\n"
                    f"Expected: {apk_filenames}\nFetched:  {fetched_files}"
                )
            print(f"Verified signature and all {len(packages)} packages for {arch} successfully.")

        indexed_report["architectures"][arch] = {
            "index_file": f"{arch}/packages.adb",
            "index_size": adb_path.stat().st_size,
            "index_sha256": hashlib.sha256(adb_path.read_bytes()).hexdigest(),
            "packages": packages,
        }

    (work_dir / "indexed.json").write_text(
        json.dumps(indexed_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PYEOF

# Step 2: Run indexing & strict apk v3 verification using native apk 3.x or alpine:edge container.
USE_NATIVE_APK=0
if command -v apk >/dev/null 2>&1; then
  if apk --version 2>/dev/null | grep -q '^apk-tools 3\.'; then
    USE_NATIVE_APK=1
  fi
fi

if [[ "$USE_NATIVE_APK" -eq 1 ]]; then
  python3 "${WORK_DIR}/index_and_verify.py" "$WORK_DIR" "$STAGE_DIR" "$PRIV_KEY" "$PUB_KEY" "$FEED_DESC"
else
  if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: Neither native apk-tools 3.x nor docker is available." >&2
    exit 1
  fi
  echo "Host lacks apk-tools 3.x; running apk mkndx & verification in Docker (${ALPINE_IMAGE})..."
  docker run --rm \
    -v "${WORK_DIR}:/work" \
    -e "KEY_NAME=${KEY_NAME}" \
    -e "FEED_DESC=${FEED_DESC}" \
    -e "HOST_UID=$(id -u)" \
    -e "HOST_GID=$(id -g)" \
    "$ALPINE_IMAGE" \
    sh -eu -c '
      trap '\''chown -R "${HOST_UID}:${HOST_GID}" /work/dist /work/indexed.json 2>/dev/null || true'\'' EXIT
      apk add --no-cache python3 >/dev/null
      python3 /work/index_and_verify.py /work /work/dist /work/keys/signing.key "/work/keys/${KEY_NAME}" "${FEED_DESC}"
    '
fi

APK_TOOLS_VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["apk_tools_version"])' "${WORK_DIR}/indexed.json")"

# Step 3: Generate manifest.json, index.html, and .nojekyll
python3 "${SCRIPT_DIR}/generate_site.py" \
  --indexed "${WORK_DIR}/indexed.json" \
  --dist-dir "$STAGE_DIR" \
  --apk-version "$APK_TOOLS_VERSION" \
  --site-url "$SITE_URL"

# Step 4: Atomically publish staged output to DIST_DIR (never leave partial dist on failure)
rm -rf "$DIST_DIR"
mkdir -p "$DIST_DIR"
cp -R "${STAGE_DIR}/." "$DIST_DIR/"

echo "=== Build complete: ${DIST_DIR} ==="
ls -lh "$DIST_DIR"
