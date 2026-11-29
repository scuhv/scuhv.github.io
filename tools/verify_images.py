# -*- coding: utf-8 -*-
"""校验 HTML 中图片引用是否都能找到文件，以及是否还有残留原图引用。

用法：
    .runtime\\python.exe tools/verify_images.py
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
ATTR_RE = re.compile(r'(src|data-full)="([^"]+)"')
SRCSET_RE = re.compile(r'srcset="([^"]+)"')
SRC_ONLY_RE = re.compile(r'src="([^"]+)"')


def html_files():
    files = list(ROOT.glob("*.html")) + list((ROOT / "profile").glob("*.html"))
    return sorted(files)


def main():
    missing = []
    still_orig = []
    total_refs = 0

    for path in html_files():
        text = path.read_text(encoding="utf-8")
        for m in IMG_TAG_RE.finditer(text):
            tag = m.group(0)
            for am in ATTR_RE.finditer(tag):
                attr, url = am.group(1), am.group(2)
                if url.startswith("data:"):
                    continue
                total_refs += 1
                target = (path.parent / url.split("?")[0]).resolve()
                if not target.exists():
                    missing.append((path.relative_to(ROOT).as_posix(), attr, url))

            sm = SRCSET_RE.search(tag)
            if sm:
                for part in sm.group(1).split(","):
                    url = part.strip().split(" ")[0]
                    if not url:
                        continue
                    total_refs += 1
                    target = (path.parent / url).resolve()
                    if not target.exists():
                        missing.append(
                            (path.relative_to(ROOT).as_posix(), "srcset", url)
                        )

            srcm = SRC_ONLY_RE.search(tag)
            if srcm:
                src = srcm.group(1)
                if "optimized" not in src and not src.lower().endswith(".svg"):
                    still_orig.append((path.relative_to(ROOT).as_posix(), src))

    print(f"引用总数（src + data-full + srcset）: {total_refs}")
    print(f"缺失文件: {len(missing)}")
    for item in missing[:50]:
        print("  MISSING", item)
    print(f"仍引用原图（非 svg / 非 optimized）: {len(still_orig)}")
    for item in still_orig[:50]:
        print("  ORIG", item)


if __name__ == "__main__":
    main()
