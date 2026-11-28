"""One page model shared by previews, prompt ratios and the final image export."""

import math

LAYOUTS = {
    "L02": "上大下小", "L03": "主大格与小格群", "L08": "整页",
    "L10": "多小格连拍", "L14": "交错对话", "W01": "条漫纵排",
}


def page_rectangles(layout: str, count: int, reading: str = "ltr") -> list[tuple[float, float, float, float]]:
    """Normalized x/y/width/height in reading order. Every shape is actually rendered."""
    if not 1 <= count <= 9:
        raise ValueError("每页需包含 1～9 格")
    rects: list[tuple[float, float, float, float]]
    if layout == "W01":
        rects = [(0, i / count, 1, 1 / count) for i in range(count)]
    elif count == 1:
        rects = [(0, 0, 1, 1)]
    elif layout == "L02":
        columns = min(3, count - 1)
        rows = math.ceil((count - 1) / columns)
        rects = [(0, 0, 1, .53)]
        for index in range(count - 1):
            row, col = divmod(index, columns)
            row_count = min(columns, count - 1 - row * columns)
            rects.append((col / row_count, .53 + row * .47 / rows, 1 / row_count, .47 / rows))
    elif layout == "L03":
        rects = [(0, 0, .64, 1)]
        rects.extend((.64, i / (count - 1), .36, 1 / (count - 1)) for i in range(count - 1))
    elif layout == "L14":
        rows = math.ceil(count / 2)
        rects = []
        for index in range(count):
            row, col = divmod(index, 2)
            if index == count - 1 and count % 2:
                rects.append((0, row / rows, 1, 1 / rows))
            else:
                split = .58 if row % 2 == 0 else .42
                rects.append((0 if col == 0 else split, row / rows,
                              split if col == 0 else 1 - split, 1 / rows))
    else:
        # L10 and legacy pages use balanced rows, never leave a phantom empty panel.
        columns = 3 if count >= 6 else 2
        rows = math.ceil(count / columns)
        rects = []
        for index in range(count):
            row, col = divmod(index, columns)
            row_count = min(columns, count - row * columns)
            rects.append((col / row_count, row / rows, 1 / row_count, 1 / rows))
    if reading == "rtl":
        rects = [(1 - x - width, y, width, height) for x, y, width, height in rects]
    return rects


def assign_pages(job: dict) -> list[dict]:
    panels = job["panels"]
    if not panels:
        return []
    total = len(panels)
    requested = min(int(job.get("target_pages", math.ceil(total / 4))), total)
    count = max(requested, math.ceil(total / 9))
    counts = [total // count + (i < total % count) for i in range(count)]
    # Redistribute equal pages to create breathing room without changing panel order.
    for index in range(0, count - 1, 2):
        if counts[index] == counts[index + 1] and 1 < counts[index] < 9:
            counts[index] -= 1
            counts[index + 1] += 1
    scenes = {scene["id"]: scene for scene in job.get("scenes", [])}
    pages, cursor = [], 0
    for number, size in enumerate(counts, 1):
        members = panels[cursor:cursor + size]
        cursor += size
        intensity = max(scenes.get(p["scene_id"], {}).get("emotional_intensity", 3) for p in members)
        if job.get("medium") == "webtoon":
            layout = "W01"
        elif size == 1:
            layout = "L08"
        elif size >= 6:
            layout = "L10"
        else:
            layout = ["L02", "L14", "L03"][(number - 1) % 3]
        functions = list(dict.fromkeys(
            scenes.get(panel["scene_id"], {}).get("beat") or panel.get("purpose") or "推进场景"
            for panel in members
        ))
        page = {
            "number": number, "layout": layout, "function": "、".join(functions),
            "emotional_intensity": intensity, "panel_ids": [p["id"] for p in members],
        }
        rects = page_rectangles(layout, size, job.get("reading_direction", "ltr"))
        for order, (panel, rect) in enumerate(zip(members, rects), 1):
            panel.update(page_number=number, reading_order=order)
            area = rect[2] * rect[3]
            panel["size"] = "大格" if area >= .5 else "中格" if area >= .22 else "小格"
            ratio = rect[2] * 1500 / (rect[3] * 2000)
            if layout == "W01":
                panel["aspect_ratio"] = "3:4"
            else:
                ratios = {"1:1": 1, "3:4": .75, "4:3": 4 / 3, "16:9": 16 / 9, "9:16": 9 / 16,
                          "2:1": 2, "1:2": .5, "3:1": 3}
                panel["aspect_ratio"] = min(ratios, key=lambda key: abs(ratios[key] - ratio))
        pages.append(page)
    return pages
