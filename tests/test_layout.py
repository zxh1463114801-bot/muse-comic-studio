import asyncio
import copy
import json
import zipfile

import httpx
import pytest
from PIL import Image

from studio import automanga, images
from studio.layout import page_rectangles
from studio.settings import Settings


@pytest.fixture
def comic(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "DATA", tmp_path)
    job = {"id": "a" * 16, "title": "几何验证", "mode": "demo", "medium": "color",
           "reading_direction": "rtl", "scenes": [], "panels": []}
    for index, color in enumerate(("#ff0000", "#00ff00", "#0000ff")):
        path = images.job_dir(job["id"]) / f"p{index}.png"
        Image.new("RGB", (120, 120), color).save(path)
        job["panels"].append({"id": f"p{index}", "scene_id": "s1", "status": "approved",
                              "image_path": str(path), "description": "不得进入排版的描述", "shot": "全景",
                              "prompt": "fixed prompt", "dialogue": ""})
    job["pages"] = [{"number": 7, "layout": "L03", "panel_ids": ["p0", "p1", "p2"]}]
    return job


def test_page_geometry_and_export_pixels_pdf_zip(comic):
    files = images.export_pages(comic)
    assert files[0]["name"] == "comic.pdf"
    root = images.job_dir(comic["id"]) / "exports"
    assert (root / "comic.pdf").read_bytes().startswith(b"%PDF")
    with zipfile.ZipFile(root / "comic.zip") as bundle:
        assert set(bundle.namelist()) == {"comic.pdf", "page-001.png"}
    spec = images.composition(comic)[0]
    assert spec["name"].startswith("P007 · L03 · rtl")
    assert spec["pictures"][0]["box"][0] > spec["pictures"][1]["box"][0]
    with Image.open(root / "page-001.png") as image:
        for picture, color in zip(spec["pictures"], ((255, 0, 0), (0, 255, 0), (0, 0, 255))):
            x, y, w, h = picture["box"]
            assert image.getpixel((x + w // 2, y + h // 2)) == color


def test_silence_never_becomes_description_and_text_is_complete(comic):
    assert images.lettering(comic["panels"][0]) == ""
    assert len(images.composition(comic)) == 1
    panel = comic["panels"][0]
    panel.update(dialogue="首" + "长对白" * 2000 + "末", inner_monologue="内心终点", narration="旁白终点", sfx="拟声终点")
    specs = images.composition(comic)
    text = "".join(line for spec in specs for line in spec["lines"])
    assert panel["dialogue"] in text
    for key in ("inner_monologue", "narration", "sfx"):
        assert panel[key] in text
    assert "不得进入排版的描述" not in text
    assert len(specs) > 2
    assert all(len(spec["lines"]) <= 55 for spec in specs)


def test_webtoon_legacy_and_page_membership(comic):
    comic["pages"][0]["layout"] = "W01"
    comic["medium"] = "webtoon"
    spec = images.composition(comic)[0]
    assert spec["width"] == 800 and spec["height"] > 3000
    assert [p["box"][1] for p in spec["pictures"]] == sorted(p["box"][1] for p in spec["pictures"])
    del comic["pages"]
    assert len(images.comic_pages(comic)) == 1
    comic["pages"] = [{"number": 1, "layout": "L02", "panel_ids": ["p0", "p0"]}]
    with pytest.raises(ValueError, match="遗漏或重复"):
        images.composition(comic)


def test_layout_mirrors_and_no_overlap():
    for layout in ("L02", "L03", "L10", "L14", "W01"):
        left = page_rectangles(layout, 7, "ltr")
        right = page_rectangles(layout, 7, "rtl")
        assert len(left) == 7
        for (x, y, w, h), mirrored in zip(left, right):
            assert mirrored == pytest.approx((1 - x - w, y, w, h))
            assert 0 <= x <= 1 and 0 <= y <= 1 and x + w <= 1.00001 and y + h <= 1.00001
        for index, (x, y, w, h) in enumerate(left):
            for xx, yy, ww, hh in left[index + 1:]:
                assert min(x + w, xx + ww) - max(x, xx) <= 1e-9 or min(y + h, yy + hh) - max(y, yy) <= 1e-9


def test_tt_exact_custom_geometry_preserves_manual_and_is_idempotent(comic, monkeypatch):
    comic["automanga_project_id"] = "tt"
    comic["panels"][0]["inner_monologue"] = "想法"
    legacy = [{"id": p["id"], "scene": p["description"], "prompt": {"turbo": p["prompt"]}}
              for p in comic["panels"]]
    project = {"panels": [{"id": "manual", "scene": "人工保留"}, *legacy],
               "composerPages": [{"id": "manual-page"}]}
    payloads, deleted = [], []
    class MemoryStore:
        def update(self, job_id, **values):
            comic.update(values)
    monkeypatch.setattr(automanga, "store", MemoryStore())
    sequence = 0
    def handler(request):
        nonlocal sequence
        route = request.url.path
        data = json.loads(request.content) if request.content and "json" in request.headers.get("content-type", "") else None
        if request.method == "GET":
            return httpx.Response(200, json={"project": copy.deepcopy(project)})
        if request.method == "PUT":
            project["panels"] = data["panels"]
            assert project["panels"][0]["id"] == "manual"
            return httpx.Response(200, json={"success": True})
        if "/assets/upload/" in route:
            return httpx.Response(200, json={"image": "/api/assets/file/" + route.rsplit("/", 1)[-1]})
        if request.method == "POST" and route.endswith("/pages"):
            payloads.append(data)
            sequence += 1
            page = {"id": f"page-{sequence}"}
            project["composerPages"].append(page)
            return httpx.Response(200, json={"page": page, "warnings": []})
        if request.method == "DELETE":
            pid = route.rsplit("/", 1)[-1]
            deleted.append(pid)
            project["composerPages"] = [p for p in project["composerPages"] if p["id"] != pid]
            return httpx.Response(200, json={"success": True})
        raise AssertionError(route)
    native = httpx.AsyncClient
    monkeypatch.setattr(automanga.httpx, "AsyncClient", lambda **kwargs: native(transport=httpx.MockTransport(handler), **kwargs))
    asyncio.run(automanga.push_project(Settings(), comic))
    first_ids = list(comic["automanga_page_ids"])
    asyncio.run(automanga.push_project(Settings(), comic))
    assert set(deleted) == set(first_ids)
    assert "manual-page" not in deleted
    assert len(project["panels"]) == 4
    assert len(project["composerPages"]) == 1 + len(first_ids)
    data = payloads[0]
    assert data["reading"] == "rtl" and data["bubbles"] == {"mode": "none"}
    assert "P007" in data["name"] and "L03" in data["name"]
    assert data["template"]["kind"] == "custom" and data["panel_ids"] == []
    for element, picture in zip(data["template"]["elements"], images.composition(comic)[0]["pictures"]):
        x, y, w, h = picture["box"]
        assert element["type"] == "image"
        assert element["x"] == pytest.approx(x / 1600 * 100)
        assert element["y"] == pytest.approx(y / 2200 * 100)
    text_pages = [p for p in payloads if "文字制作页" in p["name"]]
    assert any("想法" in e.get("content", "") for p in text_pages for e in p["template"]["elements"])


def test_all_authored_text_reaches_actual_renderer(comic, monkeypatch):
    panel = comic["panels"][0]
    panel.update(dialogue="甲" * 5000 + "对白结尾", inner_monologue="内心结尾",
                 narration="旁白结尾", sfx="拟声结尾")
    rendered = []
    native = images.ImageDraw.ImageDraw.text
    def record(self, xy, text, *args, **kwargs):
        rendered.append(text)
        return native(self, xy, text, *args, **kwargs)
    monkeypatch.setattr(images.ImageDraw.ImageDraw, "text", record)
    files = images.export_pages(comic)
    full = "".join(text for text in rendered if not text.startswith("P007"))
    for key in ("dialogue", "inner_monologue", "narration", "sfx"):
        assert panel[key] in full
    assert "不得进入排版的描述" not in full
    assert len([f for f in files if f["name"].endswith(".png")]) >= 3


def test_bw_export_really_converts_source_pixels(comic):
    comic["medium"] = "bw"
    images.export_pages(comic)
    picture = images.composition(comic)[0]["pictures"][0]
    x, y, w, h = picture["box"]
    with Image.open(images.job_dir(comic["id"]) / "exports/page-001.png") as image:
        pixel = image.getpixel((x + w // 2, y + h // 2))
        assert pixel[0] == pixel[1] == pixel[2]
