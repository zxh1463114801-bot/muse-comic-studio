import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .settings import DATA
from .layout import page_rectangles

Image.MAX_IMAGE_PIXELS = 40_000_000


def job_dir(job_id: str) -> Path:
    if not job_id.isalnum() or len(job_id) != 16:
        raise ValueError("任务编号不合法")
    path = DATA / "jobs" / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def image_url(job_id: str, path: Path) -> str:
    return f"/assets/{job_id}/{path.resolve().relative_to(job_dir(job_id).resolve()).as_posix()}"


def resolve_asset(job_id: str, name: str) -> Path:
    root = job_dir(job_id).resolve()
    path = Path(name)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    if root not in path.parents:
        raise ValueError("文件必须属于当前任务")
    return path


def font(size=28):
    candidates = [Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/simhei.ttf")]
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default()


def wrapped(draw, text, x, y, width, face, fill, max_lines=None):
    line = ""
    lines = []
    for char in text:
        if char == "\n" or draw.textlength(line + char, font=face) > width:
            lines.append(line)
            line = "" if char == "\n" else char
        else:
            line += char
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-2] + "…"
    height = getattr(face, "size", 24) + 10
    for index, content in enumerate(lines):
        draw.text((x, y + index * height), content, font=face, fill=fill)
    return y + len(lines) * height


def normalize_image(source: Path, target: Path):
    with Image.open(source) as image:
        if image.format not in ("PNG", "JPEG", "WEBP", "GIF"):
            raise ValueError("只支持 PNG、JPEG、WebP 或 GIF 图片")
        image.load()
        if image.width < 64 or image.height < 64:
            raise ValueError("图片尺寸过小")
        target.parent.mkdir(parents=True, exist_ok=True)
        ImageOps.exif_transpose(image).convert("RGB").save(target, "PNG")


def demo_panel(job_id: str, panel: dict) -> Path:
    output = job_dir(job_id) / "images" / f"{panel['id']}-demo.png"
    output.parent.mkdir(exist_ok=True)
    image = Image.new("RGB", (768, 1024))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 768, 1024), fill="#152a30")
    draw.rectangle((28, 28, 740, 996), outline="#46656b", width=3)
    draw.text((62, 70), "演示画格 · 非 AI 生成", font=font(34), fill="#e5c88b")
    draw.text((62, 140), panel["id"] + " / " + panel["shot"], font=font(24), fill="#8fbabb")
    wrapped(draw, panel["description"], 62, 250, 640, font(32), "#e9efeb", 12)
    wrapped(draw, "配置模型和 Muse 后，此处显示真实漫画图片。", 62, 820, 640, font(24), "#8fbabb", 3)
    image.save(output)
    return output


def lettering(panel: dict) -> str:
    """All authored text, including silence. Descriptions are never reader text."""
    labels = (("dialogue", "对白"), ("inner_monologue", "内心"),
              ("narration", "旁白"), ("sfx", "拟声"))
    return "\n".join(f"{label}：{panel[key]}" for key, label in labels if panel.get(key))


def comic_pages(job: dict) -> list[dict]:
    panels = job["panels"]
    ready = {p["id"]: p for p in panels
             if p["status"] in ("approved", "demo") and p.get("image_path")}
    if not panels or len(ready) != len(panels):
        raise ValueError("请先完成所有画格和审核，再导出")
    pages = job.get("pages") or [
        {"number": offset // 4 + 1, "layout": "legacy", "panel_ids": [p["id"] for p in panels[offset:offset + 4]]}
        for offset in range(0, len(panels), 4)
    ]
    ids = [pid for page in pages for pid in page["panel_ids"]]
    if len(ids) != len(set(ids)) or set(ids) != set(ready):
        raise ValueError("页面归属遗漏或重复画格，请重新编排分镜")
    if len({page["number"] for page in pages}) != len(pages):
        raise ValueError("页面编号重复")
    return sorted(pages, key=lambda page: page["number"])


def composition(job: dict) -> list[dict]:
    """Shared local/TT geometry. Lettering sheets are explicit, never fake bubbles."""
    panels = {p["id"]: p for p in job["panels"]}
    specs = []
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    face = font(26)
    for page in comic_pages(job):
        members = [panels[pid] for pid in page["panel_ids"]]
        strip = page["layout"] == "W01"
        width, height = (800, 100 + len(members) * 1100) if strip else (1600, 2200)
        rects = page_rectangles(page["layout"], len(members), job.get("reading_direction", "ltr"))
        frames, pictures = [], []
        for panel, (x, y, w, h) in zip(members, rects):
            box = (40 + x * (width - 80) + 8, 100 + y * (height - 160) + 8,
                   w * (width - 80) - 16, h * (height - 160) - 16)
            frames.append(box)
            with Image.open(resolve_asset(job["id"], panel["image_path"])) as image:
                iw, ih = ImageOps.exif_transpose(image).size
            scale = min(box[2] / iw, box[3] / ih)
            fw, fh = max(1, round(iw * scale)), max(1, round(ih * scale))
            pictures.append({"panel_id": panel["id"], "box":
                             (round(box[0] + (box[2] - fw) / 2), round(box[1] + (box[3] - fh) / 2), fw, fh)})
        name = f"P{page['number']:03} · {page['layout']} · {job.get('reading_direction', 'ltr')}"
        specs.append({"name": name, "width": width, "height": height,
                      "pictures": pictures, "frames": frames, "lines": []})
        # Always separate text from image composition: no face/prop occlusion,
        # no truncation, and every source character survives line wrapping.
        lines = []
        for panel in members:
            text = lettering(panel)
            if not text:
                continue
            lines.append(panel["id"])
            for paragraph in text.split("\n"):
                line = ""
                for char in paragraph:
                    if line and measure.textlength(line + char, font=face) > 1460:
                        lines.append(line)
                        line = ""
                    line += char
                lines.append(line)
            lines.append("")
        for start in range(0, len(lines), 55):
            specs.append({"name": name + f" · 文字制作页 {start // 55 + 1}（非气泡定位）",
                          "width": 1600, "height": 2200, "pictures": [], "frames": [],
                          "lines": lines[start:start + 55]})
    if sum(s["width"] * s["height"] for s in specs) > 120_000_000:
        raise ValueError("本次导出超过内存预算，请缩小作品范围后导出")
    return specs


def export_pages(job: dict) -> list[dict]:
    specs = composition(job)
    directory = job_dir(job["id"]) / "exports"
    directory.mkdir(exist_ok=True)
    panels = {p["id"]: p for p in job["panels"]}
    pages = []
    for index, spec in enumerate(specs, 1):
        canvas = Image.new("RGB", (spec["width"], spec["height"]), "#f8f4eb")
        draw = ImageDraw.Draw(canvas)
        wrapped(draw, spec["name"], 40, 24, spec["width"] - 80, font(24), "#212c30")
        for picture in spec["pictures"]:
            panel = panels[picture["panel_id"]]
            x, y, width, height = picture["box"]
            with Image.open(resolve_asset(job["id"], panel["image_path"])) as source:
                fitted = ImageOps.exif_transpose(source).convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
                if job.get("medium") == "bw":
                    fitted = fitted.convert("L").convert("RGB")
                canvas.paste(fitted, (x, y))
        for x, y, width, height in spec["frames"]:
            draw.rectangle((round(x), round(y), round(x + width), round(y + height)), outline="#263d42", width=3)
        for line_index, line in enumerate(spec["lines"]):
            draw.text((60, 110 + line_index * 36), line, font=font(26), fill="#283b40")
        path = directory / f"page-{index:03}.png"
        canvas.save(path)
        canvas.close()
        pages.append(path)
    pdf = directory / "comic.pdf"
    opened = [Image.open(path) for path in pages]
    try:
        opened[0].save(pdf, save_all=True, append_images=opened[1:], resolution=150)
    finally:
        for image in opened:
            image.close()
    archive = directory / "comic.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for page in pages:
            bundle.write(page, page.name)
        bundle.write(pdf, pdf.name)
    return [{"name": path.name, "url": image_url(job["id"], path)} for path in [pdf, archive, *pages]]
