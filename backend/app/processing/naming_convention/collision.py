from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass(frozen=True)
class CollisionResolution:
    """Resolved destination path after safe, deterministic collision avoidance."""

    final_relative_path: str
    final_filename: str
    collision_detected: bool
    resolution_note: str | None = None


def _split_stem_and_extension(filename: str) -> tuple[str, str]:
    """
    Split a filename into (stem, last_extension) while accurately handling:
    - Files with no extension (`README` -> `('README', '')`)
    - Hidden files without extension (`.gitignore` -> `('.gitignore', '')`)
    - Multi-dot filenames (`render.v2.final.png` -> `('render.v2.final', '.png')`)
    """
    posix = PurePosixPath(filename)
    suffix = posix.suffix
    if not suffix:
        return filename, ""
    stem = filename[: -len(suffix)]
    return stem, suffix


class CollisionResolver:
    """
    Tracks reserved destination paths (case-insensitively to stay portable across
    macOS/Windows ZIP extraction tools) and safely disambiguates filename collisions
    without ever silently overwriting another file.
    """

    def __init__(self) -> None:
        self._reserved_lower: dict[str, str] = {}

    def reserve_exact(self, relative_posix_path: str) -> CollisionResolution:
        """Reserve a path if unused; otherwise generate a collision-safe sibling name."""
        key = relative_posix_path.lower()
        if key not in self._reserved_lower:
            self._reserved_lower[key] = relative_posix_path
            return CollisionResolution(
                final_relative_path=relative_posix_path,
                final_filename=PurePosixPath(relative_posix_path).name,
                collision_detected=False,
                resolution_note=None,
            )

        existing = self._reserved_lower[key]
        posix = PurePosixPath(relative_posix_path)
        parent = posix.parent
        stem, ext = _split_stem_and_extension(posix.name)

        counter = 2
        while True:
            candidate_name = f"{stem}__conflict_{counter}{ext}"
            candidate_rel = (
                (parent / candidate_name).as_posix()
                if str(parent) != "."
                else candidate_name
            )
            if candidate_rel.lower() not in self._reserved_lower:
                self._reserved_lower[candidate_rel.lower()] = candidate_rel
                return CollisionResolution(
                    final_relative_path=candidate_rel,
                    final_filename=candidate_name,
                    collision_detected=True,
                    resolution_note=(
                        f"Target path '{relative_posix_path}' collided with already-claimed "
                        f"path '{existing}'. Safely renamed to '{candidate_rel}' without overwriting."
                    ),
                )
            counter += 1
