#!/usr/bin/env python3
"""Fetch upstream OpenWrt .apk assets from GitHub Releases according to sources.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any

GITHUB_API = "https://api.github.com"
USER_AGENT = "openwrt-apk-feed-builder/1.0"
MAX_RETRIES = 4


class FetchError(RuntimeError):
    """Raised when any upstream release or asset cannot be fetched or verified."""


def build_headers(accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def request_with_retry(url: str, accept: str = "application/vnd.github+json") -> bytes:
    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers=build_headers(accept))
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                wait = 2**attempt
                print(
                    f"  [retry {attempt}/{MAX_RETRIES}] HTTP {exc.code} for {url}, sleeping {wait}s...",
                    file=sys.stderr,
                )
                time.sleep(wait)
                last_err = exc
                continue
            raise FetchError(f"GitHub API HTTP {exc.code} for {url}: {body}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < MAX_RETRIES:
                wait = 2**attempt
                print(
                    f"  [retry {attempt}/{MAX_RETRIES}] Network error for {url}: {exc}, sleeping {wait}s...",
                    file=sys.stderr,
                )
                time.sleep(wait)
                last_err = exc
                continue
            raise FetchError(f"Network error for {url}: {exc}") from exc
    raise FetchError(f"Exhausted retries for {url}: {last_err}")


def fetch_json(url: str) -> Any:
    raw = request_with_retry(url)
    return json.loads(raw.decode("utf-8"))


def download_file(url: str, dest: pathlib.Path, expected_size: int | None, expected_digest: str | None) -> tuple[int, str]:
    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers=build_headers(accept="application/octet-stream"))
        try:
            hasher = hashlib.sha256()
            total = 0
            tmp_dest = dest.with_suffix(dest.suffix + ".part")
            with urllib.request.urlopen(req, timeout=60) as resp, tmp_dest.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    total += len(chunk)
            if total <= 0:
                tmp_dest.unlink(missing_ok=True)
                raise FetchError(f"Downloaded empty file from {url}")
            if expected_size is not None and total != expected_size:
                tmp_dest.unlink(missing_ok=True)
                raise FetchError(
                    f"Size mismatch for {url}: expected {expected_size} bytes, got {total} bytes"
                )
            digest_hex = hasher.hexdigest()
            if expected_digest and expected_digest.startswith("sha256:"):
                want_hex = expected_digest.split(":", 1)[1].lower()
                if digest_hex != want_hex:
                    tmp_dest.unlink(missing_ok=True)
                    raise FetchError(
                        f"SHA-256 mismatch for {url}: expected {want_hex}, got {digest_hex}"
                    )
            tmp_dest.replace(dest)
            return total, digest_hex
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
            if attempt < MAX_RETRIES:
                wait = 2**attempt
                print(
                    f"  [retry {attempt}/{MAX_RETRIES}] Download error for {url}: {exc}, sleeping {wait}s...",
                    file=sys.stderr,
                )
                time.sleep(wait)
                last_err = exc
                continue
            raise FetchError(f"Failed to download {url}: {exc}") from exc
    raise FetchError(f"Exhausted download retries for {url}: {last_err}")


def select_release(source: dict[str, Any]) -> dict[str, Any]:
    repo = source["repo"]
    pinned_tag = source.get("tag")
    include_prerelease = bool(source.get("include_prerelease", False))
    tag_pattern = source.get("tag_pattern")
    tag_re = re.compile(tag_pattern) if tag_pattern else None

    if pinned_tag:
        rel = fetch_json(f"{GITHUB_API}/repos/{repo}/releases/tags/{pinned_tag}")
        if rel.get("draft"):
            raise FetchError(f"Pinned release {repo}@{pinned_tag} is a draft")
        return rel

    releases = fetch_json(f"{GITHUB_API}/repos/{repo}/releases?per_page=20")
    if not isinstance(releases, list) or not releases:
        raise FetchError(f"No releases found for {repo}")

    for rel in releases:
        if rel.get("draft"):
            continue
        if rel.get("prerelease") and not include_prerelease:
            continue
        tag_name = rel.get("tag_name", "")
        if tag_re and not tag_re.search(tag_name):
            continue
        return rel

    raise FetchError(
        f"No matching release found for {repo} "
        f"(include_prerelease={include_prerelease}, tag_pattern={tag_pattern!r})"
    )


def extract_apk_from_archive(
    archive_path: pathlib.Path,
    extract_pattern: str,
    dest_dir: pathlib.Path,
) -> tuple[pathlib.Path, str, int, str]:
    member_re = re.compile(extract_pattern)
    matched: list[tuple[str, bytes]] = []

    name_lower = archive_path.name.lower()
    if name_lower.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = pathlib.PurePosixPath(info.filename).name
                if member_re.search(info.filename) or member_re.search(base):
                    matched.append((base, zf.read(info.filename)))
    elif any(name_lower.endswith(ext) for ext in (".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar")):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = pathlib.PurePosixPath(member.name).name
                if member_re.search(member.name) or member_re.search(base):
                    fh = tf.extractfile(member)
                    if fh is None:
                        continue
                    matched.append((base, fh.read()))
    else:
        raise FetchError(f"Unsupported archive format for extract_pattern: {archive_path.name}")

    if len(matched) != 1:
        names = [m[0] for m in matched]
        raise FetchError(
            f"Archive {archive_path.name}: extract_pattern {extract_pattern!r} matched {len(matched)} "
            f"entries (expected exactly 1): {names}"
        )

    base_name, data = matched[0]
    if not data:
        raise FetchError(f"Extracted empty member {base_name} from {archive_path.name}")
    out_path = dest_dir / base_name
    out_path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    return out_path, base_name, len(data), digest


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch upstream .apk assets from GitHub Releases.")
    parser.add_argument("--config", required=True, type=pathlib.Path, help="Path to sources.json")
    parser.add_argument("--work-dir", required=True, type=pathlib.Path, help="Working directory for raw downloads")
    args = parser.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8"))
    architectures = config.get("architectures", {})
    if not architectures:
        raise FetchError("No architectures configured in sources.json")

    raw_root = args.work_dir / "raw"
    if raw_root.exists():
        shutil.rmtree(raw_root)
    raw_root.mkdir(parents=True, exist_ok=True)

    fetched_report: dict[str, Any] = {
        "feed": config.get("feed", {}),
        "architectures": {},
    }

    for arch, arch_cfg in architectures.items():
        sources = arch_cfg.get("sources", [])
        if not sources:
            raise FetchError(f"Architecture {arch!r} has no sources configured")

        arch_dir = raw_root / arch
        arch_dir.mkdir(parents=True, exist_ok=True)
        seen_packages: set[str] = set()
        arch_items: list[dict[str, Any]] = []

        print(f"=== Fetching architecture: {arch} ===")
        for source in sources:
            source_id = source["id"]
            repo = source["repo"]
            release = select_release(source)
            tag_name = release["tag_name"]
            release_url = release.get("html_url", f"https://github.com/{repo}/releases/tag/{tag_name}")
            published_at = release.get("published_at") or release.get("created_at") or ""
            assets = release.get("assets", [])

            print(f"[{source_id}] {repo} @ {tag_name} ({len(assets)} release assets)")
            if not assets:
                raise FetchError(f"Release {repo}@{tag_name} contains no assets")

            for rule in source.get("assets", []):
                expected_pkg = rule["package"]
                if expected_pkg in seen_packages:
                    raise FetchError(f"Duplicate package rule {expected_pkg!r} in arch {arch!r}")
                seen_packages.add(expected_pkg)

                pattern = rule["pattern"]
                asset_re = re.compile(pattern)
                matches = [a for a in assets if asset_re.search(a.get("name", ""))]
                if len(matches) != 1:
                    available = [a.get("name", "") for a in assets]
                    raise FetchError(
                        f"[{source_id}] Rule for {expected_pkg!r} (pattern={pattern!r}) matched "
                        f"{len(matches)} assets in {repo}@{tag_name} (expected 1).\n"
                        f"Matched: {[m.get('name') for m in matches]}\n"
                        f"Available assets: {available}"
                    )

                asset = matches[0]
                asset_name = asset["name"]
                download_url = asset["browser_download_url"]
                expected_size = asset.get("size")
                expected_digest = asset.get("digest")

                extract_pattern = rule.get("extract_pattern")
                if extract_pattern:
                    with tempfile.TemporaryDirectory() as td:
                        archive_path = pathlib.Path(td) / asset_name
                        download_file(download_url, archive_path, expected_size, expected_digest)
                        apk_path, extracted_name, apk_size, apk_sha256 = extract_apk_from_archive(
                            archive_path, extract_pattern, arch_dir
                        )
                        source_asset_desc = f"{asset_name}!{extracted_name}"
                else:
                    if not asset_name.endswith(".apk"):
                        raise FetchError(
                            f"[{source_id}] Matched non-.apk asset {asset_name!r} without extract_pattern"
                        )
                    apk_path = arch_dir / f"{expected_pkg}__{asset_name}"
                    apk_size, apk_sha256 = download_file(
                        download_url, apk_path, expected_size, expected_digest
                    )
                    source_asset_desc = asset_name

                print(f"  + {expected_pkg}: {source_asset_desc} ({apk_size} bytes, sha256={apk_sha256[:12]}...)")
                arch_items.append(
                    {
                        "source_id": source_id,
                        "expected_package": expected_pkg,
                        "raw_file": str(apk_path.relative_to(args.work_dir)),
                        "size": apk_size,
                        "sha256": apk_sha256,
                        "upstream": {
                            "repo": repo,
                            "tag": tag_name,
                            "prerelease": bool(release.get("prerelease", False)),
                            "published_at": published_at,
                            "release_url": release_url,
                            "asset_name": source_asset_desc,
                            "download_url": download_url,
                        },
                    }
                )

        if not arch_items:
            raise FetchError(f"No packages fetched for architecture {arch!r}")

        fetched_report["architectures"][arch] = {
            "allowed_apk_arches": arch_cfg.get("allowed_apk_arches", [arch, "noarch"]),
            "items": arch_items,
        }

    out_manifest = args.work_dir / "fetched.json"
    out_manifest.write_text(json.dumps(fetched_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Fetched metadata written to {out_manifest}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except FetchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
