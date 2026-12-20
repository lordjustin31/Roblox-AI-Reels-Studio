"""AI asset extraction service for Milestone 05D-2.

Extracts reusable character and environment proposals from an existing
story's scenes using the OmniRoute AI provider. Proposals are transient:
they are validated and enriched with backend-computed fields (duplicate
detection, existing asset IDs, scene ID filtering) but never persisted.

The AI model only supplies ``name``, ``description``, ``visual_description``,
and ``scene_ids``. All other fields (``is_duplicate``, ``existing_asset_id``,
``existing_asset_name``, ``status``, ``project_id``) are computed by the
backend after AI validation. The AI must never provide these values.

Read-only: no database writes, no asset creation, no file I/O.
"""

from __future__ import annotations

import json
import logging
import re
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

from . import get_ai_client
from .exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AITimeoutError,
    AIProviderError,
    AIResponseError,
    AIError,
)
from .story_generator import _extract_json
from .types import AIChatMessage, AIChatRequest

logger = logging.getLogger(__name__)

MAX_OUTPUT_TOKENS = 4096

# ---------------------------------------------------------------------------
# AI-output models (strict: only fields the AI may provide)
# ---------------------------------------------------------------------------


class AICharacterProposal(BaseModel):
    """A character proposal as returned by the AI model.

    Only these four fields are permitted from the AI. All other fields
    (is_duplicate, existing_asset_id, existing_asset_name, status,
    project_id, id) are computed by the backend after validation and must
    never be supplied by the AI.
    """

    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    visual_description: Optional[str] = Field(None, max_length=2000)
    scene_ids: List[int] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty after trimming")
        return v


# ---------------------------------------------------------------------------
# Response models (backend-enriched, returned to the client)
# ---------------------------------------------------------------------------


class AIEnvironmentProposal(BaseModel):
    """An environment proposal as returned by the AI model.

    Same field restrictions as AICharacterProposal.
    """

    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    visual_description: Optional[str] = Field(None, max_length=2000)
    scene_ids: List[int] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty after trimming")
        return v


class CharacterProposal(AICharacterProposal):
    """A character proposal enriched with backend-computed duplicate info.

    Inherits name/description/visual_description/scene_ids from the AI model
    and adds backend-only fields. ``is_duplicate`` and ``existing_asset_id``
    are never supplied by the AI.
    """

    is_duplicate: bool = Field(default=False)
    existing_asset_id: Optional[int] = Field(default=None)
    existing_asset_name: Optional[str] = Field(default=None)


class EnvironmentProposal(AIEnvironmentProposal):
    """An environment proposal enriched with backend-computed duplicate info."""

    is_duplicate: bool = Field(default=False)
    existing_asset_id: Optional[int] = Field(default=None)
    existing_asset_name: Optional[str] = Field(default=None)


class AssetExtractionResponse(BaseModel):
    """The full asset extraction result returned to the client.

    Contains validated, backend-enriched proposals for characters and
    environments. No database records are created.
    """

    characters: List[CharacterProposal] = Field(default_factory=list)
    environments: List[EnvironmentProposal] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Prompt template
# ---------------------------------------------------------------------------


_SYSTEM_PROMPT_TEMPLATE = """You are an asset extraction assistant for a Roblox story video production platform.

Given the scenes of a story, identify reusable CHARACTERS and ENVIRONMENTS
that appear in the story. These assets will be used to generate consistent
visual references across multiple scenes and potentially multiple stories.

Rules:
- Extract only DISTINCT, reusable assets. Do not duplicate the same character
  or environment under slightly different names.
- Each asset must have a clear, concise name (1-255 characters).
- Provide a description and a visual_description suitable for image generation.
- scene_ids must be a list of integer scene IDs (as listed below) where the
  asset appears. Use an empty list if the asset is not tied to specific scenes.
- Return ONLY valid JSON. No markdown fences, no explanations, no extra text.

Available scene IDs and titles:
{scene_list}

Each scene includes all non-empty fields. Use the full context (description,
dialogue, visual_prompt, audio_cues) to identify characters and environments.

JSON schema:
{{
  "characters": [
    {{
      "name": "string (1-255 chars)",
      "description": "string or null",
      "visual_description": "string or null",
      "scene_ids": [integer, ...]
    }}
  ],
  "environments": [
    {{
      "name": "string (1-255 chars)",
      "description": "string or null",
      "visual_description": "string or null",
      "scene_ids": [integer, ...]
    }}
  ]
}}

Example (valid JSON):
{{
  "characters": [
    {{
      "name": "Nova",
      "description": "A brave explorer avatar",
      "visual_description": "Blocky Roblox avatar with blue outfit and red cape",
      "scene_ids": [1, 3, 5]
    }}
  ],
  "environments": [
    {{
      "name": "Neon City",
      "description": "A futuristic city at night",
      "visual_description": "Cyberpunk cityscape with neon signs and rain",
      "scene_ids": [1, 2, 4]
    }}
  ]
}}
"""



# ---------------------------------------------------------------------------
# JSON parsing and validation
# ---------------------------------------------------------------------------


def _parse_asset_proposals(
    raw: str,
) -> tuple[List[AICharacterProposal], List[AIEnvironmentProposal]]:
    """Parse and validate the AI-generated asset extraction JSON.

    Raises AIResponseError on any malformed or invalid content.
    """
    try:
        json_text = _extract_json(raw)
    except AIResponseError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise AIResponseError(f"Failed to extract JSON from AI response: {exc}") from exc

    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise AIResponseError(f"AI returned malformed JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise AIResponseError("AI response JSON is not an object.")

    characters_raw = data.get("characters", [])
    environments_raw = data.get("environments", [])

    if not isinstance(characters_raw, list):
        raise AIResponseError("AI response 'characters' is not a list.")
    if not isinstance(environments_raw, list):
        raise AIResponseError("AI response 'environments' is not a list.")

    try:
        characters = [AICharacterProposal.model_validate(c) for c in characters_raw]
        environments = [AIEnvironmentProposal.model_validate(e) for e in environments_raw]
    except Exception as exc:
        raise AIResponseError(f"AI response failed validation: {exc}") from exc

    return characters, environments


# ---------------------------------------------------------------------------
# Backend enrichment helpers
# ---------------------------------------------------------------------------


def _fetch_all_pages(fetch_fn, db, project_id: int, page_size: int = 100) -> List:
    """Fetch all records using pagination until no more results are returned.

    Preserves project_id filtering and ordering. Avoids loading duplicates by
    using offset/limit pagination.
    """
    all_records = []
    skip = 0
    while True:
        page = fetch_fn(db, project_id=project_id, skip=skip, limit=page_size)
        if not page:
            break
        all_records.extend(page)
        if len(page) < page_size:
            break
        skip += page_size
    return all_records


def _filter_scene_ids(scene_ids: List[int], valid_ids: set) -> List[int]:
    """Keep only scene IDs that belong to the requested story.

    Invalid, nonexistent, or foreign-story scene IDs are silently dropped.
    An empty result is allowed.
    """
    return [sid for sid in scene_ids if sid in valid_ids]


def _find_duplicate(
    name: str,
    existing_assets: List,
) -> tuple[bool, Optional[int], Optional[str]]:
    """Check if an asset name matches an existing project asset.

    Uses trimmed, case-insensitive exact matching. Returns
    (is_duplicate, existing_asset_id, existing_asset_name).
    """
    normalized = name.strip().lower()
    for asset in existing_assets:
        if asset.name.strip().lower() == normalized:
            return True, asset.id, asset.name
    return False, None, None


def _enrich_proposals(
    characters: List[AICharacterProposal],
    environments: List[AIEnvironmentProposal],
    valid_scene_ids: set,
    existing_characters: List,
    existing_environments: List,
) -> tuple[List[CharacterProposal], List[EnvironmentProposal]]:
    """Enrich AI proposals with backend-computed fields.

    - Filters scene_ids to only valid story scene IDs.
    - Detects duplicates against existing project assets.
    - Sets is_duplicate, existing_asset_id, existing_asset_name.
    """
    enriched_chars = []
    for c in characters:
        filtered_ids = _filter_scene_ids(c.scene_ids, valid_scene_ids)
        is_dup, ex_id, ex_name = _find_duplicate(c.name, existing_characters)
        enriched_chars.append(
            CharacterProposal(
                name=c.name,
                description=c.description,
                visual_description=c.visual_description,
                scene_ids=filtered_ids,
                is_duplicate=is_dup,
                existing_asset_id=ex_id,
                existing_asset_name=ex_name,
            )
        )

    enriched_envs = []
    for e in environments:
        filtered_ids = _filter_scene_ids(e.scene_ids, valid_scene_ids)
        is_dup, ex_id, ex_name = _find_duplicate(e.name, existing_environments)
        enriched_envs.append(
            EnvironmentProposal(
                name=e.name,
                description=e.description,
                visual_description=e.visual_description,
                scene_ids=filtered_ids,
                is_duplicate=is_dup,
                existing_asset_id=ex_id,
                existing_asset_name=ex_name,
            )
        )

    return enriched_chars, enriched_envs


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class AssetExtractionRequest(BaseModel):
    """Request for asset extraction from a story."""

    story_id: int = Field(..., description="ID of the story to extract assets from")


async def extract_assets(
    request: AssetExtractionRequest,
    db,  # sqlalchemy.orm.Session
) -> AssetExtractionResponse:
    """Extract character and environment proposals from a story's scenes.

    Uses the OmniRoute AI client to analyze the story's scenes and identify
    reusable assets. Proposals are transient: they are validated and enriched
    with backend-computed fields (duplicate detection, scene ID filtering)
    but never persisted to the database.

    Args:
        request: AssetExtractionRequest with story_id.
        db: SQLAlchemy database session.

    Returns:
        AssetExtractionResponse with enriched character and environment proposals.

    Raises:
        AIConfigurationError: if the AI client is not configured.
        AIConnectionError: if the provider cannot be reached.
        AITimeoutError: if the request times out.
        AIProviderError: if the provider returns a non-success status.
        AIResponseError: if the generated content is malformed or invalid.
    """
    from crud import get_story, get_scenes, get_characters, get_environments

    logger.debug("extract_assets: entry story_id=%d", request.story_id)

    # Fetch story and its scenes.
    story = get_story(db, request.story_id)
    if story is None:
        raise ValueError(f"Story {request.story_id} not found")

    scenes = get_scenes(db, story_id=request.story_id)
    valid_scene_ids = {s.id for s in scenes}

    # Build scene list for the prompt. Include all non-empty fields for each
    # scene so the AI has full context for character/environment extraction.
    scene_lines = []
    for s in sorted(scenes, key=lambda x: x.id):
        fields = [f"Scene ID: {s.id}", f"scene_number: {s.scene_number}"]
        if s.title:
            fields.append(f"title: {s.title}")
        if s.description:
            fields.append(f"description: {s.description}")
        if s.dialogue_en:
            dialogue = s.dialogue_en if isinstance(s.dialogue_en, list) else [s.dialogue_en]
            fields.append(f"dialogue_en: {'; '.join(dialogue)}")
        if s.dialogue_filipino:
            dialogue = s.dialogue_filipino if isinstance(s.dialogue_filipino, list) else [s.dialogue_filipino]
            fields.append(f"dialogue_filipino: {'; '.join(dialogue)}")
        if s.visual_prompt:
            fields.append(f"visual_prompt: {s.visual_prompt}")
        if s.audio_cues:
            fields.append(f"audio_cues: {s.audio_cues}")
        scene_lines.append("  " + " | ".join(fields))
    scene_list = "\n".join(scene_lines)
    if not scene_list:
        scene_list = "  (no scenes in this story)"

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(scene_list=scene_list)

    messages = [
        AIChatMessage(role="system", content=system_prompt),
        AIChatMessage(
            role="user",
            content=f"Extract reusable characters and environments from the story above.",
        ),
    ]

    client = get_ai_client()  # raises AIConfigurationError if not initialized

    ai_request = AIChatRequest(
        messages=messages,
        temperature=0.7,
        max_tokens=MAX_OUTPUT_TOKENS,
    )

    try:
        ai_response = await client.chat_completion(ai_request)
    except (AIConfigurationError, AIConnectionError, AITimeoutError, AIProviderError):
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise AIResponseError(f"Unexpected AI client error: {exc}") from exc

    content = ai_response.first_content

    # Check for provider refusal.
    if ai_response.choices:
        first_message = ai_response.choices[0].message
        if first_message.refusal:
            raise AIResponseError("AI provider refused the asset extraction request.")

    if not content:
        raise AIResponseError("AI provider returned an empty response.")

    logger.debug(
        "extract_assets: content_received content_length=%d",
        len(content) if isinstance(content, str) else 0,
    )

    # Parse and validate AI proposals.
    characters, environments = _parse_asset_proposals(content)

    # Fetch existing project assets for duplicate detection (all pages).
    existing_characters = _fetch_all_pages(get_characters, db, story.project_id)
    existing_environments = _fetch_all_pages(get_environments, db, story.project_id)

    # Enrich proposals with backend-computed fields.
    enriched_chars, enriched_envs = _enrich_proposals(
        characters,
        environments,
        valid_scene_ids,
        existing_characters,
        existing_environments,
    )

    logger.debug(
        "extract_assets: exit characters=%d environments=%d",
        len(enriched_chars),
        len(enriched_envs),
    )

    return AssetExtractionResponse(
        characters=enriched_chars,
        environments=enriched_envs,
    )
