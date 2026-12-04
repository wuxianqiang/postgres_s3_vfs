"""DeepAgents BackendProtocol implementation backed by PostgreSQL + S3.

PostgreSQL stores metadata only. File bodies are UTF-8 text objects in S3.
"""
from __future__ import annotations

import fnmatch
import mimetypes
import os
import posixpath
import uuid
from datetime import datetime
from typing import Any

import boto3
import psycopg
from botocore.config import Config
from dotenv import load_dotenv

from deepagents.backends.protocol import (
    BackendProtocol, DeleteResult, EditResult, FileInfo, GlobResult,
    GrepMatch, GrepResult, LsResult, ReadResult, WriteResult,
)

load_dotenv()


class PostgresS3Backend(BackendProtocol):
    """A tenant-scoped virtual filesystem.

    The tenant_id must come from trusted application authentication, not user input.
    """

    def __init__(
        self,
        *,
        database_url: str | None = None,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        bucket: str | None = None,
        tenant_id: str | None = None,
        addressing_style: str | None = None,
    ) -> None:
        self.database_url = database_url or os.environ["DATABASE_URL"]
        self.bucket = bucket or os.environ["S3_BUCKET"]
        self.tenant_id = tenant_id or os.getenv("VFS_TENANT_ID", "default")
        if not self.tenant_id.strip():
            raise ValueError("tenant_id cannot be empty")

        style = addressing_style or os.getenv("S3_ADDRESSING_STYLE", "path")
        s3_config = Config(s3={"addressing_style": style})
        kwargs: dict[str, Any] = {
            "service_name": "s3",
            "region_name": region_name or os.getenv("S3_REGION", "us-east-1"),
            "endpoint_url": endpoint_url or os.getenv("S3_ENDPOINT_URL") or None,
            "config": s3_config,
        }
        key = access_key_id or os.getenv("S3_ACCESS_KEY_ID")
        secret = secret_access_key or os.getenv("S3_SECRET_ACCESS_KEY")
        if key and secret:
            kwargs.update(aws_access_key_id=key, aws_secret_access_key=secret)
        self.s3 = boto3.client(**kwargs)

    def _connect(self):
        return psycopg.connect(self.database_url)

    @staticmethod
    def _path(path: str) -> str:
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError("Path must be absolute and start with '/'")
        if "\x00" in path or "\\" in path:
            raise ValueError("Path contains an invalid character")
        parts = path.split("/")
        if any(part == ".." for part in parts):
            raise ValueError("Path traversal is not allowed")
        normalized = posixpath.normpath(path)
        return normalized if normalized.startswith("/") else "/" + normalized

    @staticmethod
    def _parent(path: str) -> str:
        return posixpath.dirname(path.rstrip("/")) or "/"

    @staticmethod
    def _name(path: str) -> str:
        return posixpath.basename(path.rstrip("/"))

    def _get(self, path: str):
        with self._connect() as conn:
            return conn.execute(
                """SELECT path, bucket, object_key, size, created_at, updated_at
                   FROM vfs_files WHERE tenant_id=%s AND path=%s""",
                (self.tenant_id, path),
            ).fetchone()

    def _children(self, path: str) -> list[tuple]:
        prefix = "/" if path == "/" else path.rstrip("/") + "/"
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT path, size, updated_at FROM vfs_files
                   WHERE tenant_id=%s AND path LIKE %s
                   ORDER BY path""",
                (self.tenant_id, prefix.replace("%", "\\%").replace("_", "\\_") + "%"),
            ).fetchall()
        # Return unique immediate children, representing nested prefixes as directories.
        result: dict[str, FileInfo] = {}
        for full_path, size, updated in rows:
            relative = full_path[len(prefix):]
            if not relative:
                continue
            first, sep, _ = relative.partition("/")
            child_path = prefix + first if prefix != "/" else "/" + first
            if sep:
                result[child_path] = {"path": child_path, "is_dir": True}
            else:
                result[child_path] = {
                    "path": child_path, "is_dir": False, "size": size,
                    "modified_at": updated.isoformat() if updated else "",
                }
        return [result[key] for key in sorted(result)]

    def ls(self, path: str) -> LsResult:
        try:
            path = self._path(path)
            # A directory exists if it has any descendants, including an empty root.
            entries = self._children(path)
            if path != "/" and not entries and self._get(path) is None:
                return LsResult(error=f"Directory not found: {path}")
            return LsResult(entries=entries)
        except Exception as exc:
            return LsResult(error=str(exc))

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        try:
            path = self._path(file_path)
            if limit <= 0:
                return ReadResult(no_lines_requested=True)
            row = self._get(path)
            if not row:
                return ReadResult(error=f"File not found: {path}")
            _, bucket, key, *_ = row
            body = self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()
            content = body.decode("utf-8")
            lines = content.splitlines(keepends=True)
            total = len(lines)
            start = max(0, offset)
            selected = lines[start:start + limit]
            text = "".join(selected)
            if total == 0:
                return ReadResult(file_data={"content": "", "encoding": "utf-8"}, total_lines=0)
            if not selected:
                return ReadResult(file_data={"content": "", "encoding": "utf-8"})
            end_line = start + len(selected)
            return ReadResult(
                file_data={"content": text, "encoding": "utf-8"},
                total_lines=total, start_line=start + 1, end_line=end_line,
                next_offset=end_line if end_line < total else None,
            )
        except Exception as exc:
            return ReadResult(error=str(exc))

    def write(self, file_path: str, content: str) -> WriteResult:
        new_key = f"{self.tenant_id}/{uuid.uuid4().hex}"
        try:
            path = self._path(file_path)
            if not isinstance(content, str):
                return WriteResult(error="Only UTF-8 text content is supported")
            data = content.encode("utf-8")
            content_type = mimetypes.guess_type(path)[0] or "text/plain"
            response = self.s3.put_object(
                Bucket=self.bucket, Key=new_key, Body=data,
                ContentType=f"{content_type}; charset=utf-8",
            )
            old_key = None
            try:
                with self._connect() as conn:
                    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.tenant_id + ":" + path,))
                    old = conn.execute(
                        "SELECT object_key FROM vfs_files WHERE tenant_id=%s AND path=%s FOR UPDATE",
                        (self.tenant_id, path),
                    ).fetchone()
                    old_key = old[0] if old else None
                    conn.execute(
                        """INSERT INTO vfs_files
                           (tenant_id,path,bucket,object_key,filename,content_type,size,etag,updated_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                           ON CONFLICT (tenant_id,path) DO UPDATE SET
                             bucket=EXCLUDED.bucket, object_key=EXCLUDED.object_key,
                             filename=EXCLUDED.filename, content_type=EXCLUDED.content_type,
                             size=EXCLUDED.size, etag=EXCLUDED.etag, updated_at=NOW()""",
                        (self.tenant_id, path, self.bucket, new_key, self._name(path),
                         f"{content_type}; charset=utf-8", len(data), response.get("ETag")),
                    )
            except Exception:
                # Metadata transaction failed: best-effort rollback of the new object.
                try:
                    self.s3.delete_object(Bucket=self.bucket, Key=new_key)
                finally:
                    raise
            if old_key and old_key != new_key:
                try:
                    self.s3.delete_object(Bucket=self.bucket, Key=old_key)
                except Exception:
                    # DB now points at the new object; leave old object for later cleanup.
                    pass
            return WriteResult(path=path)
        except Exception as exc:
            return WriteResult(error=str(exc))

    def edit(self, file_path: str, old_string: str, new_string: str,
             replace_all: bool = False) -> EditResult:
        try:
            path = self._path(file_path)
            if old_string == new_string:
                return EditResult(error="old_string and new_string must be different")
            current = self.read(path, offset=0, limit=10**9)
            if current.error:
                return EditResult(error=current.error)
            content = (current.file_data or {}).get("content", "")
            count = content.count(old_string)
            if count == 0:
                return EditResult(error="old_string not found")
            if not replace_all and count != 1:
                return EditResult(error=f"old_string occurs {count} times; use replace_all=True")
            updated = content.replace(old_string, new_string) if replace_all else content.replace(old_string, new_string, 1)
            result = self.write(path, updated)
            return EditResult(error=result.error, path=result.path, occurrences=count if not result.error else None)
        except Exception as exc:
            return EditResult(error=str(exc))

    def delete(self, file_path: str) -> DeleteResult:
        try:
            path = self._path(file_path)
            prefix = "/" if path == "/" else path.rstrip("/") + "/"
            with self._connect() as conn:
                rows = conn.execute(
                    """DELETE FROM vfs_files
                       WHERE tenant_id=%s AND (path=%s OR path LIKE %s)
                       RETURNING bucket, object_key""",
                    (self.tenant_id, path, prefix.replace("%", "\\%").replace("_", "\\_") + "%"),
                ).fetchall()
            if not rows:
                return DeleteResult(error=f"Path not found: {path}")
            errors = []
            for bucket, key in rows:
                try:
                    self.s3.delete_object(Bucket=bucket, Key=key)
                except Exception as exc:
                    errors.append(str(exc))
            if errors:
                return DeleteResult(error="Metadata deleted; S3 cleanup failed: " + "; ".join(errors))
            return DeleteResult(path=path)
        except Exception as exc:
            return DeleteResult(error=str(exc))

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        try:
            root = self._path(path or "/")
            if ".." in pattern.split("/"):
                return GlobResult(error="Parent traversal is not allowed", matches=None)
            prefix = "/" if root == "/" else root.rstrip("/") + "/"
            with self._connect() as conn:
                rows = conn.execute(
                    """SELECT path,size,updated_at FROM vfs_files
                       WHERE tenant_id=%s AND path LIKE %s ORDER BY path""",
                    (self.tenant_id, prefix.replace("%", "\\%").replace("_", "\\_") + "%"),
                ).fetchall()
            matches = []
            for full_path, size, updated in rows:
                relative = full_path[len(prefix):]
                target = relative if "/" in pattern else self._name(full_path)
                if fnmatch.fnmatchcase(target, pattern):
                    matches.append({"path": full_path, "is_dir": False, "size": size,
                                    "modified_at": updated.isoformat() if updated else ""})
            return GlobResult(matches=matches)
        except Exception as exc:
            return GlobResult(error=str(exc), matches=None)

    def grep(self, pattern: str, path: str | None = None, glob: str | None = None,
             *, max_count: int | None = None) -> GrepResult:
        try:
            if not pattern:
                return GrepResult(error="pattern cannot be empty", matches=None)
            root = self._path(path or "/")
            prefix = "/" if root == "/" else root.rstrip("/") + "/"
            with self._connect() as conn:
                rows = conn.execute(
                    """SELECT path,bucket,object_key FROM vfs_files
                       WHERE tenant_id=%s AND path LIKE %s ORDER BY path""",
                    (self.tenant_id, prefix.replace("%", "\\%").replace("_", "\\_") + "%"),
                ).fetchall()
            matches: list[GrepMatch] = []
            truncated = False
            for file_path, bucket, key in rows:
                if glob and not fnmatch.fnmatchcase(self._name(file_path), glob):
                    continue
                raw = self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                for line_no, line in enumerate(text.splitlines(), 1):
                    if pattern in line:
                        if max_count is not None and len(matches) >= max_count:
                            truncated = True
                            return GrepResult(matches=matches, truncated=truncated)
                        matches.append({"path": file_path, "line": line_no, "text": line})
            return GrepResult(matches=matches, truncated=truncated)
        except Exception as exc:
            return GrepResult(error=str(exc), matches=None)
