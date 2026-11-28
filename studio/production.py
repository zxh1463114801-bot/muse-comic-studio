"""Deterministic manuscript checks and portable, text-only production exports."""
import json
import os
import re
import tempfile
import threading
import zipfile
from collections import Counter
from pathlib import Path

from . import images
from .layout import LAYOUTS

_EXPORT_LOCKS: dict[str, threading.Lock] = {}
_EXPORT_GUARD = threading.Lock()


def _export_lock(job_id: str):
    with _EXPORT_GUARD:
        return _EXPORT_LOCKS.setdefault(job_id, threading.Lock())


TEXT_FIELDS = ("dialogue", "inner_monologue", "narration")
SLOT_LABELS = ("画幅比例", "媒介", "风格锚点串", "人物", "动作与表情", "镜头", "构图", "背景", "光线氛围", "气泡预留", "一致性与负面")


def bubbles(panel):
    return [part.strip() for key in TEXT_FIELDS for part in re.split(r"[/\n]+", str(panel.get(key) or "")) if part.strip() not in ("", "—", "-", "无")]


def qc_report(job: dict) -> dict:
    errors, warnings = [], []
    modern = job.get("schema_version") == 2

    def issue(code, message, **where):
        (errors if modern else warnings).append(dict(code=code, message=message, **where))

    scenes, panels, pages = (job.get(k) or [] for k in ("scenes", "panels", "pages"))
    if not modern:
        warnings.append({"code": "legacy_schema", "message": "旧任务缺少结构化字段，仅提示兼容性风险。"})
    count = job.get("source_paragraph_count")
    coverage = [n for scene in scenes for n in scene.get("paragraph_ids", [])]
    if not isinstance(count, int) or count < 1 or coverage != list(range(count)):
        issue("paragraph_coverage", "场景原文段落必须完整、有序且不重复覆盖全部段落。")
    scene_ids = {s.get("id") for s in scenes}
    characters = {c.get("name"): c for c in job.get("characters", [])}
    locations = {s.get("id"): s for s in job.get("locations", [])}
    style = (job.get("style_bible") or {}).get("anchor", "")
    if not panels:
        issue("panels_missing", "尚无分镜画格。")
    ids = [p.get("id") for p in panels]
    if len(ids) != len(set(ids)) or any(not value for value in ids):
        issue("panel_ids", "画格编号必须存在且唯一。")
    for panel in panels:
        at = {"panel_id": panel.get("id")}
        if panel.get("scene_id") not in scene_ids:
            issue("scene_reference", "画格引用的场景不存在。", **at)
        for key in ("purpose", "angle", "composition", "action"):
            if not str(panel.get(key) or "").strip():
                issue("panel_required", f"画格缺少 {key}。", **at)
        texts = bubbles(panel)
        if len(texts) > 3:
            issue("bubble_count", "单格对白、内心与旁白合计超过3个气泡。", **at)
        if any(len(re.sub(r"\s", "", re.sub(r"^[^：:]{1,40}[：:]", "", text))) > 30 for text in texts):
            issue("bubble_length", "单气泡正文超过30字。", **at)
        if texts and not str(panel.get("bubble_position") or "").strip():
            issue("bubble_position", "有文字的画格须标明气泡位置。", **at)
        prompt = str(panel.get("prompt") or "")
        anchors = [("风格", style)]
        if not isinstance(panel.get("characters"), list):
            issue("character_names", "画格 characters 必须为设定角色名列表。", **at)
        else:
            for name in panel["characters"]:
                character = characters.get(name) if isinstance(name, str) else None
                if not character:
                    issue("character_names", f"画格角色 {name} 不是设定角色名。", **at)
                    continue
                anchors.extend((f"{name} {key}", character.get(key, "")) for key in ("visual_anchor", "outfit_anchor"))
        location = locations.get(panel.get("location_id"))
        if location:
            anchors.append(("场景", location.get("anchor", "")))
        else:
            issue("location_reference", "画格缺少有效场景设定。", **at)
        for label, anchor in anchors:
            if not anchor or anchor not in prompt:
                issue("prompt_anchor", f"提示词缺少逐字固定锚点：{label}。", **at)
        slots = panel.get("prompt_slots") or []
        if (len(slots) != 11 or [s.get("slot") for s in slots] != list(range(1, 12))
                or any(not str(s.get("text") or "").strip() for s in slots)):
            issue("prompt_slots", "提示词须含按序编号1至11的槽位。", **at)
    if not pages or [p.get("number") for p in pages] != list(range(1, len(pages) + 1)):
        issue("page_numbers", "页码须从1开始连续排列。")
    assigned = [pid for page in pages for pid in page.get("panel_ids", [])]
    if Counter(assigned) != Counter(ids):
        issue("page_coverage", "分页必须一一覆盖全部画格。")
    by_id = {p.get("id"): p for p in panels}
    for page in pages:
        number, layout, members = page.get("number"), page.get("layout"), page.get("panel_ids", [])
        at = {"page_number": number}
        if layout not in LAYOUTS:
            issue("page_layout", "未支持的版式。", **at)
        if not 1 <= len(members) <= 9 or (layout == "L08" and len(members) != 1) or (layout == "L10" and len(members) < 6):
            issue("page_panel_count", "每页应为1至9格，L08恰好1格，L10至少6格。", **at)
        if not page.get("function"):
            issue("page_function", "每页须填写叙事功能。", **at)
        for order, pid in enumerate(members, 1):
            panel = by_id.get(pid, {})
            if panel.get("page_number") != number or panel.get("reading_order") != order:
                issue("page_order", "画格页码或阅读顺序与页面列表不一致。", panel_id=pid, **at)
    if job.get("target_pages") and len(pages) != job["target_pages"]:
        warnings.append({"code": "target_pages", "message": "实际页数与目标页数不同，请确认改编节奏。"})
    for offset in range(len(pages) - 2):
        group = pages[offset:offset + 3]
        if len({p.get("layout") for p in group}) == 1 or len({len(p.get("panel_ids", [])) for p in group}) == 1:
            warnings.append({"code": "rhythm_repeat", "message": "连续三页版式或格数重复，请人工核对节奏。", "page_number": group[0].get("number")})
    demo = job.get("mode") == "demo"
    approved = bool(scenes) and all(s.get("script_approved") and not s.get("script_issues") for s in scenes)
    checks = [
        {"name": "本地结构检查", "status": "failed" if errors else "passed", "detail": "仅验证段落、锚点、文字和分页等确定性规则；不代表语义审核通过。"},
        {"name": "C脚本审核", "status": "demo" if demo else "approved" if approved else "pending", "detail": "演示审核，未调用语义模型。" if demo else "记录C审核结果；故事、轴线、连续性和改编忠实度仍需人工核对。"},
    ]
    return dict(errors=errors, warnings=warnings, checks=checks, error_count=len(errors), warning_count=len(warnings))


def _cell(value):
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def _table(headers, rows):
    return "| " + " | ".join(headers) + " |\n|" + "|".join("---" for _ in headers) + "|\n" + "\n".join("| " + " | ".join(_cell(v) for v in row) + " |" for row in rows) + "\n"


def _record(title, value):
    labels = {
        "id": "编号", "name": "名称", "description": "说明", "reason": "理由",
        "version": "版本", "anchor": "固定锚点", "palette": "色板", "linework": "线条",
        "lighting": "光线", "negative_prompt": "负面约束", "appearance": "外貌",
        "source_basis": "原文依据与补设", "visual_anchor": "外观锚点",
        "outfit": "服装", "outfit_anchor": "服装锚点", "forbidden": "禁止走形项",
        "state": "连续状态", "sheet_prompt": "设定图提示词", "character": "角色",
        "outfit_version": "服装版本", "condition": "伤势与妆发", "held_props": "持有道具",
        "location": "所在地点", "last_seen": "最后出场", "status": "状态", "detail": "说明",
        "number": "话数", "job_id": "任务编号", "script_ready": "文字稿已审核",
        "source_preview": "原文起点", "scene_count": "场景数", "page_count": "页数",
        "episode_number": "话数", "title": "标题",
    }
    if not value:
        body = "尚未生成，待补充并确认。\n"
    elif isinstance(value, str):
        body = value + "\n"
    else:
        records = value if isinstance(value, list) else [value]
        parts = []
        for index, record in enumerate(records, 1):
            if isinstance(record, dict):
                if isinstance(value, list):
                    parts.append(f"## {index}. {record.get('name') or record.get('character') or title}\n")
                parts.extend(f"- **{labels.get(key, key)}**：{_cell(item)}"
                             for key, item in record.items() if key != "source_hash")
            else:
                parts.append(f"- {_cell(record)}")
            parts.append("")
        body = "\n".join(parts)
    return f"# {title}\n\n" + body


def _atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(filename)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def export_documents(job: dict) -> dict:
    # The complete set, including its ZIP, must come from one serialized snapshot.
    with _export_lock(job["id"]):
        return _export_documents(job)


def _export_documents(job: dict) -> dict:
    qc = qc_report(job)
    episode = f"第{int(job.get('episode_number') or 1):02d}话"
    panels, scenes, pages = (job.get(k) or [] for k in ("panels", "scenes", "pages"))
    title = job.get("title", "未命名作品")
    docs = {
        "作品档案.md": _record("作品档案", job.get("work_profile")),
        "风格方案.md": _record("风格方案", job.get("style_options")),
        "风格圣经.md": _record("风格圣经", job.get("style_bible")),
        "角色设定卡.md": _record("角色设定卡", job.get("characters")) + "\n" + _record("连续性状态", job.get("continuity")),
        "场景道具卡.md": _record("场景设定", job.get("locations")) + "\n" + _record("道具设定", job.get("props")),
        "进度表.md": f"# 《{title}》漫画化进度表\n\n" + _table(["话", "标题", "页数", "状态"], [[episode, title, len(pages), job.get("status")]]) + _record("下一话建议", job.get("next_episode")),
    }
    docs["进度表.md"] += "\n" + _record("历话进度", job.get("previous_progress"))
    source = job.get("novel") or ""
    paragraphs = job.get("source_paragraphs")
    if not isinstance(paragraphs, list):
        paragraphs = []
        for part in re.split(r"\n\s*\n|\r?\n", source):
            part = part.strip()
            while len(part) > 3000:
                end = max(part.rfind(mark, 0, 3000) for mark in ("。", "！", "？"))
                end = end + 1 if end >= 500 else 3000
                paragraphs.append(part[:end])
                part = part[end:]
            if part:
                paragraphs.append(part)
    trace = []
    for number in range(max(job.get("source_paragraph_count") or 0, len(paragraphs))):
        matching = [s for s in scenes if number in s.get("paragraph_ids", [])]
        matching_ids = {s.get("id") for s in matching}
        trace.append([number, paragraphs[number] if number < len(paragraphs) else "原文未保存", ", ".join(str(s.get("id")) for s in matching), ", ".join(str(p.get("id")) for p in panels if p.get("scene_id") in matching_ids)])
    docs[f"{episode}/01_beat.md"] = f"# {episode} 场景节拍\n\n" + _table(["场景", "段落", "节拍", "情绪", "改编说明"], [[s.get("id"), s.get("paragraph_ids"), s.get("beat") or s.get("summary"), s.get("emotional_intensity"), s.get("adaptation_note")] for s in scenes]) + "\n## 原文逐段追溯表\n\n" + _table(["段落", "原文", "场景", "画格"], trace)
    medium = {"color": "彩色页漫", "bw": "黑白页漫", "webtoon": "全彩条漫"}.get(job.get("medium") or "", "未指定")
    script = f"# {episode} 分镜脚本：《{title}》\n- 媒介：{medium}\n- 阅读方向：{'右→左、上→下' if job.get('reading_direction') == 'rtl' else '左→右、上→下'}\n- 风格圣经版本：{(job.get('style_bible') or {}).get('version', '未生成')}\n\n## 节奏规划\n\n"
    script += _table(["页", "功能", "版式", "格数", "情绪强度"], [[p.get("number"), p.get("function"), p.get("layout"), len(p.get("panel_ids", [])), p.get("emotional_intensity")] for p in pages])
    by_id = {p.get("id"): p for p in panels}
    headers = ["格", "叙事目的", "景别", "角度", "构图/视线引导", "动作与表情", "场景与道具", "光线/氛围", "对白", "内心", "旁白", "拟声", "气泡位置", "阅读顺序", "转场"]
    for page in pages or [{"number": 1, "panel_ids": list(by_id), "layout": "未生成"}]:
        members = [by_id[pid] for pid in page.get("panel_ids", []) if pid in by_id]
        script += f"\n### P{page.get('number', 1):02d}｜功能：{page.get('function') or '待补充'}｜版式：{page.get('layout')} {LAYOUTS.get(page.get('layout'), '')}（{len(members)}格）\n"
        rows = []
        for index, p in enumerate(members, 1):
            size = p.get("size") or "中格"
            rows.append([f"{index}【{size}】", p.get("purpose"), p.get("shot"), p.get("angle"), p.get("composition"), p.get("action"), p.get("background"), p.get("lighting"), p.get("dialogue"), p.get("inner_monologue"), p.get("narration"), p.get("sfx"), p.get("bubble_position"), p.get("reading_order"), p.get("transition")])
        script += _table(headers, rows)
    docs[f"{episode}/02_分镜脚本.md"] = script
    prompts = f"# {episode} 提示词\n\n" + _record("新增设定图提示词", [{"name": c.get("name"), "sheet_prompt": c.get("sheet_prompt")} for c in job.get("characters", [])])
    for p in panels:
        prompts += f"\n### P{p.get('page_number', 1)}-{p.get('id')}｜{p.get('shot', '')}·{p.get('angle', '')}\n中文核对：{p.get('description') or '—'}\n\n"
        slots = {s.get("slot"): s for s in p.get("prompt_slots", [])}
        prompts += _table(["槽位", "名称", "内容"], [[n, slots.get(n, {}).get("label") or label, slots.get(n, {}).get("text")] for n, label in enumerate(SLOT_LABELS, 1)])
        prompts += f"\nPrompt:\n{p.get('prompt') or '—'}\n\nNegative:\n{p.get('negative_prompt') or '—'}\n\n"
        prompts += _table(["对白", "内心", "旁白", "拟声", "气泡位置"], [[p.get(k) for k in (*TEXT_FIELDS, "sfx", "bubble_position")]])
    docs[f"{episode}/03_提示词.md"] = prompts
    docs[f"{episode}/04_质检.md"] = f"# {episode} 质检报告\n\n## 脚本检查\nERROR {qc['error_count']} 条，WARN {qc['warning_count']} 条。\n\n" + _table(["级别", "编号", "说明", "画格", "页"], [[level, i["code"], i["message"], i.get("panel_id"), i.get("page_number")] for level, entries in [("ERROR", qc["errors"]), ("WARN", qc["warnings"])] for i in entries]) + _record("审核状态", qc["checks"]) + "\n## 人工自检\n故事清楚、轴线、连续性、气泡遮挡、可生成性、原文忠实度与内心戏均待人工核对；本地检查不构成语义审核结论。\n"
    history = [
        [scene.get("id"), review.get("round"), review.get("checker"), review.get("approved"),
         "；".join(review.get("issues", []))]
        for scene in scenes for review in scene.get("review_history", [])
    ]
    docs[f"{episode}/04_质检.md"] += "\n## 发现与返工记录\n\n" + _table(
        ["场景", "轮次", "检查方", "通过", "问题"], history,
    )
    allowed = ("id", "title", "schema_version", "episode_number", "medium", "reading_direction", "target_pages", "adaptation_notes", "source_paragraph_count", "source_paragraphs", "novel", "style_bible", "style_options", "work_profile", "characters", "locations", "props", "continuity", "next_episode", "scenes", "panels", "pages")
    snapshot = {k: job[k] for k in allowed if k in job}
    # Asset filesystem paths are deliberately excluded from the portable snapshot.
    def portable(value):
        if isinstance(value, dict):
            return {k: portable(v) for k, v in value.items() if k not in ("image_path", "reference_images", "settings", "secret", "api_key", "token")}
        if isinstance(value, list):
            return [portable(v) for v in value]
        return value
    docs["production.json"] = json.dumps(portable(dict(snapshot, qc=qc)), ensure_ascii=False, indent=2)
    root = images.job_dir(job["id"]) / "production"
    files = []
    for name, content in docs.items():
        if name.endswith(".md") and job.get("mode") == "demo":
            content = "> 演示制作资料：由本地规则和占位设定产生，未调用模型，不作为正式改编成稿。\n\n" + content
            docs[name] = content
        path = root / name
        _atomic(path, content)
        files.append(dict(name=name, url=images.image_url(job["id"], path), content=content))
    descriptor, filename = tempfile.mkstemp(prefix="manuscript.", suffix=".zip.tmp", dir=root)
    os.close(descriptor)
    target = root / "manuscript.zip"
    temporary = Path(filename)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in docs.items():
                archive.writestr(name, content.encode("utf-8"))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    files.append(dict(name="manuscript.zip", url=images.image_url(job["id"], target), content=""))
    return dict(files=files, qc=qc)
