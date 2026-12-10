"""
SQLAlchemy ORM models package.

Subsequent iterations (Itch 2+) will add normalized models here:
- Submission & SubmissionFile (preserving original vs processed file metadata)
- AuditEvent / FileModificationLog (immutable traceability for every file change)
- ValidationReport (consolidated audit output)
"""

from app.database.base import Base, TimestampMixin

__all__ = ["Base", "TimestampMixin"]
