#!/usr/bin/env python3
"""Download the latin subsets of the two faces this page uses.

Self-hosting beats a <link> to Google Fonts here: judges may open this page from
a clone with no network, and a silent fallback to Times wrecks the typographic
argument the page is making.

Two details the first version got wrong and this one handles:
  * the stylesheet lives in web/fonts/, so `url()` must be a bare filename, not
    `fonts/...`, or it resolves to web/fonts/fonts/...;
  * Google serves JetBrains Mono as a variable font, so its three weight files
    were byte-identical. Dedupe by hash and declare one face over a range.
"""

from __future__ import annotations

import hashlib
import re
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "web" / "fonts"
OUT.mkdir(parents=True, exist_ok=True)

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

SOURCES = {
    "newsreader": (
        "https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght"
        "@0,6..72,300..800;1,6..72,300..800&display=swap"
    ),
    "jetbrains": (
        "https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@300..500"
        "&display=swap"
    ),
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=45) as response:
        return response.read()


def main() -> int:
    seen: dict[str, str] = {}
    faces: list[dict] = []

    for name, url in SOURCES.items():
        css = fetch(url).decode()
        # Latin only. latin-ext, greek, cyrillic and vietnamese add ~200KB of
        # glyphs this page never renders.
        blocks = re.findall(r"/\* latin \*/\s*@font-face\s*\{[^}]*\}", css)
        for block in blocks:
            src = re.search(r"url\((https://[^)]+)\)", block)
            if not src:
                continue
            data = fetch(src.group(1))
            digest = hashlib.md5(data).hexdigest()
            if digest not in seen:
                style = re.search(r"font-style:\s*(\w+)", block).group(1)
                suffix = "i" if style == "italic" else "n"
                filename = f"{name}-{suffix}.woff2"
                (OUT / filename).write_bytes(data)
                seen[digest] = filename
                print(f"{filename:<24} {len(data) // 1024:>4}KB  {style}")
            faces.append(
                {
                    "file": seen[digest],
                    "style": re.search(r"font-style:\s*(\w+)", block).group(1),
                    "weight": re.search(r"font-weight:\s*([\d\s]+)", block).group(1).strip(),
                    "range": re.search(r"unicode-range:\s*([^;]+);", block).group(1).strip(),
                }
            )

    # One @font-face per file, widening the weight axis when several weights
    # collapsed onto the same variable font.
    merged: dict[tuple[str, str], dict] = {}
    for face in faces:
        key = (face["file"], face["style"])
        if key in merged:
            weights = {merged[key]["weight"], face["weight"]}
            numbers = sorted(int(w) for w in weights)
            merged[key]["weight"] = f"{numbers[0]} {numbers[-1]}"
        else:
            merged[key] = dict(face)

    family = {"newsreader": "Newsreader", "jetbrains": "JetBrains Mono"}
    out = []
    for (filename, style), face in merged.items():
        name = family[filename.split("-")[0]]
        out.append(
            "@font-face {\n"
            f"  font-family: '{name}';\n"
            f"  font-style: {style};\n"
            f"  font-weight: {face['weight']};\n"
            "  font-display: swap;\n"
            f"  src: url({filename}) format('woff2');\n"
            f"  unicode-range: {face['range']};\n"
            "}"
        )
    (OUT / "fonts.css").write_text("\n\n".join(out) + "\n")
    print(f"\nwrote fonts.css with {len(out)} faces, {len(seen)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
