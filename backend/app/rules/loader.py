from pathlib import Path

from pydantic import ValidationError
import yaml

from app.rules.models import CompetitionConfig
from app.rules.validator import CompetitionValidationError, validate_competition_config


DEFAULT_COMPETITIONS_DIR = Path(__file__).resolve().parent / "competitions"

EXPECTED_COMPETITION_ORDER: tuple[str, ...] = (
    "photoshop_battle",
    "3d_sculpting_battle",
    "graphic_design_competition",
    "3d_animation_competition",
    "design_marathon",
)


def load_competition_file(path: Path) -> CompetitionConfig:
    """Load, schema-parse, and semantically validate a single YAML competition file."""
    with path.open("r", encoding="utf-8") as handle:
        raw_data = yaml.safe_load(handle)

    if not isinstance(raw_data, dict):
        raise ValueError(f"Competition config '{path.name}' must be a YAML mapping.")

    config = CompetitionConfig.model_validate(raw_data)
    errors = validate_competition_config(config)
    if errors:
        raise CompetitionValidationError(config.competition_id, errors)
    return config


def load_all_competitions(
    competitions_dir: Path | None = None,
) -> tuple[dict[str, CompetitionConfig], dict[str, list[str]]]:
    """
    Load all YAML competition configurations from `competitions_dir`.

    Returns:
        (loaded_configs, load_errors_by_source)
        Preserves canonical competition ordering where possible.
    """
    directory = competitions_dir or DEFAULT_COMPETITIONS_DIR
    loaded: dict[str, CompetitionConfig] = {}
    errors: dict[str, list[str]] = {}

    if not directory.is_dir():
        errors["_directory"] = [f"Competitions directory not found: {directory}"]
        return loaded, errors

    yaml_files = sorted(
        [*directory.glob("*.yaml"), *directory.glob("*.yml")],
        key=lambda p: p.name,
    )

    if not yaml_files:
        errors["_directory"] = [f"No YAML rule files found in {directory}"]
        return loaded, errors

    unordered: dict[str, CompetitionConfig] = {}
    for file_path in yaml_files:
        try:
            config = load_competition_file(file_path)
        except CompetitionValidationError as exc:
            errors[file_path.stem] = exc.errors
            continue
        except ValidationError as exc:
            errors[file_path.stem] = [
                f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            ]
            continue
        except Exception as exc:  # noqa: BLE001
            errors[file_path.stem] = [str(exc)]
            continue

        if config.competition_id in unordered:
            errors[config.competition_id] = [
                f"Duplicate competition_id '{config.competition_id}' across YAML files"
            ]
            continue
        unordered[config.competition_id] = config

    # Arrange in canonical Digital Arts Cup rulebook order, followed by any future additions
    for comp_id in EXPECTED_COMPETITION_ORDER:
        if comp_id in unordered:
            loaded[comp_id] = unordered.pop(comp_id)
    for comp_id in sorted(unordered):
        loaded[comp_id] = unordered[comp_id]

    return loaded, errors
