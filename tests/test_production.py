import copy
import json
import zipfile

from studio import images
from studio.production import export_documents, qc_report


def sample():
    return {
        "id": "0123456789abcdef", "schema_version": 2, "mode": "demo", "title": "纸鹿",
        "source_paragraph_count": 1, "novel": "阿禾抬起头。", "episode_number": 1,
        "characters": [{"id": "C01", "name": "阿禾", "visual_anchor": "短发", "outfit_anchor": "蓝衣"}],
        "locations": [{"id": "S01", "name": "站台", "anchor": "旧站台"}],
        "style_bible": {"anchor": "水彩", "version": "v1"},
        "scenes": [{"id": "s1", "paragraph_ids": [0], "script_approved": True}],
        "panels": [{"id": "p1", "scene_id": "s1", "characters": ["阿禾"], "location_id": "S01",
                    "purpose": "建立场景", "angle": "平视", "composition": "居中", "action": "抬头",
                    "description": "这不是要回填的对白", "dialogue": "", "inner_monologue": "阿禾：灯亮了。",
                    "narration": "雨停了。", "sfx": "滴答（雨）", "bubble_position": "右上 / 左上",
                    "prompt": "水彩，短发，蓝衣，旧站台", "page_number": 1, "reading_order": 1,
                    "prompt_slots": [{"slot": n, "label": str(n), "text": f"槽{n}"} for n in range(1, 12)]}],
        "pages": [{"number": 1, "layout": "L08", "function": "开场", "panel_ids": ["p1"]}],
    }


def codes(job):
    return {i["code"] for i in qc_report(job)["errors"]}


def test_valid_short_demo_has_no_errors():
    result = qc_report(sample())
    assert result["error_count"] == 0
    assert result["checks"][1]["status"] == "demo"
    assert "语义" in result["checks"][0]["detail"]


def test_qc_finds_structure_anchor_bubbles_and_pagination():
    job = sample()
    job["scenes"][0]["paragraph_ids"] = [1]
    p = job["panels"][0]
    p.update(characters=["C01"], prompt="", purpose="", scene_id="missing", reading_order=2,
             dialogue="阿禾：" + "字" * 31 + " / 二 / 三 / 四", bubble_position="")
    job["pages"][0].update(layout="L10", panel_ids=["p1", "p1"])
    assert {"paragraph_coverage", "character_names", "prompt_anchor", "panel_required", "scene_reference",
            "bubble_length", "bubble_count", "bubble_position", "page_order", "page_panel_count",
            "page_coverage"} <= codes(job)


def test_speaker_and_whitespace_excluded_from_length():
    job = sample()
    job["panels"][0].update(dialogue="很长的说话人名字：" + "字 " * 30,
                              inner_monologue="", narration="")
    assert "bubble_length" not in codes(job)


def test_legacy_missing_fields_warn():
    result = qc_report({"id": "0123456789abcdef", "scenes": [], "panels": []})
    assert result["error_count"] == 0
    assert result["warning_count"] > 0


def test_export_preserves_all_text_and_portable_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "DATA", tmp_path)
    job = sample()
    job["settings"] = {"api_key": "SECRET"}
    job["panels"][0]["image_path"] = "C:/private/image.png"
    original = copy.deepcopy(job)
    result = export_documents(job)
    assert job == original
    assert len(result["files"]) == 12
    docs = {f["name"]: f for f in result["files"]}
    script = docs["第01话/02_分镜脚本.md"]["content"]
    assert "| — | 阿禾：灯亮了。 | 雨停了。 | 滴答（雨） |" in script
    assert "这不是要回填的对白" not in script
    assert "阿禾抬起头。" in docs["第01话/01_beat.md"]["content"]
    assert "尚未生成" in docs["作品档案.md"]["content"]
    assert all(f["url"].startswith("/assets/0123456789abcdef/production/") for f in result["files"])
    path = images.job_dir(job["id"]) / "production" / "manuscript.zip"
    with zipfile.ZipFile(path) as archive:
        assert all(not n.startswith(("/", "C:")) and ".." not in n for n in archive.namelist())
        content = archive.read("production.json").decode("utf-8")
        assert "SECRET" not in content and "C:/private" not in content
        assert json.loads(content)["qc"]["error_count"] == 0
        assert "阿禾：灯亮了。" in archive.read("第01话/03_提示词.md").decode("utf-8")


def test_new_fields_and_target_page_warning():
    job = sample()
    job["target_pages"] = 6
    job["panels"][0]["prompt_slots"][3]["text"] = ""
    report = qc_report(job)
    assert "prompt_slots" in {item["code"] for item in report["errors"]}
    assert "target_pages" in {item["code"] for item in report["warnings"]}
    job["panels"][0]["characters"] = []
    job["panels"][0]["prompt"] = "水彩，旧站台"
    assert "prompt_anchor" not in codes(job)


def test_trace_uses_saved_paragraphs_and_export_replaces(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "DATA", tmp_path)
    job = sample()
    job["source_paragraph_count"] = 2
    job["source_paragraphs"] = ["第一段", "第二段"]
    job["scenes"][0]["paragraph_ids"] = [0, 1]
    job["previous_progress"] = [{"episode_number": 0, "title": "序幕"}]
    export_documents(job)
    job["panels"][0]["inner_monologue"] = "阿禾：已经更新。"
    result = export_documents(job)
    docs = {f["name"]: f["content"] for f in result["files"]}
    assert "| 0 | 第一段 |" in docs["第01话/01_beat.md"]
    assert "| 1 | 第二段 |" in docs["第01话/01_beat.md"]
    assert "序幕" in docs["进度表.md"]
    assert "已经更新。" in docs["第01话/02_分镜脚本.md"]
    assert not list((images.job_dir(job["id"]) / "production").rglob("*.tmp"))


def test_same_job_concurrent_exports_are_complete_and_consistent(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(images, "DATA", tmp_path)

    def export_version(number):
        job = sample()
        job["title"] = f"并发稿{number}"
        return export_documents(job)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(export_version, range(12)))
    assert len(results) == 12
    assert all(result["qc"]["error_count"] == 0 for result in results)
    directory = images.job_dir(sample()["id"]) / "production"
    with zipfile.ZipFile(directory / "manuscript.zip") as archive:
        for name in archive.namelist():
            assert archive.read(name) == (directory / name).read_bytes()
    assert not list(directory.rglob("*.tmp"))


def test_failed_export_cleans_unique_temporary_file(tmp_path, monkeypatch):
    import pytest
    from studio import production

    monkeypatch.setattr(images, "DATA", tmp_path)
    export_documents(sample())
    before = (images.job_dir(sample()["id"]) / "production" / "作品档案.md").read_bytes()

    def fail_replace(*args):
        raise OSError("模拟原子替换失败")

    monkeypatch.setattr(production.os, "replace", fail_replace)
    with pytest.raises(OSError, match="原子替换失败"):
        export_documents(sample())
    directory = images.job_dir(sample()["id"]) / "production"
    assert (directory / "作品档案.md").read_bytes() == before
    assert not list(directory.rglob("*.tmp"))
