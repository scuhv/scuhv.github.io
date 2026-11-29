# -*- coding: utf-8 -*-
"""
批量生成 WebP 多尺寸图片，并输出映射表 tools/image-map.json。

扫描目录：assets/img 与 assets/cert（后者是专利证书等上传图片）。
用法（任选其一）：
    .runtime\\python.exe tools/optimize_images.py
    D:\\Anaconda3\\python.exe tools/optimize_images.py

规则：
- 只处理 png/jpg/jpeg（svg/gif/webp 保持原样）。
- 每张图按 480 / 960 / 1920 三档缩放，且不超过原图宽度；原图宽度不足某档时跳过该档。
- 输出到 assets/<img|cert>/optimized/<原相对目录>/<原名>-<宽度>.webp。
- 原图保留不删除，便于查看原始画质。
- 增量模式：已生成且未过期的图片直接复用，只有新图/改动过的图才重新转换。
"""
from pathlib import Path
import json

try:
    from PIL import Image, ImageOps

    PIL_AVAILABLE = True
except ImportError:  # pragma: no cover
    Image = ImageOps = None
    PIL_AVAILABLE = False

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
MAP_FILE = Path(__file__).resolve().parent / "image-map.json"
SCAN_DIRS = (ASSETS / "img", ASSETS / "cert")

TARGET_WIDTHS = (480, 960, 1920)
QUALITY = 82
FULL_QUALITY = 85
EXTENSIONS = {".png", ".jpg", ".jpeg"}


def _load_old():
    if MAP_FILE.exists():
        try:
            return json.loads(MAP_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _cached_valid(src, entry):
    """缓存条目可用：所有输出文件都存在，且不早于源文件的修改时间。"""
    variants = entry.get("variants") or {}
    if not variants:
        return False
    try:
        mtime = src.stat().st_mtime
        for var in variants.values():
            out = ASSETS / var["path"]
            if not out.exists() or out.stat().st_mtime < mtime:
                return False
    except OSError:
        return False
    return True


def _iter_sources():
    for base in SCAN_DIRS:
        if not base.is_dir():
            continue
        for src in sorted(base.rglob("*")):
            if not src.is_file() or src.suffix.lower() not in EXTENSIONS:
                continue
            if "optimized" in src.parts:
                continue
            yield src


def run(force=False, quiet=False):
    """生成/更新 WebP，返回映射字典。可被 admin.py 直接调用。"""
    if not PIL_AVAILABLE:
        raise RuntimeError("当前 Python 没有安装 Pillow，无法生成 WebP")

    old = _load_old()
    mapping = {}
    skipped = []

    for src in _iter_sources():
        key = src.relative_to(ASSETS).as_posix()  # img/team/x.png

        if not force:
            cached = old.get(key)
            if cached and _cached_valid(src, cached):
                mapping[key] = cached
                continue

        try:
            with Image.open(src) as im:
                im.load()
                oriented = ImageOps.exif_transpose(im)
                width, height = oriented.size
                has_alpha = oriented.mode in ("RGBA", "LA") or (
                    oriented.mode == "P" and "transparency" in oriented.info
                )
                base = oriented.convert("RGBA" if has_alpha else "RGB")

                # img/team/x.png -> assets/img/optimized/team/x-<宽度>.webp
                rel = src.relative_to(ASSETS).with_suffix("")
                parts = rel.parts
                top = parts[0]
                rest = Path(*parts[1:]) if len(parts) > 1 else Path(rel.name)
                out_dir = ASSETS / top / "optimized" / rest.parent
                out_dir.mkdir(parents=True, exist_ok=True)

                widths = sorted({w for w in TARGET_WIDTHS if w < width} | {width})
                variants = {}
                for tw in widths:
                    if tw == width:
                        resized = base
                    else:
                        th = max(1, round(height * tw / width))
                        resized = base.resize((tw, th), Image.Resampling.LANCZOS)

                    out_path = out_dir / f"{rest.name}-{tw}.webp"
                    quality = FULL_QUALITY if tw >= 1920 else QUALITY
                    resized.save(out_path, "WEBP", quality=quality, method=6)
                    variants[str(tw)] = {
                        "path": out_path.relative_to(ASSETS).as_posix(),
                        "w": resized.size[0],
                        "h": resized.size[1],
                        "bytes": out_path.stat().st_size,
                    }

                mapping[key] = {
                    "orig_w": width,
                    "orig_h": height,
                    "bytes_orig": src.stat().st_size,
                    "variants": variants,
                }
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{src}: {exc}")

    # 保留「源图已不存在、但 WebP 仍存在」的旧条目：
    # 部署包可能不含原图，后台重新生成页面时仍需要这些映射，否则会退回原图引用
    for key, entry in old.items():
        if key in mapping:
            continue
        variants = entry.get("variants") or {}
        if variants and all((ASSETS / v["path"]).exists() for v in variants.values()):
            mapping[key] = entry

    MAP_FILE.parent.mkdir(parents=True, exist_ok=True)
    MAP_FILE.write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if not quiet:
        total_orig = sum(v["bytes_orig"] for v in mapping.values())
        total_new = sum(
            var["bytes"] for v in mapping.values() for var in v["variants"].values()
        )
        variant_count = sum(len(v["variants"]) for v in mapping.values())
        print(f"完成：{len(mapping)} 张原图 -> {variant_count} 个 WebP 文件")
        print(
            f"原图合计 {total_orig / 1024 / 1024:.1f} MB，"
            f"WebP 合计 {total_new / 1024 / 1024:.1f} MB"
        )
        print(f"映射表：{MAP_FILE}")
        if skipped:
            print(f"跳过 {len(skipped)} 张：")
            for item in skipped:
                print("  -", item)

    return mapping


def main():
    run()


if __name__ == "__main__":
    main()
