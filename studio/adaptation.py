"""Production design and deterministic prompt assembly; source text stays source text."""

from .models import Plan

MEDIA = {
    "color": "full color manga, controlled palette, cel shading",
    "bw": "black and white manga, ink linework, screentone shading, no color",
    "webtoon": "full color vertical webtoon, clean linework, cel shading",
}


def default_bible(job: dict) -> dict:
    return {
        "version": "v1.0", "anchor": job["style"],
        "palette": "黑白灰网点，禁止彩色" if job.get("medium") == "bw" else "同场景固定主色与肤色",
        "linework": "稳定人物轮廓、清晰线条，远近景保持一致头身比例",
        "lighting": "同一场景光源方向连续；改变时由场景转换说明",
        "negative_prompt": "text, letters, watermark, signature, speech balloons with text, "
                           "extra fingers, malformed hands, extra limbs, duplicated face, inconsistent outfit",
    }


def merge_design(job: dict, plan: Plan) -> dict[str, str]:
    location_ids: dict[str, str] = {}
    if not job.get("style_bible"):
        job["style_bible"] = plan.style_bible.model_dump() if plan.style_bible else default_bible(job)
    if not job.get("style_options"):
        job["style_options"] = [option.model_dump() for option in plan.style_options] or [
            {"name": "当前方案", "description": job["style"], "reason": "按所选方向建立统一视觉规范"},
            {"name": "高反差线稿", "description": "用轮廓、黑白面积和网点强调动作与悬念",
             "reason": "候选方案，未切换当前画风"},
            {"name": "柔和叙事", "description": "简洁轮廓、克制细节、柔和明暗与环境留白",
             "reason": "候选方案，未切换当前画风"},
        ]
    if plan.work_profile and not job.get("work_profile"):
        job["work_profile"] = plan.work_profile
    known = {character["name"] for character in job["characters"]}
    for character in plan.characters:
        if character.name in known:
            continue  # The accepted visual design is immutable across batches and episodes.
        record = character.model_dump()
        record["id"] = f"C{len(job['characters']) + 1:02}"
        record["visual_anchor"] = record["visual_anchor"] or f"{record['id']} {character.name}, {character.appearance}"
        record["source_basis"] = record["source_basis"] or "外观依据见场景原文；未明确的细节为改编视觉设计"
        record["outfit"] = record["outfit"] or "V1：服装沿用外观描述；未提及部分待设定图确认"
        record["outfit_anchor"] = record["outfit_anchor"] or character.appearance
        record["sheet_prompt"] = record["sheet_prompt"] or (
            f"character turnaround sheet, front side back views, plain white background, "
            f"{job['style_bible']['anchor']}, {record['visual_anchor']}, {record['outfit_anchor']}, no text"
        )
        job["characters"].append(record)
        known.add(character.name)
    for field, prefix in (("locations", "S"), ("props", "O")):
        existing = {card["name"]: card for card in job.get(field, [])}
        for card in getattr(plan, field):
            if card.name in existing:
                if field == "locations" and card.id:
                    location_ids[card.id] = existing[card.name]["id"]
                continue
            record = card.model_dump()
            # Preserve supplied scene IDs where unique, because SceneDraft refers to them.
            used_ids = {item["id"] for item in job.get(field, [])}
            if not record["id"] or record["id"] in used_ids:
                number = len(job.get(field, [])) + 1
                while f"{prefix}{number:02}" in used_ids:
                    number += 1
                record["id"] = f"{prefix}{number:02}"
            record["anchor"] = record["anchor"] or f"{record['id']} {card.name}, {card.description}"
            job.setdefault(field, []).append(record)
            existing[card.name] = record
            if field == "locations" and card.id:
                location_ids[card.id] = record["id"]
    if plan.continuity:
        by_name = {item["character"]: item for item in job.get("continuity", [])}
        for item in plan.continuity:
            if item.character in known:
                by_name[item.character] = item.model_dump()
        job["continuity"] = list(by_name.values())
    if plan.next_episode:
        job["next_episode"] = plan.next_episode
    return location_ids


def enrich_panel(panel: dict, scene: dict, job: dict):
    """Backward-compatible defaults are labeled, without inventing missing dialogue or psychology."""
    panel["purpose"] = panel.get("purpose") or scene.get("beat") or "交代本场景动作与反应"
    panel["angle"] = panel.get("angle") or "平视"
    panel["composition"] = panel.get("composition") or "主体清晰，前中后景分离，关键动作无遮挡"
    panel["action"] = panel.get("action") or panel["description"]
    panel["background"] = panel.get("background") or scene["title"]
    panel["lighting"] = panel.get("lighting") or (job.get("style_bible") or {}).get("lighting", "连续自然光")
    panel["transition"] = panel.get("transition") or "动作"
    panel["location_id"] = panel.get("location_id") or scene.get("location_id", "")
    if any(panel.get(field) for field in ("dialogue", "inner_monologue", "narration")):
        panel["bubble_position"] = panel.get("bubble_position") or (
            "右上，避开面部和关键动作" if job.get("reading_direction") == "rtl" else "左上，避开面部和关键动作"
        )
    panel["art_prompt"] = panel.get("art_prompt") or panel["prompt"]


def compose_prompt(job: dict, panel: dict):
    manual_prompt = panel.get("prompt") if panel.get("prompt_manually_edited") else None
    bible = job.get("style_bible") or default_bible(job)
    cast = [c for c in job.get("characters", []) if c["name"] in panel.get("characters", [])]
    people = " ; ".join(
        f"{character.get('id', '')} {character['name']}: "
        f"{character.get('visual_anchor') or character['appearance']}, {character.get('outfit_anchor', '')}"
        for character in cast
    ) or "无人入镜，不额外添加角色"
    location = next((card for card in job.get("locations", []) if card["id"] == panel.get("location_id")), None)
    background = ", ".join(filter(None, [
        location["anchor"] if location else "", panel.get("background", ""),
    ]))
    has_text = any(panel.get(field) for field in ("dialogue", "inner_monologue", "narration"))
    reserved = (
        f"leave clean empty space at {panel.get('bubble_position') or 'upper corner'} for later lettering, "
        "no text, no speech balloons"
        if has_text else "no speech balloon area needed, no text, no speech balloons"
    )
    negatives = ", ".join(filter(None, [
        bible.get("negative_prompt"), panel.get("negative_prompt"),
        "color, gradient color" if job.get("medium") == "bw" else "",
    ]))
    content = [
        ("画幅", f"panel aspect {panel['aspect_ratio']}"),
        ("媒介", MEDIA.get(job.get("medium", "color"), MEDIA["color"])),
        ("风格锚点", bible["anchor"]),
        ("人物与服装锚点", people),
        ("动作与表情", panel.get("action", panel["description"])),
        ("镜头", f"{panel['shot']}, {panel.get('angle', '')}"),
        ("构图", panel.get("composition", "")),
        ("场景锚点与背景", background),
        ("光线氛围", panel.get("lighting", "")),
        ("文字留白", reserved),
        ("一致性与负面", f"consistent character design with reference sheet. Negative: {negatives}"),
    ]
    panel["prompt_slots"] = [
        {"slot": number, "label": label, "text": text}
        for number, (label, text) in enumerate(content, 1)
    ]
    panel["prompt"] = "\n".join(f"{label}: {text}" for label, text in content)
    # B's concrete shot details (or a user's manual direction) supplement the fixed template.
    if panel.get("art_prompt"):
        panel["prompt"] += "\n本格补充画面要求（固定设定优先）: " + panel["art_prompt"]
    if manual_prompt is not None:
        panel["prompt"] = manual_prompt
