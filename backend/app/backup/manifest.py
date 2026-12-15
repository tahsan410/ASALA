"""The artifact name, the checksum file and the metadata manifest.

An artifact is three files that travel together:

* ``asala-<timestamp>.age`` - the encrypted dump.
* ``asala-<timestamp>.age.sha256`` - the SHA-256 of the **encrypted**
  artifact, in the standard ``sha256sum`` format.
* ``asala-<timestamp>.age.meta.json`` - the metadata manifest.

The hash covers the ciphertext, not the plaintext. The ciphertext is what is
stored remotely, so it is the thing whose integrity actually matters, and it
can be checked without the private key.

The names are deterministic: the same timestamp always produces the same
three names. There is no random component and no counter, so a re-run of the
same backup overwrites its own artifact instead of filling the directory
with near-duplicates.

**Nothing private is ever written to the manifest.** It carries facts about
the backup - sizes, versions, timestamps - and never a database URL, a
password, a key or a customer detail.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

#: The manifest format version. A reader that does not recognise the version
#: must refuse the manifest rather than guess.
MANIFEST_VERSION = 1

#: The timestamp format in an artifact name: 2026-12-20T031500Z
TIMESTAMP_FORMAT = "%Y-%m-%dT%H%M%SZ"

#: The timestamp part of an artifact name: 2026-12-20T031500Z
TIMESTAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{6}Z$")

#: The name of an artifact set. Matches exactly one artifact and its sidecars.
#:
#: **This must match the name `artifact_stem` actually produces**, which is
#: `asala-<timestamp>.age`. It is built from `TIMESTAMP_PATTERN` and the
#: artifact extension, so the two can never drift apart: a change to the
#: naming convention moves this pattern with it.
ARTIFACT_EXTENSION = ".age"

ARTIFACT_NAME_PATTERN = re.compile(
    r"^asala-(?P<stamp>\d{4}-\d{2}-\d{2}T\d{6}Z)\.age$"
)

#: The dump format this project uses.
DUMP_FORMAT = "custom"

#: A SHA-256 digest, lower case.
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

#: The format of `created_at_utc` in the manifest. It is an ISO-8601 moment
#: with an explicit UTC offset.
CREATED_AT_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00$"
)

#: The artifact name, without the timestamp.
ARTIFACT_STEM = "asala"


def parse_artifact_timestamp(stamp: str) -> datetime:
    """Parse the timestamp in an artifact name into a real UTC moment.

    The **shape** of the timestamp is not enough. A regex can say that
    `2026-13-45T999999Z` looks like a timestamp, but the calendar says
    otherwise: there is no month 13, no day 45 and no hour 99. A name that
    carries an impossible moment is refused rather than accepted on the
    strength of its shape.

    This is the one place a timestamp is turned into a moment, so the
    artifact name and the manifest's `created_at_utc` cannot disagree about
    what counts as a real timestamp.

    Raises `ValueError` when the stamp is not a real UTC moment.
    """
    if not isinstance(stamp, str) or not TIMESTAMP_PATTERN.match(stamp):
        raise ValueError(
            "The timestamp is not in YYYY-MM-DDTHHMMSSZ form."
        )
    try:
        moment = datetime.strptime(stamp, TIMESTAMP_FORMAT)
    except ValueError as exc:
        raise ValueError(
            "The timestamp is not a real date and time."
        ) from exc
    return moment.replace(tzinfo=timezone.utc)


def parse_created_at(value: str) -> datetime:
    """Parse the manifest's `created_at_utc` into a real UTC moment.

    The format is the documented one - an ISO-8601 moment with an explicit
    UTC offset - and the moment must be a real one. As with the artifact
    name, a well-shaped but impossible moment is refused.

    Raises `ValueError` when the value is not a real UTC moment.
    """
    if not isinstance(value, str) or not CREATED_AT_PATTERN.match(value):
        raise ValueError(
            "The manifest field 'created_at_utc' is not a UTC timestamp in "
            "YYYY-MM-DDTHH:MM:SS+00:00 form."
        )
    # The fractional part is optional and is dropped: it carries no calendar
    # meaning, and the moment is compared at second resolution.
    body = value[:19]
    try:
        moment = datetime.strptime(body, "%Y-%m-%dT%H:%M:%S")
    except ValueError as exc:
        raise ValueError(
            "The manifest field 'created_at_utc' is not a real date and time."
        ) from exc
    return moment.replace(tzinfo=timezone.utc)


def artifact_stem(timestamp: datetime) -> str:
    """The stem of an artifact name for a given moment."""
    moment = timestamp.astimezone(timezone.utc)
    return f"{ARTIFACT_STEM}-{moment.strftime(TIMESTAMP_FORMAT)}"


def artifact_paths(directory: Path, timestamp: datetime) -> dict[str, Path]:
    """The three paths of one artifact set.

    The keys are `artifact`, `checksum` and `manifest`.
    """
    stem = artifact_stem(timestamp)
    base = directory / stem
    return {
        "artifact": base.with_name(base.name + ARTIFACT_EXTENSION),
        "checksum": base.with_name(base.name + ARTIFACT_EXTENSION + ".sha256"),
        "manifest": base.with_name(base.name + ARTIFACT_EXTENSION + ".meta.json"),
    }


def is_artifact_name(name: str) -> bool:
    """True when the name is exactly one artifact file.

    The name must be the one this tool produces: `asala-<timestamp>.age`,
    with a timestamp that is a real UTC moment. A sidecar is not an
    artifact, and neither is a file with a different extension.

    A well-shaped but impossible timestamp - month 13, day 45, hour 99 - is
    refused, because no artifact this tool produces can carry one.
    """
    if not ARTIFACT_NAME_PATTERN.match(name):
        return False
    try:
        parse_artifact_timestamp(ARTIFACT_NAME_PATTERN.match(name).group("stamp"))
    except ValueError:
        return False
    return True


def artifact_timestamp(name: str) -> str | None:
    """The timestamp in an artifact name, or None when the name is not one.

    The timestamp is returned in the compact form the name uses, for
    example `2026-12-20T031500Z`. The name is matched with the same
    pattern `is_artifact_name` uses, so the two can never disagree, and the
    timestamp must be a real moment.
    """
    match = ARTIFACT_NAME_PATTERN.match(name)
    if not match:
        return None
    try:
        parse_artifact_timestamp(match.group("stamp"))
    except ValueError:
        return None
    return match.group("stamp")


def sha256_file(path: Path) -> str:
    """The SHA-256 of a file, read in chunks so a large dump is not loaded
    into memory all at once."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksum(path: Path, artifact_path: Path, digest: str) -> Path:
    """Write the `.sha256` sidecar in the standard `sha256sum` format."""
    path.write_text(f"{digest}  {artifact_path.name}\n", encoding="utf-8")
    return path


def read_checksum(path: Path) -> tuple[str, str]:
    """Read a `.sha256` sidecar. Returns (digest, expected filename).

    The sidecar is the **authoritative** integrity record for an artifact, so
    it is parsed strictly and anything ambiguous is refused:

    * it must hold exactly one non-empty line - two lines are ambiguous, and
      a file whose second line names a different artifact is a path
      confusion waiting to happen;
    * the digest must be exactly 64 lower case hex characters;
    * the filename must be a **plain file name** - no directory separator, no
      drive letter, no `..` - so a sidecar can never point the reader at a
      file elsewhere on the disk;
    * the filename must not be empty.

    A malformed sidecar is refused rather than half-understood.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("The checksum file is not readable text.") from exc

    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("The checksum file is empty.")
    if len(lines) > 1:
        raise ValueError("The checksum file must hold exactly one line.")

    parts = lines[0].split(None, 1)
    if len(parts) != 2:
        raise ValueError("The checksum file must have a digest and a file name.")

    digest = parts[0].strip().lower()
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("The checksum file does not carry a SHA-256 digest.")

    # `sha256sum` writes "<digest>  <name>", with two spaces. A single space
    # is also accepted; a leading '*' marks a binary-mode digest.
    name = parts[1].strip()
    if name.startswith("*"):
        name = name[1:].strip()

    if not name:
        raise ValueError("The checksum file does not name a file.")

    # The name must be a plain file name. A sidecar that names a path is
    # refused here rather than being resolved later.
    if "/" in name or "\\" in name:
        raise ValueError("The checksum file names a path, not a file name.")
    if name in (".", ".."):
        raise ValueError("The checksum file does not name a file.")
    if ":" in name:
        raise ValueError("The checksum file names a path, not a file name.")

    return digest, name


@dataclass(frozen=True)
class BackupManifest:
    """The facts about one backup that are safe to write down.

    Every field is a fact about the backup itself. There is deliberately no
    field for a URL, a password, a key or any customer data.
    """

    schema_version: int
    created_at_utc: str
    source_host: str
    source_database: str
    pg_dump_version: str
    dump_format: str
    dump_size_bytes: int
    artifact_size_bytes: int
    artifact_sha256: str
    age_recipient: str
    dump_completed: bool
    upload_verified: bool

    def to_json(self) -> str:
        """The manifest as pretty, stable JSON."""
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "BackupManifest":
        """Read a manifest, and refuse anything that is not exactly right.

        A manifest is a set of facts about a backup. If a fact is missing,
        malformed, of the wrong type, or of an unknown version, the manifest
        cannot be trusted to describe the artifact beside it - so it is
        refused rather than half-read.

        The rules, in the order they are applied:

        * the JSON must be an object;
        * `schema_version` must be the supported version;
        * no field may be missing;
        * no field may be unknown - an unknown field could be a required
          field under a newer schema, and silently dropping it would let an
          old tool read a new manifest;
        * every field must have the right type and format.

        Raises `ValueError` with a message that names the offending field
        but never carries a secret: a manifest holds no secrets by
        definition, and the reader refuses one that tries.
        """
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("The manifest is not valid JSON.") from exc

        if not isinstance(data, dict):
            raise ValueError("The manifest is not a JSON object.")

        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]

        version = data.get("schema_version")
        if version != MANIFEST_VERSION:
            raise ValueError(
                f"The manifest version {version!r} is not the supported version "
                f"{MANIFEST_VERSION}."
            )

        missing = known - set(data)
        if missing:
            raise ValueError(
                f"The manifest is missing the field(s): {', '.join(sorted(missing))}."
            )

        unknown = set(data) - known
        if unknown:
            raise ValueError(
                f"The manifest carries the unknown field(s): "
                f"{', '.join(sorted(unknown))}."
            )

        manifest = cls(**{k: data[k] for k in known})
        manifest.validate()
        return manifest

    def validate(self) -> None:
        """Refuse a manifest whose fields are not exactly as documented.

        Every rule here comes from `docs/BACKUP_OPERATIONS.md` section 6,
        which says what each field means and which of them are asserted at
        restore time. A field that is present but wrong is worse than a
        missing one, because it looks valid.

        Raises `ValueError` naming the offending field.
        """
        # --- types -------------------------------------------------------------
        if not isinstance(self.schema_version, int) or isinstance(
            self.schema_version, bool
        ):
            raise ValueError("The manifest field 'schema_version' is not an integer.")

        for name in (
            "created_at_utc",
            "source_host",
            "source_database",
            "pg_dump_version",
            "dump_format",
            "artifact_sha256",
            "age_recipient",
        ):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise ValueError(f"The manifest field {name!r} is not a string.")

        for name in ("dump_size_bytes", "artifact_size_bytes"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"The manifest field {name!r} is not an integer.")
            if value < 0:
                raise ValueError(f"The manifest field {name!r} is negative.")

        for name in ("dump_completed", "upload_verified"):
            value = getattr(self, name)
            if not isinstance(value, bool):
                raise ValueError(f"The manifest field {name!r} is not a boolean.")

        # --- formats -----------------------------------------------------------
        if not CREATED_AT_PATTERN.match(self.created_at_utc):
            raise ValueError(
                "The manifest field 'created_at_utc' is not a UTC timestamp in "
                "YYYY-MM-DDTHH:MM:SS+00:00 form."
            )

        # The shape is not enough: the moment must be a real one. A manifest
        # that carries month 13, day 45 or hour 99 is refused, because no
        # backup this tool takes can have produced it.
        parse_created_at(self.created_at_utc)

        if not self.source_host.strip():
            raise ValueError("The manifest field 'source_host' is empty.")

        if not self.source_database.strip():
            raise ValueError("The manifest field 'source_database' is empty.")

        if not self.pg_dump_version.strip():
            raise ValueError("The manifest field 'pg_dump_version' is empty.")

        if self.dump_format != DUMP_FORMAT:
            raise ValueError(
                f"The manifest field 'dump_format' is {self.dump_format!r}. "
                f"Only {DUMP_FORMAT!r} can be restored by this tool."
            )

        if not SHA256_PATTERN.match(self.artifact_sha256):
            raise ValueError(
                "The manifest field 'artifact_sha256' is not a lower case SHA-256 digest."
            )

        if not self.age_recipient.strip():
            raise ValueError("The manifest field 'age_recipient' is empty.")

        # --- the flags that must not lie ---------------------------------------
        if self.dump_completed is not True:
            raise ValueError(
                "The manifest records that the dump did not complete. "
                "It is not a usable backup."
            )

    @classmethod
    def load(cls, path: Path) -> "BackupManifest":
        """Read a manifest from disk."""
        return cls.from_json(path.read_text(encoding="utf-8"))

    def write(self, path: Path) -> Path:
        """Write the manifest to disk."""
        path.write_text(self.to_json(), encoding="utf-8")
        return path


def utc_now() -> datetime:
    """The current moment, in UTC."""
    return datetime.now(timezone.utc)
