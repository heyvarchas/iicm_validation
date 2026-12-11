import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import io
from pathlib import PurePosixPath
import re
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import EvidenceValidationError
from app.models.evidence import (
    EvidenceCategory,
    EvidenceVerificationStatus,
    TimestampMatchStatus,
    TimestampRecordType,
)
from app.models.submission import Submission, SubmissionFile

# Common named timezones (explicitly including IST for Inter IIT events)
_NAMED_TZ_OFFSETS: dict[str, tuple[timezone, str]] = {
    "UTC": (timezone.utc, "UTC"),
    "GMT": (timezone.utc, "GMT"),
    "Z": (timezone.utc, "UTC"),
    "IST": (timezone(timedelta(hours=5, minutes=30)), "IST (+05:30)"),
    "EST": (timezone(timedelta(hours=-5)), "EST (-05:00)"),
    "EDT": (timezone(timedelta(hours=-4)), "EDT (-04:00)"),
    "CST": (timezone(timedelta(hours=-6)), "CST (-06:00)"),
    "PST": (timezone(timedelta(hours=-8)), "PST (-08:00)"),
    "PDT": (timezone(timedelta(hours=-7)), "PDT (-07:00)"),
    "CET": (timezone(timedelta(hours=1)), "CET (+01:00)"),
    "CEST": (timezone(timedelta(hours=2)), "CEST (+02:00)"),
}

_OFFSET_RE = re.compile(r"([+-])(\d{2}):?(\d{2})$")
_TRAILING_TZ_ABBR_RE = re.compile(r"\s+([A-Za-z]{2,5}(?:/[A-Za-z_]+)?)$")

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "participant_id": (
        "participant_id",
        "participant",
        "participant_identifier",
        "team_id",
        "team",
        "iit_code",
        "iit",
        "student_id",
        "roll_number",
    ),
    "submission_id": (
        "submission_id",
        "submission",
        "submission_identifier",
        "entry_id",
    ),
    "competition_id": (
        "competition_id",
        "competition",
        "competition_identifier",
        "event",
        "event_id",
    ),
    "screenshot_identifier": (
        "screenshot_identifier",
        "screenshot_id",
        "screenshot_filename",
        "screenshot",
        "filename",
        "file_name",
        "file",
    ),
    "official_timestamp": (
        "official_timestamp",
        "official_submission_timestamp",
        "portal_submission_timestamp",
        "submission_timestamp",
        "official_portal_timestamp",
        "timestamp",
        "submitted_at",
        "submission_time",
    ),
    "timezone": (
        "timezone",
        "tz",
        "time_zone",
        "utc_offset",
    ),
    "source_platform": (
        "source_platform",
        "platform",
        "source",
        "portal",
        "channel",
    ),
    "organizer_notes": (
        "organizer_notes",
        "notes",
        "note",
        "remarks",
        "comment",
        "comments",
    ),
    "scheduled_slot": (
        "scheduled_slot",
        "slot",
        "interval",
        "window",
        "expected_time",
    ),
}

_COMPETITION_NAME_ALIASES: dict[str, str] = {
    "photoshop_battle": "photoshop_battle",
    "photoshop battle": "photoshop_battle",
    "psb": "photoshop_battle",
    "3d_sculpting_battle": "3d_sculpting_battle",
    "3d sculpting battle": "3d_sculpting_battle",
    "3d sculpting": "3d_sculpting_battle",
    "3ds": "3d_sculpting_battle",
    "graphic_design_competition": "graphic_design_competition",
    "online graphic design": "graphic_design_competition",
    "graphic design": "graphic_design_competition",
    "ogd": "graphic_design_competition",
    "3d_animation_competition": "3d_animation_competition",
    "online 3d animation": "3d_animation_competition",
    "3d animation": "3d_animation_competition",
    "o3da": "3d_animation_competition",
    "design_marathon": "design_marathon",
    "design marathon": "design_marathon",
    "dm": "design_marathon",
}


@dataclass(frozen=True)
class ParsedTimestampValue:
    aware_utc: datetime | None
    raw_value: str
    original_timezone: str
    timezone_explicit: bool
    parse_warning: str | None = None


@dataclass
class ParsedTimestampRow:
    row_number: int
    record_type: TimestampRecordType
    competition_id: str
    participant_id: str | None
    submission_id: str | None
    screenshot_identifier: str | None
    official_timestamp: datetime | None
    official_timestamp_raw: str
    original_timezone: str
    timezone_explicit: bool
    source_platform: str | None
    organizer_notes: str
    scheduled_slot: str | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class TimestampMatchResult:
    submission_id: str | None
    matched_file_id: str | None
    match_status: TimestampMatchStatus
    match_confidence: str
    verification_status: EvidenceVerificationStatus
    notes: str = ""


def _normalize_header(raw: Any) -> str:
    txt = str(raw or "").strip().lower()
    txt = re.sub(r"[\s\-/]+", "_", txt)
    txt = re.sub(r"[^a-z0-9_]", "", txt)
    return txt


def normalize_competition_identifier(raw: str | None, fallback: str) -> str:
    if not raw or not raw.strip():
        return fallback
    cleaned = raw.strip().lower()
    return _COMPETITION_NAME_ALIASES.get(cleaned, raw.strip())


def _resolve_tzinfo(tz_str: str) -> tuple[timezone | ZoneInfo | None, str]:
    cleaned = tz_str.strip()
    if not cleaned:
        return None, "unspecified"
    upper = cleaned.upper()
    if upper in _NAMED_TZ_OFFSETS:
        return _NAMED_TZ_OFFSETS[upper]
    m = _OFFSET_RE.match(cleaned)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours, mins = int(m.group(2)), int(m.group(3))
        if hours <= 14 and mins < 60:
            tz = timezone(timedelta(minutes=sign * (hours * 60 + mins)))
            return tz, f"{m.group(1)}{hours:02d}:{mins:02d}"
    try:
        zi = ZoneInfo(cleaned)
        return zi, cleaned
    except Exception:
        return None, cleaned


def parse_timestamp_preserving_timezone(
    raw_value: Any,
    explicit_tz_column: str | None = None,
) -> ParsedTimestampValue:
    """
    Parse an official timestamp string or Excel datetime value while strictly preserving
    its verbatim raw representation and timezone information.

    NEVER substitutes local/server/upload time when timezone is absent; if timezone is
    missing, records `original_timezone="unspecified"` and `timezone_explicit=False`.
    """
    if isinstance(raw_value, datetime):
        raw_str = raw_value.isoformat()
        if raw_value.tzinfo is not None:
            offset = raw_value.utcoffset()
            if offset is not None:
                total_mins = int(offset.total_seconds() // 60)
                sign = "+" if total_mins >= 0 else "-"
                hh, mm = divmod(abs(total_mins), 60)
                tz_label = f"{sign}{hh:02d}:{mm:02d}"
            else:
                tz_label = str(raw_value.tzinfo)
            return ParsedTimestampValue(
                aware_utc=raw_value.astimezone(timezone.utc),
                raw_value=raw_str,
                original_timezone=tz_label,
                timezone_explicit=True,
            )
        if explicit_tz_column and explicit_tz_column.strip():
            tzobj, tz_label = _resolve_tzinfo(explicit_tz_column)
            if tzobj is not None:
                aware = raw_value.replace(tzinfo=tzobj).astimezone(timezone.utc)
                return ParsedTimestampValue(
                    aware_utc=aware,
                    raw_value=f"{raw_str} {explicit_tz_column.strip()}",
                    original_timezone=tz_label,
                    timezone_explicit=True,
                )
        return ParsedTimestampValue(
            aware_utc=None,
            raw_value=raw_str,
            original_timezone="unspecified",
            timezone_explicit=False,
            parse_warning=(
                "Timestamp has no timezone offset or timezone column; preserved verbatim "
                "without assuming a timezone (manual review required)."
            ),
        )

    raw_str = str(raw_value or "").strip()
    if not raw_str:
        return ParsedTimestampValue(
            aware_utc=None,
            raw_value="",
            original_timezone="unspecified",
            timezone_explicit=False,
            parse_warning="Empty timestamp value.",
        )

    working = raw_str
    tz_from_suffix: tuple[timezone | ZoneInfo, str] | None = None

    # Check trailing named timezone or IANA zone (e.g. "2026-12-24 23:45:00 IST" or "... Asia/Kolkata")
    if not working.endswith("Z") and not _OFFSET_RE.search(working):
        m_tz = _TRAILING_TZ_ABBR_RE.search(working)
        if m_tz:
            candidate_tz = m_tz.group(1)
            tzobj, tz_label = _resolve_tzinfo(candidate_tz)
            if tzobj is not None:
                tz_from_suffix = (tzobj, tz_label)
                working = working[: m_tz.start()].strip()

    # Try ISO-8601 first (Python 3.11+ handles 'Z' and '+HH:MM' / '+HHMM')
    iso_candidate = working.replace(" ", "T", 1) if "T" not in working and " " in working else working
    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%m/%d/%Y %H:%M:%S",
            "%m/%d/%Y %H:%M",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%Y-%m-%d %I:%M:%S %p",
            "%Y-%m-%d %I:%M %p",
            "%d/%m/%Y %I:%M:%S %p",
            "%d/%m/%Y %I:%M %p",
        ):
            try:
                dt = datetime.strptime(working, fmt)
                break
            except ValueError:
                continue

    if dt is None:
        return ParsedTimestampValue(
            aware_utc=None,
            raw_value=raw_str,
            original_timezone=explicit_tz_column.strip() if explicit_tz_column else "unspecified",
            timezone_explicit=False,
            parse_warning=f"Could not parse timestamp '{raw_str}'; preserved raw value for manual review.",
        )

    if dt.tzinfo is not None:
        offset = dt.utcoffset()
        if raw_str.endswith("Z"):
            tz_label = "UTC (Z)"
        elif offset is not None:
            total_mins = int(offset.total_seconds() // 60)
            sign = "+" if total_mins >= 0 else "-"
            hh, mm = divmod(abs(total_mins), 60)
            tz_label = f"{sign}{hh:02d}:{mm:02d}"
        else:
            tz_label = str(dt.tzinfo)
        return ParsedTimestampValue(
            aware_utc=dt.astimezone(timezone.utc),
            raw_value=raw_str,
            original_timezone=tz_label,
            timezone_explicit=True,
        )

    if tz_from_suffix is not None:
        tzobj, tz_label = tz_from_suffix
        aware = dt.replace(tzinfo=tzobj).astimezone(timezone.utc)
        return ParsedTimestampValue(
            aware_utc=aware,
            raw_value=raw_str,
            original_timezone=tz_label,
            timezone_explicit=True,
        )

    if explicit_tz_column and explicit_tz_column.strip():
        tzobj, tz_label = _resolve_tzinfo(explicit_tz_column)
        if tzobj is not None:
            aware = dt.replace(tzinfo=tzobj).astimezone(timezone.utc)
            return ParsedTimestampValue(
                aware_utc=aware,
                raw_value=raw_str,
                original_timezone=tz_label,
                timezone_explicit=True,
            )

    # Naive timestamp without explicit timezone: do NOT guess or overwrite!
    return ParsedTimestampValue(
        aware_utc=None,
        raw_value=raw_str,
        original_timezone="unspecified",
        timezone_explicit=False,
        parse_warning=(
            "Timestamp lacks an explicit timezone offset/zone; preserved verbatim without "
            "assuming UTC or IST (manual review required)."
        ),
    )


def _extract_raw_rows_from_csv(data: bytes) -> list[tuple[int, dict[str, Any]]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EvidenceValidationError(
            "CSV file is not valid UTF-8 text.",
            error_code="malformed_csv",
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise EvidenceValidationError(
            "CSV file has no header row.",
            error_code="malformed_csv",
        )
    rows: list[tuple[int, dict[str, Any]]] = []
    for idx, row in enumerate(reader, start=2):
        # Skip completely empty rows
        if not any(str(v or "").strip() for v in row.values()):
            continue
        rows.append((idx, dict(row)))
    return rows


def _extract_raw_rows_from_xlsx(data: bytes) -> list[tuple[int, dict[str, Any]]]:
    try:
        import openpyxl
    except ImportError as exc:
        raise EvidenceValidationError(
            "XLSX import requires openpyxl which is not installed in this environment.",
            status_code=501,
            error_code="xlsx_dependency_missing",
        ) from exc

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise EvidenceValidationError(
            f"Malformed or corrupted XLSX workbook: {exc}",
            error_code="malformed_xlsx",
        ) from exc

    try:
        ws = wb.active
        if ws is None:
            raise EvidenceValidationError(
                "XLSX workbook contains no active worksheet.",
                error_code="malformed_xlsx",
            )
        row_iter = ws.iter_rows(values_only=True)
        try:
            header_tuple = next(row_iter)
        except StopIteration as exc:
            raise EvidenceValidationError(
                "XLSX worksheet is empty.",
                error_code="malformed_xlsx",
            ) from exc

        headers = [str(h).strip() if h is not None else "" for h in header_tuple]
        if not any(headers):
            raise EvidenceValidationError(
                "XLSX worksheet header row is empty.",
                error_code="malformed_xlsx",
            )

        rows: list[tuple[int, dict[str, Any]]] = []
        for idx, values in enumerate(row_iter, start=2):
            if values is None or not any(v is not None and str(v).strip() for v in values):
                continue
            row_dict: dict[str, Any] = {}
            for col_idx, header in enumerate(headers):
                if not header:
                    continue
                val = values[col_idx] if col_idx < len(values) else None
                row_dict[header] = val
            rows.append((idx, row_dict))
        return rows
    finally:
        wb.close()


def _map_row_fields(raw_row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    norm_to_val: dict[str, Any] = {}
    for k, v in raw_row.items():
        nk = _normalize_header(k)
        if nk:
            norm_to_val[nk] = v

    mapped: dict[str, Any] = {}
    used_keys: set[str] = set()
    for canonical, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in norm_to_val and norm_to_val[alias] is not None and str(norm_to_val[alias]).strip() != "":
                mapped[canonical] = norm_to_val[alias]
                used_keys.add(alias)
                break

    extras = {
        k: (v.isoformat() if isinstance(v, datetime) else v)
        for k, v in norm_to_val.items()
        if k not in used_keys and v is not None and str(v).strip() != ""
    }
    return mapped, extras


def parse_timestamp_import_file(
    *,
    filename: str,
    data: bytes,
    category: EvidenceCategory,
    default_competition_id: str,
    default_source_platform: str | None = None,
) -> list[ParsedTimestampRow]:
    """
    Parse CSV or XLSX organizer timestamp records for:
    - Category A: screenshot_timestamps
    - Category B: portal_submission_timestamps
    """
    if category not in (
        EvidenceCategory.SCREENSHOT_TIMESTAMPS,
        EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS,
    ):
        raise EvidenceValidationError(
            f"Timestamp import only supports screenshot_timestamps or portal_submission_timestamps, got '{category.value}'.",
            error_code="invalid_timestamp_category",
        )

    ext = PurePosixPath(filename).suffix.lower()
    if ext == ".csv":
        raw_rows = _extract_raw_rows_from_csv(data)
    elif ext == ".xlsx":
        raw_rows = _extract_raw_rows_from_xlsx(data)
    else:
        raise EvidenceValidationError(
            f"Timestamp import requires a .csv or .xlsx file, got '{ext}'.",
            error_code="unsupported_format",
        )

    if not raw_rows:
        raise EvidenceValidationError(
            "Timestamp import file contains zero data rows.",
            error_code="empty_import",
        )

    record_type = (
        TimestampRecordType.SCREENSHOT_TIMESTAMP
        if category == EvidenceCategory.SCREENSHOT_TIMESTAMPS
        else TimestampRecordType.PORTAL_SUBMISSION_TIMESTAMP
    )

    parsed_rows: list[ParsedTimestampRow] = []
    for row_num, raw_row in raw_rows:
        mapped, extras = _map_row_fields(raw_row)
        warnings: list[str] = []

        raw_ts = mapped.get("official_timestamp")
        if raw_ts is None or str(raw_ts).strip() == "":
            raise EvidenceValidationError(
                f"Row {row_num} is missing a required official timestamp column "
                "(e.g. 'official_timestamp', 'submission_timestamp', or 'timestamp').",
                error_code="missing_required_column",
                details={"row_number": row_num},
            )

        tz_col = str(mapped.get("timezone")).strip() if mapped.get("timezone") is not None else None
        parsed_ts = parse_timestamp_preserving_timezone(raw_ts, explicit_tz_column=tz_col)
        if parsed_ts.parse_warning:
            warnings.append(parsed_ts.parse_warning)

        participant_id = (
            str(mapped["participant_id"]).strip()
            if mapped.get("participant_id") is not None
            else None
        )
        submission_id = (
            str(mapped["submission_id"]).strip()
            if mapped.get("submission_id") is not None
            else None
        )
        screenshot_id = (
            str(mapped["screenshot_identifier"]).strip()
            if mapped.get("screenshot_identifier") is not None
            else None
        )
        row_comp_raw = (
            str(mapped["competition_id"]).strip()
            if mapped.get("competition_id") is not None
            else None
        )
        row_comp = normalize_competition_identifier(row_comp_raw, default_competition_id)

        if row_comp != default_competition_id:
            warnings.append(
                f"Row competition '{row_comp}' differs from import competition '{default_competition_id}'; "
                "competition isolation prevents cross-competition matching."
            )

        if record_type == TimestampRecordType.SCREENSHOT_TIMESTAMP:
            if not participant_id and not submission_id:
                warnings.append("Row lacks both participant_id and submission_id; requires manual reconciliation.")
            if not screenshot_id:
                warnings.append("Row lacks screenshot_identifier/filename; cannot auto-match to a submission file.")
        else:
            if not submission_id and not participant_id:
                warnings.append("Row lacks both submission_id and participant_id; requires manual reconciliation.")

        platform = (
            str(mapped["source_platform"]).strip()
            if mapped.get("source_platform") is not None
            else default_source_platform
        )
        notes = (
            str(mapped["organizer_notes"]).strip()
            if mapped.get("organizer_notes") is not None
            else ""
        )
        slot = (
            str(mapped["scheduled_slot"]).strip()
            if mapped.get("scheduled_slot") is not None
            else None
        )

        parsed_rows.append(
            ParsedTimestampRow(
                row_number=row_num,
                record_type=record_type,
                competition_id=row_comp,
                participant_id=participant_id,
                submission_id=submission_id,
                screenshot_identifier=screenshot_id,
                official_timestamp=parsed_ts.aware_utc,
                official_timestamp_raw=parsed_ts.raw_value,
                original_timezone=parsed_ts.original_timezone,
                timezone_explicit=parsed_ts.timezone_explicit,
                source_platform=platform,
                organizer_notes=notes,
                scheduled_slot=slot,
                extra_fields=extras,
                warnings=warnings,
            )
        )

    return parsed_rows


def _match_screenshot_file_in_submission(
    db: Session,
    submission_id: str,
    screenshot_identifier: str | None,
) -> tuple[str | None, str]:
    """
    Conservatively match a screenshot identifier/filename to a SubmissionFile inside the
    matched submission. Never guesses when multiple files match ambiguously.
    """
    if not screenshot_identifier:
        return None, "no_identifier"

    target = PurePosixPath(screenshot_identifier.replace("\\", "/")).name.strip().lower()
    target_stem = PurePosixPath(target).stem.lower()
    if not target:
        return None, "no_identifier"

    files = list(
        db.scalars(
            select(SubmissionFile).where(SubmissionFile.submission_id == submission_id)
        ).all()
    )

    # 1. Exact case-insensitive filename match (original or processed)
    exact_matches = [
        f
        for f in files
        if f.original_filename.lower() == target
        or (f.processed_filename and f.processed_filename.lower() == target)
    ]
    if len(exact_matches) == 1:
        return exact_matches[0].id, "exact_filename"
    if len(exact_matches) > 1:
        return None, "ambiguous_filename"

    # 2. Stem match (e.g. screenshot_1.png converted to screenshot_1.jpg or renamed with prefix)
    stem_matches = [
        f
        for f in files
        if PurePosixPath(f.original_filename).stem.lower() == target_stem
        or (f.processed_filename and PurePosixPath(f.processed_filename).stem.lower() == target_stem)
        or (
            f.original_filename.lower().endswith(f"_{target}")
            or (f.processed_filename and f.processed_filename.lower().endswith(f"_{target}"))
        )
    ]
    if len(stem_matches) == 1:
        return stem_matches[0].id, "stem_filename"
    if len(stem_matches) > 1:
        return None, "ambiguous_filename"

    return None, "unmatched_file"


def attempt_auto_match_timestamp_row(
    db: Session,
    row: ParsedTimestampRow,
    *,
    import_competition_id: str,
    explicit_submission_id: str | None = None,
) -> TimestampMatchResult:
    """
    Attempt reliable, competition-isolated matching of a timestamp row to a Submission
    (and optionally a SubmissionFile for screenshots).

    Strict rules:
    - Never crosses competition boundaries.
    - Never guesses when multiple submissions match a participant_id.
    - Never marks an ingested record as `verified` (ingestion != verification).
    """
    if row.competition_id != import_competition_id:
        return TimestampMatchResult(
            submission_id=None,
            matched_file_id=None,
            match_status=TimestampMatchStatus.UNMATCHED,
            match_confidence="none",
            verification_status=EvidenceVerificationStatus.UNMATCHED,
            notes=(
                f"Competition mismatch ('{row.competition_id}' vs '{import_competition_id}'); "
                "kept unmatched."
            ),
        )

    candidate_sub: Submission | None = None
    match_conf = "none"

    target_sub_id = row.submission_id or explicit_submission_id
    if target_sub_id:
        sub = db.get(Submission, target_sub_id)
        if sub is not None and sub.competition_id == import_competition_id:
            candidate_sub = sub
            match_conf = "exact_id"
        elif sub is not None and sub.competition_id != import_competition_id:
            return TimestampMatchResult(
                submission_id=None,
                matched_file_id=None,
                match_status=TimestampMatchStatus.UNMATCHED,
                match_confidence="none",
                verification_status=EvidenceVerificationStatus.UNMATCHED,
                notes=(
                    f"Submission '{target_sub_id}' belongs to '{sub.competition_id}', "
                    f"not '{import_competition_id}'; blocked by competition isolation."
                ),
            )

    if candidate_sub is None and row.participant_id:
        pid_lower = row.participant_id.strip().lower()
        comp_subs = list(
            db.scalars(
                select(Submission).where(Submission.competition_id == import_competition_id)
            ).all()
        )
        matched_subs: list[Submission] = []
        for sub in comp_subs:
            meta = sub.metadata_json if isinstance(sub.metadata_json, dict) else {}
            meta_tokens = {
                str(meta.get(k, "")).strip().lower()
                for k in ("participant_id", "team_id", "iit_code", "participant", "team")
                if meta.get(k)
            }
            if pid_lower in meta_tokens or (
                len(pid_lower) >= 3 and pid_lower in sub.original_filename.lower()
            ):
                matched_subs.append(sub)

        if len(matched_subs) == 1:
            candidate_sub = matched_subs[0]
            match_conf = "participant_match"
        elif len(matched_subs) > 1:
            return TimestampMatchResult(
                submission_id=None,
                matched_file_id=None,
                match_status=TimestampMatchStatus.AMBIGUOUS,
                match_confidence="none",
                verification_status=EvidenceVerificationStatus.REQUIRES_REVIEW,
                notes=(
                    f"Participant '{row.participant_id}' matched {len(matched_subs)} submissions in "
                    f"'{import_competition_id}'; manual reconciliation required."
                ),
            )

    if candidate_sub is None:
        return TimestampMatchResult(
            submission_id=None,
            matched_file_id=None,
            match_status=TimestampMatchStatus.UNMATCHED,
            match_confidence="none",
            verification_status=EvidenceVerificationStatus.UNMATCHED,
            notes="No reliable matching submission found; queued for manual reconciliation.",
        )

    matched_file_id: str | None = None
    file_note = ""
    if row.record_type == TimestampRecordType.SCREENSHOT_TIMESTAMP:
        matched_file_id, file_match_kind = _match_screenshot_file_in_submission(
            db, candidate_sub.id, row.screenshot_identifier
        )
        if file_match_kind == "ambiguous_filename":
            return TimestampMatchResult(
                submission_id=candidate_sub.id,
                matched_file_id=None,
                match_status=TimestampMatchStatus.AMBIGUOUS,
                match_confidence=match_conf,
                verification_status=EvidenceVerificationStatus.REQUIRES_REVIEW,
                notes=(
                    f"Matched submission '{candidate_sub.id}', but screenshot identifier "
                    f"'{row.screenshot_identifier}' matched multiple files."
                ),
            )
        if matched_file_id:
            match_conf = f"{match_conf}+{file_match_kind}"
            file_note = f"Associated with submission '{candidate_sub.id}' and file '{matched_file_id}'."
        else:
            file_note = (
                f"Associated with submission '{candidate_sub.id}', but screenshot identifier "
                f"'{row.screenshot_identifier or 'N/A'}' did not match a specific file."
            )

    # If timezone is missing or unparseable, flag requires_review even when matched
    status = (
        EvidenceVerificationStatus.REQUIRES_REVIEW
        if (not row.timezone_explicit or row.official_timestamp is None or row.warnings)
        else EvidenceVerificationStatus.MATCHED
    )
    return TimestampMatchResult(
        submission_id=candidate_sub.id,
        matched_file_id=matched_file_id,
        match_status=TimestampMatchStatus.MATCHED,
        match_confidence=match_conf,
        verification_status=status,
        notes=file_note or f"Associated with submission '{candidate_sub.id}' ({match_conf}).",
    )
