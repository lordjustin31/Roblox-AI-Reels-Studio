"""AI story generation service for Roblox AI Reels Studio (Milestone 04D).

Generates structured stories and scenes from a user premise using the existing
OmniRoute AI client. No database models, CRUD functions, or API endpoints are
touched -- this module is purely a service layer used by the upcoming generate
endpoint.

The module returns Pydantic-validated generation results. Persistence (saving
to the database) is handled by the save endpoint in a later step.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from . import get_ai_client
from .exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AITimeoutError,
    AIProviderError,
    AIResponseError,
)
from .types import AIChatMessage, AIChatRequest

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Output token budget
# ---------------------------------------------------------------------------

# Maximum output tokens for a single story generation request.
#
# A structured 60-second story with 5-8 scenes, each containing title,
# description, dialogue lines, duration, visual_prompt, and audio_cues,
# is substantial JSON. The previous hardcoded value of 2048 was too low:
# the kc/kilo-auto/free route on OmniRoute reported finish_reason=length
# and returned content=null (no usable story). 4096 gives enough headroom
# for complete JSON output while avoiding wasteful over-allocation.
#
# Only max_tokens is sent (not max_completion_tokens) because the route
# accepts max_tokens -- a 400 for an unknown parameter would surface
# differently from finish_reason=length.
MAX_OUTPUT_TOKENS = 4096

# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class StoryGenerationRequest(BaseModel):
    """Parameters for generating a story from a premise.

    ``project_id`` is intentionally absent: project association belongs to the
    save workflow, not generation.
    """

    premise: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="User's story premise.",
    )
    language: str = Field(
        default="en",
        description="Dialogue language: en | fil | mixed",
    )
    target_duration_seconds: int = Field(
        default=60,
        ge=30,
        le=300,
        description="Target total story duration in seconds.",
    )
    scene_count: int = Field(
        default=6,
        ge=5,
        le=8,
        description="Number of scenes to generate (5-8).",
    )


class GeneratedScene(BaseModel):
    """A single generated scene (matches backend SceneResponse shape, minus DB fields)."""

    scene_number: int = Field(..., ge=1, le=8, description="1-based scene number.")
    order_index: int = Field(..., ge=0, description="Authoritative sort key.")
    title: str = Field(..., min_length=1, max_length=255, description="Scene title.")
    description: Optional[str] = Field(
        None, description="Scene summary."
    )
    dialogue_en: Optional[List[str]] = Field(
        None, description="English dialogue lines."
    )
    dialogue_filipino: Optional[List[str]] = Field(
        None, description="Filipino dialogue lines."
    )
    duration_seconds: Optional[int] = Field(
        None, ge=0, description="Scene duration in seconds."
    )
    visual_prompt: Optional[str] = Field(
        None, description="Prompt for AI video generation."
    )
    audio_cues: Optional[str] = Field(
        None, description="Cues for voice/sound generation."
    )
    status: str = Field(
        default="pending", description="Scene status: pending | completed."
    )


class GeneratedStory(BaseModel):
    """A complete generated story with its scenes."""

    title: str = Field(..., min_length=1, max_length=255, description="Story title.")
    hook: Optional[str] = Field(None, description="One-sentence story hook.")
    theme: Optional[str] = Field(None, max_length=100, description="Story theme/tone.")
    language: str = Field(
        ..., description="Primary dialogue language: en | fil | mixed"
    )
    estimated_duration_seconds: int = Field(
        ..., ge=0, description="Target story duration in seconds."
    )
    scenes: List[GeneratedScene] = Field(
        ..., description="Generated scenes, 1..8 items."
    )

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        allowed = {"en", "fil", "mixed"}
        if v not in allowed:
            raise ValueError(f"language must be one of {sorted(allowed)}, got {v!r}")
        return v

    @model_validator(mode="after")
    def _validate_scenes(self) -> "GeneratedStory":
        """Validate scene numbering, ordering, and duration totals."""
        scenes = self.scenes
        if not scenes:
            raise ValueError("story must contain at least one scene")

        scene_numbers = [s.scene_number for s in scenes]
        order_indices = [s.order_index for s in scenes]

        # Scene numbers must be unique and 1..N
        if sorted(scene_numbers) != list(range(1, len(scenes) + 1)):
            raise ValueError(
                f"scene_number values must be 1..{len(scenes)}, got {sorted(scene_numbers)}"
            )

        # Order indices must be unique
        if len(set(order_indices)) != len(order_indices):
            raise ValueError("order_index values must be unique")

        # Positive durations
        for s in scenes:
            if s.duration_seconds is not None and s.duration_seconds < 0:
                raise ValueError(
                    f"scene {s.scene_number} has negative duration {s.duration_seconds}"
                )

        # Duration total approximately matches target (within 25% tolerance)
        total = sum(s.duration_seconds or 0 for s in scenes)
        if self.estimated_duration_seconds > 0:
            tolerance = self.estimated_duration_seconds * 0.25
            if abs(total - self.estimated_duration_seconds) > tolerance:
                raise ValueError(
                    f"scene durations sum to {total}s, which deviates from "
                    f"target {self.estimated_duration_seconds}s by more than 25%"
                )

        # Language-appropriate dialogue presence
        if self.language in {"en", "mixed"}:
            has_en = any(s.dialogue_en for s in scenes)
            if not has_en:
                raise ValueError(
                    "language 'en' or 'mixed' requires dialogue_en in at least one scene"
                )
        if self.language in {"fil", "mixed"}:
            has_fil = any(s.dialogue_filipino for s in scenes)
            if not has_fil:
                raise ValueError(
                    "language 'fil' or 'mixed' requires dialogue_filipino in at least one scene"
                )

        return self


class StoryGenerationResponse(GeneratedStory):
    """Top-level response from the story generation service."""


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_TEMPLATE = """
You are an expert storyteller for Roblox-inspired short-form video content.
Generate an original, emotionally resonant story from the user's premise.

Requirements:
- Original Roblox-inspired storytelling (blocks, avatars, imaginative worlds).
- A compelling opening hook.
- A coherent beginning, middle, and ending.
- Emotional character interactions and meaningful conflict.
- Exactly {scene_count} scenes (no more, no fewer).
- Dialogue appropriate to the selected language ({language}):
  * en: English dialogue lines
  * fil: Filipino/Tagalog dialogue lines
  * mixed: both English and Filipino dialogue lines
- Scene durations (in seconds) that add up to approximately {target_duration_seconds} seconds total.
- Each scene needs a useful visual_prompt for future AI video generation.
- Each scene needs audio_cues for music and sound effects.

Output a single JSON object with this exact schema:
{{
  "title": "string (1-255 chars)",
  "hook": "string or null",
  "theme": "string or null (max 100 chars)",
  "language": "en | fil | mixed",
  "estimated_duration_seconds": integer,
  "scenes": [
    {{
      "scene_number": integer (1-based, unique, 1..N),
      "order_index": integer (unique sort key, 0-based),
      "title": "string (1-255 chars)",
      "description": "string or null",
      "dialogue_en": ["string", ...] or null,
      "dialogue_filipino": ["string", ...] or null,
      "duration_seconds": integer or null (>= 0),
      "visual_prompt": "string or null",
      "audio_cues": "string or null",
      "status": "pending"
    }}
  ]
}}

Rules:
- Return ONLY valid JSON. No markdown fences, no explanations, no extra text.
- scene_number values must be exactly 1 through {scene_count}.
- order_index values must be unique (0-based).
- duration_seconds values must be >= 0 and sum close to {target_duration_seconds}.
- If language is "en" or "mixed", populate dialogue_en in at least one scene.
- If language is "fil" or "mixed", populate dialogue_filipino in at least one scene.
- Do not include a "synopsis" field.
- Do not invent fields outside the schema above.

JSON formatting:
- Output ONE valid JSON object only — no Markdown fences, no explanations, no extra text before or after.
- Use double quotes for ALL property names and string values. Never use single quotes or unquoted keys.
- Never use trailing commas (after the last item in an array or object), comments (// or /* */), or unquoted keys.
- Escape double quotes, backslashes, and newline characters inside strings using valid JSON escaping (\" \\ \\n).
- dialogue_en and dialogue_filipino must always be arrays of strings or null, following the schema above.
- audio_cues must be a single string or null — never an array.
- Use null for optional fields when appropriate; never invent placeholder syntax.
- Include every required field and exactly {scene_count} scenes.

Example (valid JSON):
{{
  "title": "The Lost Block",
  "hook": "An avatar searches for a missing block.",
  "theme": "adventure",
  "language": "en",
  "estimated_duration_seconds": 30,
  "scenes": [
    {{
      "scene_number": 1,
      "order_index": 0,
      "title": "The Beginning",
      "description": null,
      "dialogue_en": ["She said \\"hello\\" to the block."],
      "dialogue_filipino": null,
      "duration_seconds": 15,
      "visual_prompt": "A blocky avatar in a bright world",
      "audio_cues": "soft mystery music",
      "status": "pending"
    }}
  ]
}}
"""


# ---------------------------------------------------------------------------
# JSON extraction helpers
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)\n\s*```", re.DOTALL | re.IGNORECASE)


def _extract_json(content: str) -> str:
    """Extract a JSON object from AI output, stripping Markdown code fences if present.

    Raises AIResponseError if no parseable JSON object can be found.
    """
    # Try to find a fenced JSON block first.
    match = _FENCE_RE.search(content)
    if match:
        return match.group(1).strip()

    # Otherwise, try to find the first balanced { ... } block.
    start = content.find("{")
    if start == -1:
        raise AIResponseError("AI response contains no JSON object.")

    # Walk forward to find the matching closing brace.
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(content)):
        ch = content[i]
        if escape:
            escape = False
            continue
        if in_string:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return content[start : i + 1]

    raise AIResponseError("AI response contains an incomplete JSON object.")


def _json_error_category(exc: AIResponseError, finish_reason: Optional[str] = None) -> str:
    """Categorize a JSON parse failure.

    The provider's ``finish_reason`` is the authoritative signal when available:

    * ``length``   → ``incomplete_json``   (output was truncated by the token limit)
    * ``stop``     → ``malformed_json``    (provider finished normally but content is invalid JSON)
    * unknown/missing → conservative classification from the exception message;
      never claims truncation unless the message itself says so.

    Returns a short, stable category label suitable for log output.
    Never includes prompt or story content.
    """
    # Trust the provider's finish_reason first: it tells us *why* generation
    # stopped, independent of what the parser did with the content.
    if finish_reason is not None:
        reason = finish_reason.strip().lower()
        if reason == "length":
            return "incomplete_json"
        if reason == "stop":
            return "malformed_json"
        # Any other finish reason (content_filter, tool_calls, etc.): do not
        # guess; fall through to message-based classification below.

    msg = str(exc).lower()
    if "incomplete json object" in msg:
        return "incomplete_json"
    if "no json object" in msg:
        return "no_json_object"
    if "malformed json" in msg:
        return "malformed_json"
    if "is not an object" in msg and "scene" in msg:
        return "scene_not_a_json_object"
    if "is not an object" in msg:
        return "not_a_json_object"
    if "missing required fields" in msg and "scene" in msg:
        return "scene_missing_required_fields"
    if "missing required fields" in msg:
        return "missing_required_fields"
    if "scenes" in msg and "requested" in msg:
        return "scene_count_mismatch"
    if "failed validation" in msg:
        return "validation_failed"
    return "unknown"


def _json_error_position(exc: AIResponseError) -> Optional[int]:
    """Extract the JSON error character position, if available from the cause.

    Returns ``None`` when the underlying cause is not a ``json.JSONDecodeError``
    or when no position information is available.
    """
    cause = getattr(exc, "__cause__", None)
    if isinstance(cause, json.JSONDecodeError):
        return cause.pos
    return None


def _parse_generated_story(raw: str, request: StoryGenerationRequest) -> StoryGenerationResponse:
    """Parse and validate the AI-generated story JSON.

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

    # Validate required top-level fields are present.
    required = ["title", "language", "estimated_duration_seconds", "scenes"]
    missing = [f for f in required if f not in data]
    if missing:
        raise AIResponseError(
            f"AI response missing required fields: {', '.join(missing)}"
        )

    # Validate scene count matches request.
    scenes = data.get("scenes")
    if not isinstance(scenes, list):
        raise AIResponseError("AI response 'scenes' is not a list.")
    if len(scenes) != request.scene_count:
        raise AIResponseError(
            f"AI returned {len(scenes)} scenes, requested {request.scene_count}."
        )

    # Validate scene-level required fields.
    scene_required = [
        "scene_number",
        "order_index",
        "title",
    ]
    for idx, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            raise AIResponseError(f"Scene at index {idx} is not an object.")
        missing_scene = [f for f in scene_required if f not in scene]
        if missing_scene:
            raise AIResponseError(
                f"Scene {idx} missing required fields: {', '.join(missing_scene)}"
            )

    try:
        story = StoryGenerationResponse.model_validate(data)
    except Exception as exc:
        raise AIResponseError(f"AI response failed validation: {exc}") from exc

    return story


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def generate_story(
    request: StoryGenerationRequest,
) -> StoryGenerationResponse:
    """Generate a story with scenes from a premise using the OmniRoute AI client.

    Args:
        request: StoryGenerationRequest with premise, language, target duration,
            and scene count.

    Returns:
        StoryGenerationResponse with the generated story and scenes.

    Raises:
        AIConfigurationError: if the AI client is not configured.
        AIConnectionError: if the provider cannot be reached.
        AITimeoutError: if the request times out.
        AIProviderError: if the provider returns a non-success status.
        AIResponseError: if the generated content is malformed or invalid.
    """
    logger.debug(
        "generate_story: entry premise_len=%d language=%s scene_count=%d target_duration=%d",
        len(request.premise),
        request.language,
        request.scene_count,
        request.target_duration_seconds,
    )

    client = get_ai_client()  # raises AIConfigurationError if not initialized

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(
        scene_count=request.scene_count,
        language=request.language,
        target_duration_seconds=request.target_duration_seconds,
    )

    messages = [
        AIChatMessage(role="system", content=system_prompt),
        AIChatMessage(
            role="user",
            content=f"Premise: {request.premise}",
        ),
    ]

    ai_request = AIChatRequest(
        messages=messages,
        temperature=0.8,
        max_tokens=MAX_OUTPUT_TOKENS,
    )

    try:
        ai_response = await client.chat_completion(ai_request)
    except (AIConfigurationError, AIConnectionError, AITimeoutError, AIProviderError):
        # Propagate provider-level exceptions unchanged; never expose keys/headers.
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise AIResponseError(f"Unexpected AI client error: {exc}") from exc

    content = ai_response.first_content

    # Check for a provider refusal before treating as empty content.
    # A refusal is a structurally valid response where the model declined
    # to answer (content=None + refusal set). It must not be treated as a
    # valid story, and the refusal reason must never be surfaced to the
    # frontend.
    if ai_response.choices:
        first_message = ai_response.choices[0].message
        if first_message.refusal:
            raise AIResponseError(
                "AI provider refused the story generation request."
            )

    if not content:
        # Sanitized diagnostics: capture provider response shape when content
        # is empty/null, without logging content, refusal text, or secrets.
        # Values are embedded in the message string so they appear regardless
        # of log formatter configuration (no reliance on `extra` fields).
        first_choice = ai_response.choices[0] if ai_response.choices else None
        first_message = first_choice.message if first_choice is not None else None
        refusal = getattr(first_message, "refusal", None)
        content_type = type(content).__name__
        logger.warning(
            "AI provider returned an empty response: "
            "choices=%d has_message=%s message_role=%s content_type=%s "
            "content_is_null=%s content_length=%d refusal_is_null=%s "
            "finish_reason=%s model=%s",
            len(ai_response.choices),
            first_message is not None,
            getattr(first_message, "role", None),
            content_type,
            content is None,
            len(content) if isinstance(content, str) else 0,
            refusal is None,
            getattr(first_choice, "finish_reason", None),
            ai_response.model,
        )
        raise AIResponseError("AI provider returned an empty response.")

    logger.debug(
        "generate_story: content_received content_type=%s content_length=%d",
        type(content).__name__,
        len(content) if isinstance(content, str) else 0,
    )

    # Parse and validate the story. On any JSON/validation failure, log
    # sanitized diagnostics (finish_reason, content_length, model, token usage,
    # error category, error position) before propagating the error. Never log
    # story content, prompts, API keys, or authorization headers.
    first_choice = ai_response.choices[0] if ai_response.choices else None
    usage = getattr(ai_response, "usage", None) or {}
    completion_tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    total_tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
    try:
        return _parse_generated_story(content, request)
    except AIResponseError as exc:
        finish_reason = getattr(first_choice, "finish_reason", None)
        logger.warning(
            "AI story generation failed JSON validation: "
            "finish_reason=%s content_length=%d model=%s "
            "completion_tokens=%s total_tokens=%s "
            "json_error_category=%s json_error_position=%s",
            finish_reason,
            len(content) if isinstance(content, str) else 0,
            ai_response.model,
            completion_tokens,
            total_tokens,
            _json_error_category(exc, finish_reason),
            _json_error_position(exc),
        )
        raise