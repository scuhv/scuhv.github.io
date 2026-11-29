# -*- coding: utf-8 -*-
"""
生成只含静态网站的 dist/ 部署目录。

打包前自动修复「迁移信息后引用缺失」的三类问题：
1. 从相邻旧站目录（如 VCTI实验室3）补齐 HTML 引用了但本站缺失的图片；
2. 重新生成 WebP 多尺寸图与 image-map.json；
3. 把 HTML 里的原图引用改写成 WebP + srcset。

发布内容：根目录 *.html、.nojekyll、profile/、assets/{css,js,theses}、
assets/img 与 assets/cert 下的 WebP/SVG 等非原始位图。
不发布：原始 jpg/png、.runtime、_backup、templates、data、tools、后台脚本。

用法：
    .runtime\\python.exe tools/make_dist.py
    .runtime\\python.exe tools/make_dist.py --dry-run   # 只统计体积，不改动源文件
"""
import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

RAW_IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
FULL_COPY_DIRS = ("profile", "assets/css", "assets/js", "assets/theses", "assets/pdf")
ASSET_IMAGE_DIRS = ("assets/img", "assets/cert")

LINK_RE = re.compile(r'(?:src|href|data-full)="([^"]+)"')
SRCSET_RE = re.compile(r'srcset="([^"]+)"')
SKIP_PREFIXES = ("http:", "https:", "data:", "mailto:", "#", "//")


def _iter_html_refs():
    """列出源站 HTML 中所有指向站内资源的引用。"""
    refs = []
    pages = list(ROOT.glob("*.html")) + list((ROOT / "profile").glob("*.html"))
    for html in pages:
        text = html.read_text(encoding="utf-8")
        for m in LINK_RE.finditer(text):
            url = m.group(1)
            if url.startswith(SKIP_PREFIXES):
                continue
            refs.append((html, url.split("?")[0].split("#")[0]))
        for m in SRCSET_RE.finditer(text):
            for part in m.group(1).split(","):
                url = part.strip().split(" ")[0]
                if url and not url.startswith(SKIP_PREFIXES):
                    refs.append((html, url))
    return refs


def _sync_missing_images():
    """从相邻旧站目录补齐本站缺失的图片（只认 assets/ 下的同路径文件）。"""
    siblings = [
        p for p in ROOT.parent.iterdir()
        if p.is_dir() and p != ROOT and (p / "assets").is_dir()
    ]
    copied = []
    seen = set()
    for _html, url in _iter_html_refs():
        rel = url.lstrip("./")
        if not rel.startswith("assets/"):
            continue
        target = (ROOT / rel).resolve()
        if target in seen or target.exists():
            continue
        seen.add(target)
        for base in siblings:
            src = base / rel
            if src.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                copied.append(rel)
                break
    return copied


def _sync_state_hashes():
    """改写了 HTML 后同步后台状态哈希，避免下次生成误报「手动修改」。"""
    state_file = ROOT / "_backup" / ".state.json"
    if not state_file.is_file():
        return
    try:
        import hashlib
        import json

        state = json.loads(state_file.read_text(encoding="utf-8"))
        for name in state:
            path = ROOT / name
            if path.is_file():
                state[name] = hashlib.md5(
                    path.read_text(encoding="utf-8").encode("utf-8")
                ).hexdigest()
        state_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001
        pass


def prepare_sources():
    """打包前自动修复：补图 -> 生成 WebP -> 重写 HTML 引用。"""
    copied = _sync_missing_images()
    tools = str(Path(__file__).resolve().parent)
    if tools not in sys.path:
        sys.path.insert(0, tools)
    try:
        import optimize_images
        optimize_images.run(quiet=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[make_dist] WebP 优化跳过：{exc}")
    try:
        import rewrite_html
        rewrite_html.run(backup=False, quiet=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[make_dist] HTML 引用重写跳过：{exc}")
    _sync_state_hashes()
    return copied


def collect():
    files = []
    files.extend(ROOT.glob("*.html"))

    nojekyll = ROOT / ".nojekyll"
    if nojekyll.exists():
        files.append(nojekyll)

    for sub in FULL_COPY_DIRS:
        base = ROOT / sub
        if base.is_dir():
            files.extend(p for p in base.rglob("*") if p.is_file())

    for sub in ASSET_IMAGE_DIRS:
        base = ROOT / sub
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and p.suffix.lower() not in RAW_IMAGE_EXTS:
                    files.append(p)
    return files


def _check_html(html, label, missing):
    text = html.read_text(encoding="utf-8")
    for m in LINK_RE.finditer(text):
        url = m.group(1)
        if url.startswith(SKIP_PREFIXES):
            continue
        target = (html.parent / url.split("?")[0].split("#")[0]).resolve()
        if not target.exists():
            missing.append((label, url))
    for m in SRCSET_RE.finditer(text):
        for part in m.group(1).split(","):
            url = part.strip().split(" ")[0]
            if not url or url.startswith(SKIP_PREFIXES):
                continue
            target = (html.parent / url).resolve()
            if not target.exists():
                missing.append((label, url))


def verify_dist():
    missing = []
    for html in DIST.glob("*.html"):
        _check_html(html, html.name, missing)
    for html in (DIST / "profile").glob("*.html"):
        _check_html(html, "profile/" + html.name, missing)
    return missing


def build_dist():
    """生成 dist/ 并返回统计信息。可被 admin.py 的「打包发布」按钮调用。"""
    copied = prepare_sources()
    files = collect()

    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    for f in files:
        dest = DIST / f.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)

    # 兜底：HTML 里仍有原图引用时，把对应原图一并带上，避免 dist 出现坏链
    for _html, url in _iter_html_refs():
        rel = url.lstrip("./")
        if not rel.startswith("assets/"):
            continue
        src, dest = ROOT / rel, DIST / rel
        if src.is_file() and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            files.append(src)

    total = sum(f.stat().st_size for f in files)
    missing = verify_dist()
    return {
        "files": len(files),
        "bytes": total,
        "mb": total / 1024 / 1024,
        "missing": missing,
        "synced": copied,
        "path": str(DIST),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计体积，不生成")
    args = ap.parse_args()

    if args.dry_run:
        files = collect()
        total = sum(f.stat().st_size for f in files)
        print(f"部署文件 {len(files)} 个，合计 {total / 1024 / 1024:.1f} MB")
        return

    info = build_dist()
    print(f"部署文件 {info['files']} 个，合计 {info['mb']:.1f} MB")
    print(f"已生成：{info['path']}")
    if info["synced"]:
        print(f"已从旧站补齐 {len(info['synced'])} 个图片文件")
    if info["missing"]:
        print(f"警告：{len(info['missing'])} 个引用在 dist 中缺失：")
        for name, url in info["missing"][:30]:
            print(f"  {name}: {url}")
    else:
        print("校验通过：dist 中所有引用均存在")


if __name__ == "__main__":
    main()
