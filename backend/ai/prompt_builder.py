"""Prompt builder for scene keyframe image generation.

Constructs a detailed prompt from scene description, assigned characters,
environment, and a consistent visual style for Roblox storytelling.
"""

from __future__ import annotations

from typing import List, Optional

try:
    from . import models  # type: ignore
except ImportError:
    import models  # type: ignore


def build_scene_keyframe_prompt(
    scene: "models.Scene",
    characters: Optional[List["models.Character"]] = None,
    environment: Optional["models.Environment"] = None,
    style_suffix: str = "Roblox-style 3D render, cinematic lighting, high quality, vertical portrait composition",
) -> str:
    """Build an image generation prompt from scene context.

    Args:
        scene: The scene to generate a keyframe for.
        characters: Characters assigned to the scene (optional).
        environment: Environment assigned to the scene (optional).
        style_suffix: Consistent visual style appended to every prompt.

    Returns:
        A detailed prompt string for image generation.
    """
    parts: list[str] = []

    # Scene description
    if scene.description:
        parts.append(f"Scene: {scene.description}")
    if scene.title:
        parts.append(f"Title: {scene.title}")
    if scene.visual_prompt:
        parts.append(f"Visual direction: {scene.visual_prompt}")

    # Characters
    if characters:
        char_parts = []
        for c in characters:
            desc = c.visual_description or c.description or c.name
            char_parts.append(f"{c.name} ({desc})")
        parts.append("Characters: " + "; ".join(char_parts))

    # Environment
    if environment:
        env_desc = environment.visual_description or environment.description or environment.name
        parts.append(f"Environment: {environment.name} ({env_desc})")

    # Style
    parts.append(style_suffix)

    return ". ".join(parts) + "."


def collect_reference_images(
    characters: Optional[List["models.Character"]] = None,
    environment: Optional["models.Environment"] = None,
) -> list[bytes]:
    """Collect primary reference image bytes for characters and environment.

    Reads the primary reference image file for each character/environment
    from disk via storage.resolve_relative_path. Returns a list of raw image
    bytes. Missing or unreadable files are silently skipped.

    Args:
        characters: Characters to collect references for.
        environment: Environment to collect references for.

    Returns:
        List of raw image bytes (PNG/JPEG/WebP).
    """
    import os
    from pathlib import Path

    try:
        from storage import resolve_relative_path
    except ImportError:
        from backend.storage import resolve_relative_path

    images: list[bytes] = []

    def _read_primary(refs):
        for ref in refs:
            if ref.is_primary:
                try:
                    path = resolve_relative_path(ref.file_path)
                    if path.is_file():
                        return path.read_bytes()
                except Exception:
                    pass
        # Fall back to first reference if no primary
        for ref in refs:
            try:
                path = resolve_relative_path(ref.file_path)
                if path.is_file():
                    return path.read_bytes()
            except Exception:
                pass
        return None

    if characters:
        for c in characters:
            if c.references:
                data = _read_primary(c.references)
                if data:
                    images.append(data)

    if environment and environment.references:
        data = _read_primary(environment.references)
        if data:
            images.append(data)

    return images
