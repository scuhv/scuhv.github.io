# -*- coding: utf-8 -*-
"""
把 HTML 中的 <img src="原始图"> 改造成：
- src 指向 WebP 中档（宽度 <= 960）
- 增加 srcset / sizes / width / height / decoding="async"
- 增加 data-full（指向最大档，供点击放大）
- 对隐藏图集/非首屏图补 loading="lazy"

用法：
    .runtime\\python.exe tools/rewrite_html.py

改动前会把所有 HTML 备份到 tools/_html_backup/。
脚本幂等：已指向 assets/img/optimized/ 的图片会被跳过。
"""
import json
import re
import shutil
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
MAP_FILE = TOOLS / "image-map.json"
BACKUP = TOOLS / "_html_backup"

MAPPING = {}
LOWER_MAP = {}


def reload_mapping():
    """重新读取映射表：admin.py 生成新图后再调用 run() 时能拿到最新数据。"""
    global MAPPING, LOWER_MAP
    if MAP_FILE.exists():
        MAPPING = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    else:
        MAPPING = {}
    LOWER_MAP = {k.lower(): k for k in MAPPING}

IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
SRC_RE = re.compile(
    r"^(.*?)assets/(img|cert)/([^\"'?]+)(\?[^\"']*)?$", re.IGNORECASE
)
# 指向原始位图的 <a href>（「查看原图」链接），改成对应的大图 WebP
HREF_IMG_RE = re.compile(
    r'href="([^"]*assets/(?:img|cert)/[^"]*\.(?:jpg|jpeg|png))"', re.IGNORECASE
)
ATTR_NAME_RE = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)")


def parse_attrs(inner):
    attrs = []
    pos = 0
    n = len(inner)
    while pos < n:
        while pos < n and inner[pos].isspace():
            pos += 1
        if pos >= n:
            break
        m = ATTR_NAME_RE.match(inner, pos)
        if not m:
            pos += 1
            continue
        name = m.group(1)
        pos = m.end()
        save = pos
        while pos < n and inner[pos].isspace():
            pos += 1
        if pos < n and inner[pos] == "=":
            pos += 1
            while pos < n and inner[pos].isspace():
                pos += 1
            if pos < n and inner[pos] in "\"'":
                quote = inner[pos]
                pos += 1
                end = inner.find(quote, pos)
                if end == -1:
                    end = n
                value = inner[pos:end]
                pos = end + 1
            else:
                m2 = re.match(r"[^\s>]*", inner[pos:])
                value = m2.group(0)
                pos += len(value)
            attrs.append((name, value))
        else:
            pos = save
            attrs.append((name, None))
    return attrs


def render_attrs(attrs):
    out = []
    for name, value in attrs:
        if value is None:
            out.append(name)
        else:
            out.append(f'{name}="{value}"')
    return "<img " + " ".join(out) + ">"


def pick_sizes(rel, in_gallery):
    if rel.startswith("avatar"):
        return "160px"
    top = rel.split("/", 1)[0]
    if top == "gallery":
        return "(max-width: 720px) 280px, 360px"
    if top == "team":
        if rel.startswith("team/gallery/"):
            return "(max-width: 720px) calc(100vw - 48px), 480px"
        name = rel.rsplit("/", 1)[-1]
        if name.startswith("ba013c2e"):
            return "200px"
        return "160px"
    if top in ("hardware", "products", "opensource"):
        if in_gallery:
            return "(max-width: 720px) 92vw, 760px"
        return "(max-width: 720px) 92vw, 480px"
    if top == "logos":
        return "160px"
    return "(max-width: 720px) 92vw, 960px"


def transform_file(path, report):
    text = path.read_text(encoding="utf-8")
    rel_dir = path.parent.relative_to(ROOT).as_posix()
    is_profile = rel_dir.startswith("profile")

    gallery_ranges = []
    for m in re.finditer(r'<div class="hw-card__gallery"[^>]*>', text):
        end = text.find("</div>", m.end())
        if end != -1:
            gallery_ranges.append((m.start(), end))

    def in_gallery(pos):
        return any(s <= pos < e for s, e in gallery_ranges)

    first_gallery_pos = None
    if path.name == "index.html":
        gm = re.search(
            r"<img\b[^>]*assets/img/gallery/[^>]*>", text, re.IGNORECASE | re.DOTALL
        )
        if gm:
            first_gallery_pos = gm.start()

    changed = 0
    missed = []

    def repl_href(m):
        href = m.group(1)
        if "/optimized/" in href:
            return m.group(0)
        sm = SRC_RE.match(href)
        if not sm:
            return m.group(0)
        prefix = sm.group(1)
        key = f"{sm.group(2)}/{sm.group(3)}"
        if key not in MAPPING:
            key = LOWER_MAP.get(key.lower())
        if not key:
            return m.group(0)
        variants = MAPPING[key]["variants"]
        full_w = max(int(k) for k in variants)
        new_href = f"{prefix}assets/{variants[str(full_w)]['path']}"
        return f'href="{new_href}"'

    def repl(m):
        nonlocal changed
        tag = m.group(0)
        inner = tag[4:-1]
        if inner.endswith("/"):
            inner = inner[:-1]
        attrs = parse_attrs(inner)
        src = next((v for n, v in attrs if n.lower() == "src"), None)
        if not src:
            return tag
        if "/optimized/" in src:
            return tag
        if ".svg" in src.lower():
            return tag
        sm = SRC_RE.match(src)
        if not sm:
            return tag
        prefix = sm.group(1)
        inner = sm.group(3)  # 如 team/x.png
        key = f"{sm.group(2)}/{inner}"  # 如 img/team/x.png
        if key not in MAPPING:
            key = LOWER_MAP.get(key.lower())
        if not key:
            missed.append(f"{sm.group(2)}/{inner}")
            return tag

        variants = MAPPING[key]["variants"]
        widths = sorted(int(k) for k in variants)
        le960 = [w for w in widths if w <= 960]
        src_w = max(le960) if le960 else min(widths)
        full_w = max(widths)
        src_var = variants[str(src_w)]

        src_new = f"{prefix}assets/{src_var['path']}"
        srcset = ", ".join(
            f"{prefix}assets/{variants[str(w)]['path']} {w}w" for w in widths
        )
        sizes = pick_sizes(inner, in_gallery(m.start()))
        data_full = f"{prefix}assets/{variants[str(full_w)]['path']}"

        is_first_gallery = (
            path.name == "index.html" and first_gallery_pos == m.start()
        )
        is_pi_photo = (
            path.name == "team.html"
            and inner.startswith("team/")
            and inner.rsplit("/", 1)[-1].startswith("ba013c2e")
        )
        has_loading = any(n.lower() == "loading" for n, _ in attrs)
        orig_loading = next(
            (v for n, v in attrs if n.lower() == "loading"), None
        )

        new_attrs = []
        inserted = False
        for name, value in attrs:
            low = name.lower()
            if low == "src":
                new_attrs.extend(
                    [
                        ("src", src_new),
                        ("srcset", srcset),
                        ("sizes", sizes),
                        ("width", str(src_var["w"])),
                        ("height", str(src_var["h"])),
                        ("decoding", "async"),
                    ]
                )
                inserted = True
            elif low in (
                "srcset",
                "sizes",
                "width",
                "height",
                "decoding",
                "fetchpriority",
                "loading",
            ):
                continue
            else:
                new_attrs.append((name, value))

        if not inserted:
            new_attrs[0:0] = [
                ("src", src_new),
                ("srcset", srcset),
                ("sizes", sizes),
                ("width", str(src_var["w"])),
                ("height", str(src_var["h"])),
                ("decoding", "async"),
            ]

        if full_w != src_w:
            new_attrs.append(("data-full", data_full))

        if is_first_gallery or is_pi_photo:
            new_attrs.append(("loading", "eager"))
            new_attrs.append(("fetchpriority", "high"))
        elif has_loading:
            new_attrs.append(("loading", orig_loading))
        elif is_profile:
            pass
        else:
            new_attrs.append(("loading", "lazy"))

        changed += 1
        return render_attrs(new_attrs)

    new_text = IMG_TAG_RE.sub(repl, text)
    new_text = HREF_IMG_RE.sub(repl_href, new_text)
    if new_text != text:
        path.write_text(new_text, encoding="utf-8")
    report.append((path.relative_to(ROOT).as_posix(), changed, missed))


def _default_pages():
    """前台页面：根目录 HTML + profile/ 下的个人页。"""
    pages = sorted(ROOT.glob("*.html")) + sorted((ROOT / "profile").glob("*.html"))
    return [p for p in pages if BACKUP not in p.parents]


def run(paths=None, backup=True, quiet=False):
    """改造 HTML 图片标签。可被 admin.py 在生成静态页面后直接调用。"""
    reload_mapping()
    if backup:
        if BACKUP.exists():
            shutil.rmtree(BACKUP)
        BACKUP.mkdir(parents=True)

    if paths is None:
        paths = _default_pages()

    report = []
    for path in paths:
        path = Path(path)
        if not path.exists() or path.suffix.lower() != ".html":
            continue
        if BACKUP in path.parents:
            continue
        if backup:
            try:
                rel = path.relative_to(ROOT)
            except ValueError:
                rel = Path(path.name)
            bpath = BACKUP / rel
            bpath.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, bpath)
        transform_file(path, report)

    total = sum(r[1] for r in report)
    if not quiet:
        print(f"处理完成：{len(report)} 个 HTML，改造 {total} 个 <img>")
        for name, count, _missed in report:
            if count:
                print(f"  {name}: {count}")

        all_missed = [(n, m) for n, _c, ms in report for m in ms]
        if all_missed:
            print(f"未匹配 {len(all_missed)} 处（保持原样）：")
            for n, m in all_missed:
                print(f"  {n}: {m}")
    return report


def main():
    run()


if __name__ == "__main__":
    main()
