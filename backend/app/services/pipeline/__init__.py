"""
Processing pipeline package boundary.

Future iterations will implement three independently testable stage modules here:
- Stage 1: Format validation & automatic conversion
- Stage 2: Filename validation, automatic renaming & reverse-image references
- Stage 3: File-specific AI-generation likelihood assessment

No stage processing logic is implemented in Itch 1.
"""

from typing import Protocol


class PipelineStage(Protocol):
    """Contract that future independent pipeline stage modules will satisfy."""

    stage_number: int
    stage_name: str
