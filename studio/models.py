from typing import Literal

from pydantic import BaseModel, Field, StrictBool


class Character(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    appearance: str = Field(min_length=1, max_length=2000)
    id: str = ""
    source_basis: str = ""
    visual_anchor: str = ""
    outfit: str = ""
    outfit_anchor: str = ""
    forbidden: str = ""
    state: str = ""
    sheet_prompt: str = ""


class DesignCard(BaseModel):
    id: str = ""
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=2000)
    anchor: str = ""
    source_basis: str = ""


class StyleBible(BaseModel):
    version: str = "v1.0"
    anchor: str = Field(min_length=1, max_length=2000)
    palette: str = ""
    linework: str = ""
    lighting: str = ""
    negative_prompt: str = "text, letters, watermark, signature, malformed hands, extra limbs"


class StyleOption(BaseModel):
    name: str
    description: str
    reason: str = ""


class ContinuityState(BaseModel):
    character: str
    outfit_version: str = "V1"
    condition: str = ""
    held_props: list[str] = []
    location: str = ""
    last_seen: str = ""


class SceneDraft(BaseModel):
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    paragraph_ids: list[int] = Field(min_length=1)
    characters: list[str] = []
    beat: str = ""
    emotional_intensity: int = Field(default=3, ge=1, le=5)
    location_id: str = ""
    adaptation_note: str = "保留：依照原文顺序改编"


class Plan(BaseModel):
    characters: list[Character] = []
    scenes: list[SceneDraft] = Field(min_length=1)
    work_profile: str = ""
    style_bible: StyleBible | None = None
    style_options: list[StyleOption] = []
    locations: list[DesignCard] = []
    props: list[DesignCard] = []
    continuity: list[ContinuityState] = []
    next_episode: str = ""


class PanelDraft(BaseModel):
    description: str = Field(min_length=1)
    shot: str = Field(min_length=1)
    prompt: str = Field(min_length=10)
    dialogue: str = ""
    aspect_ratio: str = "3:4"
    purpose: str = ""
    angle: str = ""
    composition: str = ""
    action: str = ""
    background: str = ""
    lighting: str = ""
    inner_monologue: str = ""
    narration: str = ""
    sfx: str = ""
    bubble_position: str = ""
    transition: str = ""
    characters: list[str] = []
    location_id: str = ""
    negative_prompt: str = ""


class Storyboard(BaseModel):
    panels: list[PanelDraft] = Field(min_length=1, max_length=8)


class Review(BaseModel):
    approved: StrictBool
    issues: list[str] = []


class NewJob(BaseModel):
    title: str = Field(default="未命名漫画", min_length=1, max_length=100)
    novel: str = Field(min_length=10, max_length=500000)
    style: str = Field(default="清晰线稿、统一人物设计、电影感光影的彩色漫画", max_length=2000)
    panels_per_scene: int = Field(default=3, ge=1, le=8)
    mode: str = Field(default="demo", pattern="^(demo|live)$")
    project_id: str | None = Field(default=None, pattern="^[a-f0-9]{16}$")
    episode_number: int = Field(default=1, ge=1, le=9999)
    medium: Literal["color", "bw", "webtoon"] = "color"
    reading_direction: Literal["ltr", "rtl"] = "ltr"
    target_pages: int = Field(default=6, ge=1, le=60)
    text_only: bool = True
    adaptation_notes: str = Field(default="", max_length=4000)


class PanelEdit(BaseModel):
    prompt: str | None = Field(default=None, min_length=10, max_length=12000)
    dialogue: str | None = Field(default=None, max_length=3000)
    reference_images: list[str] | None = None
    inner_monologue: str | None = Field(default=None, max_length=3000)
    narration: str | None = Field(default=None, max_length=3000)
    sfx: str | None = Field(default=None, max_length=1000)
