"""Manual integration smoke test. Requires a real PostgreSQL database and S3 bucket."""
from postgres_s3_backend import PostgresS3Backend

def main() -> None:
    backend = PostgresS3Backend()
    path = "/_vfs_smoke_test/hello.txt"

    result = backend.write(path, "line one\nline two\n")
    assert result.error is None, result.error

    read = backend.read(path)
    assert read.error is None, read.error
    assert read.file_data["content"] == "line one\nline two\n"

    edited = backend.edit(path, "line two", "updated")
    assert edited.error is None, edited.error

    listing = backend.ls("/_vfs_smoke_test")
    assert listing.error is None, listing.error
    assert any(item["path"] == path for item in listing.entries or [])

    globbed = backend.glob("*.txt", "/_vfs_smoke_test")
    assert globbed.error is None, globbed.error
    assert any(item["path"] == path for item in globbed.matches or [])

    grepped = backend.grep("updated", "/_vfs_smoke_test")
    assert grepped.error is None, grepped.error
    assert len(grepped.matches or []) == 1

    deleted = backend.delete("/_vfs_smoke_test")
    assert deleted.error is None, deleted.error
    print("Smoke test passed.")

if __name__ == "__main__":
    main()
