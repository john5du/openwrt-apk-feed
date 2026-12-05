#!/usr/bin/env python3
"""Generate manifest.json and index.html for the published OpenWrt 25.12 APK feed."""

from __future__ import annotations

import argparse
import datetime
import html
import json
import pathlib
from typing import Any


def format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KiB"
    return f"{num_bytes / (1024 * 1024):.2f} MiB"


def render_html(manifest: dict[str, Any]) -> str:
    feed = manifest["feed"]
    feed_name = html.escape(feed.get("name", "customfeed"))
    feed_desc = html.escape(feed.get("description", "Custom OpenWrt 25.12 APK Feed"))
    key_name = html.escape(feed.get("key_name", "customfeed.pem"))
    updated_at = html.escape(manifest["generated_at"])
    apk_version = html.escape(manifest.get("apk_tools_version", "apk-tools 3.x"))
    site_url = manifest.get("site_url", "").rstrip("/")
    display_base = html.escape(site_url if site_url else "https://<owner>.github.io/<repo>")

    arch_sections: list[str] = []
    total_pkgs = 0
    for arch, arch_data in manifest["architectures"].items():
        arch_esc = html.escape(arch)
        pkgs = arch_data["packages"]
        total_pkgs += len(pkgs)
        rows: list[str] = []
        for pkg in pkgs:
            name = html.escape(pkg["name"])
            version = html.escape(pkg["version"])
            pkg_arch = html.escape(pkg["arch"])
            filename = html.escape(pkg["filename"])
            size_str = html.escape(format_size(pkg["size"]))
            sha_short = html.escape(pkg["sha256"][:16])
            sha_full = html.escape(pkg["sha256"])
            up = pkg["upstream"]
            repo = html.escape(up["repo"])
            tag = html.escape(up["tag"])
            rel_url = html.escape(up["release_url"])
            pub_date = html.escape((up.get("published_at") or "")[:10])
            rows.append(
                f"""<tr>
  <td><a href="{arch_esc}/{filename}"><code>{name}</code></a></td>
  <td><code>{version}</code></td>
  <td><span class="badge">{pkg_arch}</span></td>
  <td><a href="{rel_url}" target="_blank" rel="noopener">{repo}@{tag}</a></td>
  <td>{pub_date}</td>
  <td class="num">{size_str}</td>
  <td><code title="{sha_full}">{sha_short}…</code></td>
</tr>"""
            )

        arch_sections.append(
            f"""<section class="card">
  <div class="section-head">
    <h2>Architecture: <code>{arch_esc}</code> ({len(pkgs)} packages)</h2>
    <a class="pill" href="{arch_esc}/packages.adb">Download <code>{arch_esc}/packages.adb</code></a>
  </div>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>Package</th>
          <th>Version</th>
          <th>Arch</th>
          <th>Upstream Release</th>
          <th>Published</th>
          <th class="num">Size</th>
          <th>SHA-256</th>
        </tr>
      </thead>
      <tbody>
        {"".join(rows)}
      </tbody>
    </table>
  </div>
</section>"""
        )

    first_arch = html.escape(next(iter(manifest["architectures"].keys()), "x86_64"))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{feed_desc}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f6f8fa;
      --card: #ffffff;
      --text: #1f2328;
      --muted: #656d76;
      --border: #d0d7de;
      --accent: #0969da;
      --code-bg: #eff1f3;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0d1117;
        --card: #161b22;
        --text: #e6edf3;
        --muted: #8b949e;
        --border: #30363d;
        --accent: #58a6ff;
        --code-bg: #21262d;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    main {{ max-width: 1120px; margin: 0 auto; padding: 2rem 1rem 4rem; }}
    h1 {{ margin: 0 0 .5rem; font-size: 1.75rem; }}
    h2 {{ margin: 0; font-size: 1.15rem; }}
    p.meta {{ margin: 0 0 1.5rem; color: var(--muted); font-size: .95rem; }}
    .links {{ display: flex; flex-wrap: wrap; gap: .6rem; margin-bottom: 1.5rem; }}
    .pill {{
      display: inline-block;
      padding: .35rem .75rem;
      border: 1px solid var(--border);
      border-radius: 999px;
      background: var(--card);
      color: var(--accent);
      text-decoration: none;
      font-size: .88rem;
    }}
    .pill:hover {{ border-color: var(--accent); }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 1.1rem 1.25rem;
      margin-bottom: 1.25rem;
    }}
    .section-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: .75rem;
      margin-bottom: .9rem;
    }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: .9rem; }}
    th, td {{ padding: .55rem .65rem; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }}
    th {{ color: var(--muted); font-weight: 600; }}
    td.num, th.num {{ text-align: right; }}
    code {{
      background: var(--code-bg);
      padding: .12rem .35rem;
      border-radius: 5px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: .86em;
    }}
    pre {{
      margin: .75rem 0 0;
      padding: .9rem 1rem;
      border-radius: 8px;
      background: var(--code-bg);
      overflow-x: auto;
      font-size: .86rem;
    }}
    pre code {{ background: none; padding: 0; }}
    .badge {{
      display: inline-block;
      padding: .1rem .45rem;
      border-radius: 999px;
      border: 1px solid var(--border);
      font-size: .8rem;
      color: var(--muted);
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <main>
    <h1>{feed_desc}</h1>
    <p class="meta">
      Updated: <code>{updated_at}</code> · Total packages: <strong>{total_pkgs}</strong> · Built with <code>{apk_version}</code>
    </p>
    <div class="links">
      <a class="pill" href="{key_name}">Public Key (<code>{key_name}</code>)</a>
      <a class="pill" href="manifest.json">JSON Manifest (<code>manifest.json</code>)</a>
      <a class="pill" href="{first_arch}/packages.adb">Index (<code>{first_arch}/packages.adb</code>)</a>
    </div>

    <section class="card">
      <h2>Quick Setup (ImmortalWrt / OpenWrt 25.12 <code>apk</code>)</h2>
      <pre><code># 1. 下载并安装 ECDSA P-256 公钥
wget -O /etc/apk/keys/{key_name} {display_base}/{key_name}

# 2. 添加带 @{feed_name} 标签的软件源（避免被官方高版本号包覆盖）
echo "@{feed_name} {display_base}/{first_arch}/packages.adb" &gt; /etc/apk/repositories.d/customfeeds.list

# 3. 刷新索引并按需安装包
apk update
apk add mwan3@{feed_name} luci-app-mwan3@{feed_name}</code></pre>
    </section>

    {"".join(arch_sections)}
  </main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate manifest.json and index.html.")
    parser.add_argument("--indexed", required=True, type=pathlib.Path, help="Path to indexed.json")
    parser.add_argument("--dist-dir", required=True, type=pathlib.Path, help="Output dist directory")
    parser.add_argument("--apk-version", default="apk-tools 3.x", help="apk-tools version string")
    parser.add_argument("--site-url", default="", help="Optional published Pages URL")
    args = parser.parse_args()

    indexed = json.loads(args.indexed.read_text(encoding="utf-8"))
    generated_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest = {
        "schema_version": 1,
        "generated_at": generated_at,
        "apk_tools_version": args.apk_version,
        "site_url": args.site_url,
        "feed": indexed["feed"],
        "architectures": indexed["architectures"],
    }

    (args.dist_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (args.dist_dir / "index.html").write_text(render_html(manifest), encoding="utf-8")
    (args.dist_dir / ".nojekyll").write_text("", encoding="utf-8")
    print(f"Generated {args.dist_dir / 'manifest.json'} and {args.dist_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
