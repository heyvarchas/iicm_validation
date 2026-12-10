from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager
from app.database.base import Base
from app.models.stage2 import FileRenameOperation, RenameStatus, Stage2Run
from app.models.submission import FileOperation, Submission, SubmissionFile
from app.processing.inspection.file_inspector import compute_sha256
from app.processing.naming_convention import (
    ComplianceIssue,
    NamingConventionConfig,
    NamingConventionValidator,
    OFFICIAL_EVENT_CODES,
    RenameCandidateInput,
    Stage2Renamer,
    persist_rename_audit,
)


@pytest.mark.parametrize(
    "competition_id,expected_event_code,expected_iit_code,is_temp,orig_name,expected_final",
    [
        ("photoshop_battle", "PSB", "47", False, "final.psd", "47_PSB_final.psd"),
        ("photoshop_battle", "PSB", "47", False, "screenshot_01.png", "47_PSB_screenshot_01.png"),
        ("photoshop_battle", "PSB", "47", False, "writeup.pdf", "47_PSB_writeup.pdf"),
        ("design_marathon", "DM", "37", True, "poster_draft.psd", "37_DM_poster_draft.psd"),
        ("3d_animation_competition", "O3DA", "47", False, "animation_final.mp4", "47_O3DA_animation_final.mp4"),
        ("3d_sculpting_battle", "3DS", "37", True, "render_front.png", "37_3DS_render_front.png"),
        ("graphic_design_competition", "OGD", "47", False, "brand_kit.jpeg", "47_OGD_brand_kit.jpeg"),
    ],
)
def test_all_five_competition_mappings_and_prefix_rules(
    competition_id: str,
    expected_event_code: str,
    expected_iit_code: str,
    is_temp: bool,
    orig_name: str,
    expected_final: str,
) -> None:
    cfg = NamingConventionConfig(
        Settings(
            iit_code="47",
            temporary_iit_code="37",
            iit_code_status="confirmed",
            temporary_iit_code_competitions="design_marathon,3d_sculpting_battle",
        )
    )
    assert cfg.get_event_code(competition_id) == expected_event_code
    assignment = cfg.resolve_iit_code(competition_id)
    assert assignment.iit_code == expected_iit_code
    assert assignment.is_temporary is is_temp

    validator = NamingConventionValidator()
    res = validator.validate(
        orig_name,
        expected_iit_code=assignment.iit_code,
        expected_event_code=expected_event_code,
    )
    assert res.is_compliant is False
    assert res.compliance_issue == ComplianceIssue.MISSING_PREFIX
    assert res.proposed_filename == expected_final


def test_validator_handles_compliant_wrong_iit_wrong_event_unicode_multidot_and_no_ext() -> None:
    validator = NamingConventionValidator()

    # Exact compliant filename stays unchanged
    ok = validator.validate("47_PSB_final.psd", expected_iit_code="47", expected_event_code="PSB")
    assert ok.is_compliant is True
    assert ok.compliance_issue == ComplianceIssue.COMPLIANT
    assert ok.proposed_filename == "47_PSB_final.psd"

    # Re-validating already renamed filename never double-prefixes
    ok_again = validator.validate(
        ok.proposed_filename, expected_iit_code="47", expected_event_code="PSB"
    )
    assert ok_again.is_compliant is True
    assert ok_again.proposed_filename == "47_PSB_final.psd"
    assert not ok_again.proposed_filename.startswith("47_PSB_47_PSB_")

    # Incorrect IIT code
    wrong_iit = validator.validate(
        "12_PSB_final.psd", expected_iit_code="47", expected_event_code="PSB"
    )
    assert wrong_iit.is_compliant is False
    assert wrong_iit.compliance_issue == ComplianceIssue.INCORRECT_IIT_CODE
    assert wrong_iit.detected_iit_code == "12"
    assert wrong_iit.proposed_filename == "47_PSB_12_PSB_final.psd"

    # Incorrect event code
    wrong_event = validator.validate(
        "47_DM_final.psd", expected_iit_code="47", expected_event_code="PSB"
    )
    assert wrong_event.is_compliant is False
    assert wrong_event.compliance_issue == ComplianceIssue.INCORRECT_EVENT_CODE
    assert wrong_event.detected_event_code == "DM"
    assert wrong_event.proposed_filename == "47_PSB_47_DM_final.psd"

    # Unicode filename preserved verbatim
    uni = validator.validate(
        "डिज़ाइन_café_फाइल.png", expected_iit_code="47", expected_event_code="OGD"
    )
    assert uni.proposed_filename == "47_OGD_डिज़ाइन_café_फाइल.png"

    # Multi-dot filename preserved verbatim
    dots = validator.validate(
        "render.v2.final.highres.png", expected_iit_code="47", expected_event_code="3DS"
    )
    assert dots.proposed_filename == "47_3DS_render.v2.final.highres.png"

    # File with no extension preserved verbatim
    no_ext = validator.validate("README", expected_iit_code="47", expected_event_code="PSB")
    assert no_ext.proposed_filename == "47_PSB_README"


def test_fixed_temporary_iit_code_37_never_random_persists_and_replaceable() -> None:
    temp_settings = Settings(
        iit_code="47",
        temporary_iit_code="37",
        iit_code_status="confirmed",
        temporary_iit_code_competitions="design_marathon",
    )
    cfg = NamingConventionConfig(temp_settings)

    # Online events use confirmed 47
    for online_comp in ("3d_animation_competition", "graphic_design_competition"):
        assigned = cfg.resolve_iit_code(online_comp)
        assert assigned.iit_code == "47"
        assert assigned.is_temporary is False

    # Established offline event Design Marathon uses fixed temporary code 37 (never random!)
    dm_first = cfg.resolve_iit_code("design_marathon")
    dm_second = cfg.resolve_iit_code("design_marathon")
    assert dm_first.iit_code == "37"
    assert dm_second.iit_code == "37"
    assert dm_first.is_temporary is True
    assert dm_first.source == "configured_temporary"
    assert "TEMPORARY" in dm_first.note

    # Persisted temporary code reuses exact same code across Stage 2 reruns
    dm_reused = cfg.resolve_iit_code(
        "design_marathon", existing_temporary_code=dm_first.iit_code
    )
    assert dm_reused.iit_code == "37"
    assert dm_reused.is_temporary is True
    assert dm_reused.source == "reused_temporary"

    # Later replacing 37 via competition override switches to confirmed without code changes
    override_settings = Settings(
        iit_code="47",
        temporary_iit_code="37",
        temporary_iit_code_competitions="design_marathon",
        competition_iit_codes="design_marathon:52",
    )
    cfg_confirmed = NamingConventionConfig(override_settings)
    dm_confirmed = cfg_confirmed.resolve_iit_code(
        "design_marathon", existing_temporary_code=dm_first.iit_code
    )
    assert dm_confirmed.iit_code == "52"
    assert dm_confirmed.is_temporary is False
    assert dm_confirmed.source == "competition_override"


def test_renamer_idempotency_nested_dirs_collisions_and_immutability(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    dirs = storage.ensure_submission_directories("sub_naming_test01")
    stage1_dir = dirs["stage1"]
    stage2_dir = dirs["stage2"]

    # Create source files across directories, including a direct collision pair:
    # `final.psd` + `47_PSB_final.psd`, Unicode, multi-dot, and no-extension file!
    files_spec = {
        "final.psd": b"8BPS-new-file-content",
        "47_PSB_final.psd": b"8BPS-already-prefixed-content",
        "screenshots/day1/shot.01.v2.png": b"PNG-shot-1",
        "docs/README": b"plain readme content",
        "refs/डिज़ाइन.jpg": b"JPG-unicode-content",
    }
    candidates: list[RenameCandidateInput] = []
    orig_hashes: dict[str, str] = {}
    for idx, (rel, data) in enumerate(files_spec.items(), start=1):
        disk = stage1_dir / rel
        disk.parent.mkdir(parents=True, exist_ok=True)
        disk.write_bytes(data)
        orig_hashes[rel] = compute_sha256(disk)
        candidates.append(
            RenameCandidateInput(
                file_id=f"fil_{idx}",
                original_path=rel,
                original_filename=Path(rel).name,
                source_relative_path=rel,
                source_absolute_path=disk,
                included_in_download=True,
                source_sha256=orig_hashes[rel],
            )
        )

    renamer = Stage2Renamer(
        storage=storage,
        config=NamingConventionConfig(Settings(iit_code="47")),
    )
    first = renamer.process_files(
        competition_id="photoshop_battle",
        candidates=candidates,
        target_dir=stage2_dir,
    )

    assert first.total_files_inspected == 5
    assert first.already_compliant_files == 1
    assert first.renamed_files == 4
    assert first.failed_renames == 0
    assert first.collision_count == 1

    by_orig = {o.original_path: o for o in first.outcomes}
    # Already-prefixed keeps exact name without overwriting
    assert by_orig["47_PSB_final.psd"].final_path == "47_PSB_final.psd"
    assert by_orig["47_PSB_final.psd"].status == RenameStatus.ALREADY_COMPLIANT
    # Colliding `final.psd` gets deterministic conflict suffix preserving `.psd` extension
    assert by_orig["final.psd"].collision_detected is True
    assert by_orig["final.psd"].final_path == "47_PSB_final__conflict_2.psd"
    assert by_orig["final.psd"].status == RenameStatus.RENAMED_WITH_COLLISION_SUFFIX
    # Nested directory structure preserved unchanged (directories NOT renamed!)
    assert (
        by_orig["screenshots/day1/shot.01.v2.png"].final_path
        == "screenshots/day1/47_PSB_shot.01.v2.png"
    )
    assert by_orig["docs/README"].final_path == "docs/47_PSB_README"
    assert by_orig["refs/डिज़ाइन.jpg"].final_path == "refs/47_PSB_डिज़ाइन.jpg"

    # Both files exist on disk with untouched bytes (no overwrite!)
    assert (stage2_dir / "47_PSB_final.psd").read_bytes() == b"8BPS-already-prefixed-content"
    assert (stage2_dir / "47_PSB_final__conflict_2.psd").read_bytes() == b"8BPS-new-file-content"

    # Stage 1 originals remain completely untouched
    for rel, expected_sha in orig_hashes.items():
        assert compute_sha256(stage1_dir / rel) == expected_sha

    # Repeated Stage 2 execution on the Stage 2 outputs is 100% idempotent
    second_inputs = [
        RenameCandidateInput(
            file_id=o.file_id,
            original_path=o.original_path,
            original_filename=o.original_filename,
            source_relative_path=o.final_path,
            source_absolute_path=stage2_dir / o.final_path,  # type: ignore[operator]
            included_in_download=True,
            source_sha256=o.final_sha256,
        )
        for o in first.outcomes
    ]
    second = renamer.process_files(
        competition_id="photoshop_battle",
        candidates=second_inputs,
        target_dir=stage2_dir,
    )
    assert second.already_compliant_files == 5
    assert second.renamed_files == 0
    assert second.collision_count == 0
    for o in second.outcomes:
        assert o.final_filename is not None
        assert not o.final_filename.startswith("47_PSB_47_PSB_")


def test_audit_persistence_records_rename_and_stage2_file_operations(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    dirs = storage.ensure_submission_directories("sub_audit_01")
    src = dirs["stage1"] / "render_front.png"
    src.write_bytes(b"fake-png-bytes")

    db = SessionLocal()
    try:
        sub = Submission(
            id="sub_audit_01",
            competition_id="3d_sculpting_battle",
            competition_name="3D Sculpting",
            original_filename="entry.zip",
            upload_mode="zip",
            status="completed",
            original_storage_path="uploads/sub_audit_01/original",
            processed_storage_path="processed/sub_audit_01/stage1",
        )
        sf = SubmissionFile(
            id="fil_audit_01",
            submission_id=sub.id,
            original_path="render_front.png",
            original_filename="render_front.png",
            original_extension=".png",
            sha256=compute_sha256(src),
            processed_path="render_front.png",
            processed_filename="render_front.png",
            included_in_download=True,
        )
        s2_run = Stage2Run(
            submission_id=sub.id,
            competition_id=sub.competition_id,
            event_code=OFFICIAL_EVENT_CODES[sub.competition_id],
            iit_code="37",
            is_temporary_iit_code=True,
            iit_code_source="configured_temporary",
        )
        db.add_all([sub, sf, s2_run])
        db.flush()

        renamer = Stage2Renamer(
            storage=storage,
            config=NamingConventionConfig(
                Settings(
                    iit_code="47",
                    temporary_iit_code="37",
                    temporary_iit_code_competitions="3d_sculpting_battle",
                )
            ),
        )
        batch = renamer.process_files(
            competition_id=sub.competition_id,
            candidates=[
                RenameCandidateInput(
                    file_id=sf.id,
                    original_path=sf.original_path,
                    original_filename=sf.original_filename,
                    source_relative_path="render_front.png",
                    source_absolute_path=src,
                    included_in_download=True,
                )
            ],
            target_dir=dirs["stage2"],
            existing_temporary_code="37",
        )
        records = persist_rename_audit(
            db,
            submission_id=sub.id,
            stage2_run=s2_run,
            batch_result=batch,
        )
        db.commit()

        assert len(records) == 1
        ren = db.scalars(select(FileRenameOperation)).one()
        assert ren.final_filename == "37_3DS_render_front.png"
        assert ren.is_temporary_iit_code is True
        assert ren.rename_occurred is True

        ops = list(db.scalars(select(FileOperation).where(FileOperation.stage == "stage2")).all())
        assert len(ops) == 1
        assert ops[0].operation_type == "naming_renamed"
        assert ops[0].resulting_filename == "37_3DS_render_front.png"
    finally:
        db.close()
        engine.dispose()
