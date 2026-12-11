from datetime import datetime, timezone
import hashlib
import io
from pathlib import Path
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager, get_storage_manager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.models.evidence import EvidenceAuditLog, OrganizerEvidence, OrganizerTimestampRecord
from app.models.submission import Submission, SubmissionFile, SubmissionStatus
from app.processing.evidence.timestamps import parse_timestamp_preserving_timezone


def _make_png(seed_color: tuple[int, int, int] = (40, 120, 200), size: tuple[int, int] = (96, 96)) -> bytes:
    img = Image.new("RGB", size, color=seed_color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_xlsx_bytes(headers: list[str], rows: list[list[object]]) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _setup_test_client(tmp_path: Path):
    db_path = tmp_path / "itch7_unit.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    return TestClient(app), TestSession, storage


def _teardown_test_client():
    app.dependency_overrides.clear()


def _seed_submission(
    session_factory,
    *,
    submission_id: str,
    competition_id: str,
    competition_name: str,
    original_filename: str = "team_47_entry.zip",
    participant_id: str | None = None,
    filenames: list[str] | None = None,
) -> Submission:
    db = session_factory()
    try:
        sub = Submission(
            id=submission_id,
            competition_id=competition_id,
            competition_name=competition_name,
            original_filename=original_filename,
            upload_mode="zip",
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path=f"uploads/{submission_id}/original",
            processed_storage_path=f"processed/{submission_id}/stage1",
            metadata_json={"participant_id": participant_id} if participant_id else {},
            uploaded_at=datetime(2026, 12, 24, 15, 0, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        db.flush()
        for fname in filenames or []:
            db.add(
                SubmissionFile(
                    submission_id=sub.id,
                    original_path=fname,
                    original_filename=fname,
                    original_extension=Path(fname).suffix.lower(),
                    detected_format="png",
                    mime_type="image/png",
                    file_category="image",
                    size_bytes=123,
                    sha256=hashlib.sha256(fname.encode()).hexdigest(),
                )
            )
        db.commit()
        db.refresh(sub)
        return sub
    finally:
        db.close()


def test_timezone_preservation_never_guesses_naive_timestamps():
    ist = parse_timestamp_preserving_timezone("2026-12-24T23:45:00+05:30")
    assert ist.timezone_explicit is True
    assert ist.original_timezone == "+05:30"
    assert ist.raw_value == "2026-12-24T23:45:00+05:30"
    assert ist.aware_utc == datetime(2026, 12, 24, 18, 15, 0, tzinfo=timezone.utc)

    named = parse_timestamp_preserving_timezone("2026-12-24 23:50:00 IST")
    assert named.timezone_explicit is True
    assert "IST" in named.original_timezone
    assert named.aware_utc == datetime(2026, 12, 24, 18, 20, 0, tzinfo=timezone.utc)

    explicit_col = parse_timestamp_preserving_timezone("2026-12-24 18:30:00", explicit_tz_column="UTC")
    assert explicit_col.timezone_explicit is True
    assert explicit_col.original_timezone == "UTC"
    assert explicit_col.aware_utc == datetime(2026, 12, 24, 18, 30, 0, tzinfo=timezone.utc)

    naive = parse_timestamp_preserving_timezone("2026-12-24 23:45:00")
    assert naive.timezone_explicit is False
    assert naive.original_timezone == "unspecified"
    assert naive.aware_utc is None
    assert naive.parse_warning is not None


def test_upload_immutable_storage_sha256_duplicate_and_audit_trail(tmp_path: Path):
    client, SessionCls, storage = _setup_test_client(tmp_path)
    try:
        _seed_submission(
            SessionCls,
            submission_id="sub_alpha000000001",
            competition_id="3d_sculpting_battle",
            competition_name="3D Sculpting Battle",
        )
        img_bytes = _make_png((200, 80, 40))
        expected_sha = hashlib.sha256(img_bytes).hexdigest()

        # Upload with valid SHA-256
        res = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("alpha_proof.png", img_bytes, "image/png")},
            data={
                "evidence_category": "alpha_map_proof",
                "competition_id": "3d_sculpting_battle",
                "submission_id": "sub_alpha000000001",
                "participant_id": "IIT47_Sculpt",
                "source_platform": "Google Drive",
                "source_timestamp": "2026-12-23T18:00:00+05:30",
                "evaluator_notes": "Submitted 1 day prior",
                "expected_sha256": expected_sha,
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        ev = body["evidence"]
        ev_id = ev["id"]
        assert ev["sha256"] == expected_sha
        # Ingestion NEVER sets verified
        assert ev["verification_status"] == "requires_review"
        assert ev["source_timestamp_raw"] == "2026-12-23T18:00:00+05:30"
        assert ev["source_timezone"] == "+05:30"
        # Internal filesystem path must NEVER be exposed in response JSON
        assert "storage_path" not in ev
        assert str(tmp_path) not in res.text

        # Original immutable file matches uploaded bytes
        dl = client.get(f"/api/v1/evidence/{ev_id}/download")
        assert dl.status_code == 200
        assert dl.content == img_bytes

        # Duplicate upload in same competition + category blocked with 409 and audited!
        dup = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("alpha_proof_copy.png", img_bytes, "image/png")},
            data={
                "evidence_category": "alpha_map_proof",
                "competition_id": "3d_sculpting_battle",
                "submission_id": "sub_alpha000000001",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["error_code"] == "duplicate_evidence"
        assert dup.json()["details"]["existing_evidence_id"] == ev_id

        # Mismatched expected SHA-256 rejected
        bad_sha = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("other.png", _make_png((10, 20, 30)), "image/png")},
            data={
                "evidence_category": "alpha_map_proof",
                "competition_id": "3d_sculpting_battle",
                "expected_sha256": "0" * 64,
            },
        )
        assert bad_sha.status_code == 400
        assert bad_sha.json()["error_code"] == "sha256_mismatch"

        # Add evaluator note + verify -> append-only audit trail
        note_res = client.post(
            f"/api/v1/evidence/{ev_id}/notes",
            json={"note": "Checked Blender brush creation timestamps."},
        )
        assert note_res.status_code == 200

        ver_res = client.post(
            f"/api/v1/evidence/{ev_id}/verify",
            json={
                "verification_status": "verified",
                "evaluator_notes": "Confirmed valid pre-event alpha map proof.",
            },
        )
        assert ver_res.status_code == 200
        assert ver_res.json()["evidence"]["verification_status"] == "verified"

        audit_res = client.get(f"/api/v1/evidence/{ev_id}/audit")
        assert audit_res.status_code == 200
        actions = [item["action"] for item in audit_res.json()["items"]]
        assert "evidence_uploaded" in actions
        assert "duplicate_upload_blocked" in actions
        assert "note_added" in actions
        assert "evidence_verified" in actions
        assert len(actions) == 4

        # Simulate on-disk corruption/tampering -> integrity check detects it!
        db = SessionCls()
        try:
            row = db.get(OrganizerEvidence, ev_id)
            assert row is not None
            disk_file = storage.safe_resolve_under(storage.root, row.storage_path)
            disk_file.write_bytes(b"tampered")
        finally:
            db.close()

        tampered_dl = client.get(f"/api/v1/evidence/{ev_id}/download")
        assert tampered_dl.status_code == 500
        assert tampered_dl.json()["error_code"] == "evidence_integrity_error"
    finally:
        _teardown_test_client()


def test_csv_and_xlsx_timestamp_imports_reconciliation_and_competition_isolation(tmp_path: Path):
    client, SessionCls, _ = _setup_test_client(tmp_path)
    try:
        _seed_submission(
            SessionCls,
            submission_id="sub_psb00000000001",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            participant_id="IIT47_PSB",
            filenames=["screenshot_01.png", "screenshot_02.png"],
        )
        _seed_submission(
            SessionCls,
            submission_id="sub_ogd00000000001",
            competition_id="graphic_design_competition",
            competition_name="Online Graphic Design",
            participant_id="IIT47_OGD",
        )

        # 1. CSV screenshot timestamps: 1 matched row + 1 unmatched row
        csv_content = (
            "participant_id,competition_id,screenshot_filename,official_timestamp,source_platform,organizer_notes\n"
            "IIT47_PSB,photoshop_battle,screenshot_01.png,2026-12-20T10:30:00+05:30,Google Forms,Slot 1 on time\n"
            "IIT99_UNKNOWN,photoshop_battle,screenshot_99.png,2026-12-20T11:00:00+05:30,Google Forms,Unmatched team\n"
        ).encode("utf-8")

        res = client.post(
            "/api/v1/evidence/imports/timestamps",
            files={"file": ("psb_screenshots.csv", csv_content, "text/csv")},
            data={
                "evidence_category": "screenshot_timestamps",
                "competition_id": "photoshop_battle",
                "source_platform": "Google Forms",
            },
        )
        assert res.status_code == 201, res.text
        data = res.json()
        ev_id = data["evidence"]["id"]
        assert data["summary"]["total_rows"] == 2
        assert data["summary"]["matched_rows"] == 1
        assert data["summary"]["unmatched_rows"] == 1

        records = data["records"]
        matched_rec = next(r for r in records if r["participant_id"] == "IIT47_PSB")
        unmatched_rec = next(r for r in records if r["participant_id"] == "IIT99_UNKNOWN")
        assert matched_rec["submission_id"] == "sub_psb00000000001"
        assert matched_rec["matched_file_id"] is not None
        assert matched_rec["original_timezone"] == "+05:30"
        assert matched_rec["verification_status"] == "matched"  # NOT verified yet!
        assert unmatched_rec["submission_id"] is None
        assert unmatched_rec["verification_status"] == "unmatched"

        # Unmatched queue exposes the unmatched row
        q = client.get("/api/v1/evidence/unmatched", params={"competition_id": "photoshop_battle"})
        assert q.status_code == 200
        assert q.json()["unmatched_timestamp_records_total"] == 1

        # Verifying parent must NOT verify unmatched timestamp rows!
        ver = client.post(
            f"/api/v1/evidence/{ev_id}/verify",
            json={"verification_status": "verified", "evaluator_notes": "Verify matched rows"},
        )
        assert ver.status_code == 200
        ts_by_id = {r["id"]: r for r in ver.json()["timestamp_records"]}
        assert ts_by_id[matched_rec["id"]]["verification_status"] == "verified"
        assert ts_by_id[unmatched_rec["id"]]["verification_status"] == "unmatched"

        # Competition isolation: cannot associate photoshop_battle record with graphic_design_competition submission!
        cross = client.post(
            f"/api/v1/evidence/{ev_id}/associate",
            json={
                "submission_id": "sub_ogd00000000001",
                "timestamp_record_id": unmatched_rec["id"],
            },
        )
        assert cross.status_code == 409
        assert cross.json()["error_code"] == "evidence_competition_mismatch"

        # Reconcile unmatched row to valid photoshop_battle submission
        rec_ok = client.post(
            f"/api/v1/evidence/{ev_id}/associate",
            json={
                "submission_id": "sub_psb00000000001",
                "participant_id": "IIT47_PSB",
                "timestamp_record_id": unmatched_rec["id"],
                "note": "Manual reconciliation",
            },
        )
        assert rec_ok.status_code == 200
        ts_after = {r["id"]: r for r in rec_ok.json()["timestamp_records"]}
        assert ts_after[unmatched_rec["id"]]["submission_id"] == "sub_psb00000000001"
        assert ts_after[unmatched_rec["id"]]["match_status"] == "matched"

        # 2. XLSX portal submission timestamps import
        xlsx_bytes = _make_xlsx_bytes(
            ["submission_id", "competition", "official_submission_timestamp", "timezone", "source_platform"],
            [["sub_ogd00000000001", "graphic_design_competition", "2026-12-24 23:40:00", "IST", "Official Portal"]],
        )
        xlsx_res = client.post(
            "/api/v1/evidence/imports/timestamps",
            files={
                "file": (
                    "ogd_portal_timestamps.xlsx",
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={
                "evidence_category": "portal_submission_timestamps",
                "competition_id": "graphic_design_competition",
            },
        )
        assert xlsx_res.status_code == 201, xlsx_res.text
        xbody = xlsx_res.json()
        assert xbody["summary"]["matched_rows"] == 1
        assert xbody["records"][0]["submission_id"] == "sub_ogd00000000001"
        assert "IST" in xbody["records"][0]["original_timezone"]
        assert xbody["evidence"]["source_type"] == "xlsx_import"
    finally:
        _teardown_test_client()


def test_security_rejects_traversal_malformed_archives_oversized_and_mismatched_files(tmp_path: Path):
    client, _, _ = _setup_test_client(tmp_path)
    try:
        # 1. Path traversal in filename
        r_trav = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("../../etc/passwd.png", _make_png(), "image/png")},
            data={"evidence_category": "manual_evaluator_evidence", "competition_id": "photoshop_battle"},
        )
        assert r_trav.status_code == 400
        assert r_trav.json()["error_code"] == "path_traversal_rejected"

        # 2. Unsupported file format (.exe)
        r_ext = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
            data={"evidence_category": "manual_evaluator_evidence", "competition_id": "photoshop_battle"},
        )
        assert r_ext.status_code == 400
        assert r_ext.json()["error_code"] == "unsupported_format"

        # 3. Empty file
        r_empty = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("empty.csv", b"", "text/csv")},
            data={"evidence_category": "screenshot_timestamps", "competition_id": "photoshop_battle"},
        )
        assert r_empty.status_code == 400
        assert r_empty.json()["error_code"] == "empty_file"

        # 4. Format/magic mismatch (PNG disguised as .csv)
        r_mis = client.post(
            "/api/v1/evidence/imports/timestamps",
            files={"file": ("fake.csv", _make_png(), "text/csv")},
            data={"evidence_category": "screenshot_timestamps", "competition_id": "photoshop_battle"},
        )
        assert r_mis.status_code == 400
        assert r_mis.json()["error_code"] == "format_signature_mismatch"

        # 5. Zip Slip archive attack inside stock pack
        slip_buf = io.BytesIO()
        with zipfile.ZipFile(slip_buf, "w") as zf:
            zf.writestr("../escape.png", _make_png())
        r_slip = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("evil_pack.zip", slip_buf.getvalue(), "application/zip")},
            data={"evidence_category": "official_stock_pack", "competition_id": "photoshop_battle"},
        )
        assert r_slip.status_code == 400
        assert r_slip.json()["error_code"] == "archive_path_traversal"

        # 6. Symlink inside ZIP archive
        sym_buf = io.BytesIO()
        with zipfile.ZipFile(sym_buf, "w") as zf:
            zi = zipfile.ZipInfo("link.png")
            zi.create_system = 3
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "/etc/passwd")
        r_sym = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("symlink_pack.zip", sym_buf.getvalue(), "application/zip")},
            data={"evidence_category": "official_stock_pack", "competition_id": "photoshop_battle"},
        )
        assert r_sym.status_code == 400
        assert r_sym.json()["error_code"] == "archive_symlink_rejected"

        # 7. Corrupted ZIP disguised with PK header
        r_corrupt = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("corrupt.zip", b"PK\x03\x04corrupted_garbage", "application/zip")},
            data={"evidence_category": "official_stock_pack", "competition_id": "photoshop_battle"},
        )
        assert r_corrupt.status_code == 400
        assert r_corrupt.json()["error_code"] == "malformed_archive"

        # 8. Oversized file enforcement
        small_cfg = Settings(evidence_max_upload_size_mb=1)
        big_payload = b"%PDF-1.4\n" + (b"A" * (1024 * 1024 + 128))
        with patch("app.processing.evidence.service.get_settings", return_value=small_cfg):
            r_big = client.post(
                "/api/v1/evidence/upload",
                files={"file": ("huge.pdf", big_payload, "application/pdf")},
                data={
                    "evidence_category": "manual_evaluator_evidence",
                    "competition_id": "photoshop_battle",
                },
            )
        assert r_big.status_code == 413
        assert r_big.json()["error_code"] == "file_too_large"
    finally:
        _teardown_test_client()
