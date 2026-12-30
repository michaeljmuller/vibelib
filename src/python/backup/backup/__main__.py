"""Nightly pg_dump of the library database, and a copy of its covers, to object
storage.

    python3 -m backup               the nightly loop (the container default)
    python3 -m backup now           back up once
    python3 -m backup list          list the dumps in the bucket
    python3 -m backup fetch <key>   download one dump to /backups (data/backups)
    python3 -m backup fetch-covers  download the covers that are not in data/covers
    python3 -m backup s3-test       write, read and delete one object

A dump is the same pg_dump custom format that util/dump.sh writes, so a fetched
dump restores with `util/dump.sh restore data/backups/<key>`.

The bucket has one copy of each cover, under covers/. A run uploads only the new
and changed ones, and never deletes one.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .plan import (COVERS_PREFIX, PREFIX, dump_name, is_cover, is_ours, parse_hhmm,
                   schedule_disabled, seconds_until, select_prunable)
from .storage import ObjectStore, config_summary, diagnose, missing_settings

log = logging.getLogger("backup")

RUN_AT = os.environ.get("RUN_AT", "03:30")
RETAIN = int(os.environ.get("BACKUP_RETAIN", "30"))
FETCH_DIR = Path(os.environ.get("FETCH_DIR", "/backups"))
COVERS_DIR = Path(os.environ.get("COVERS_DIR", "/covers"))


def dump(out: Path) -> None:
    """pg_dump over the compose network. PGHOST, PGUSER, PGPASSWORD etc. come
    from the environment, as libpq reads them."""
    subprocess.run(["pg_dump", "-Fc", "--no-password", "-f", str(out)], check=True)


def backup_once() -> int:
    store = ObjectStore.from_env()
    if store is None:
        missing = ", ".join(missing_settings(dict(os.environ)))
        log.warning("object storage is not configured (%s); no backup taken", missing)
        return 1
    # Both, whatever happens to the other.
    return max(backup_database(store), backup_covers(store))


def _failed(what: str, exc: Exception) -> int:
    log.error("%s FAILED: %s: %s", what, type(exc).__name__, exc)
    if not isinstance(exc, subprocess.CalledProcessError):
        log.error("%s", diagnose(exc))
    return 1


def backup_database(store: ObjectStore) -> int:
    now = datetime.now(timezone.utc)
    key = dump_name(now)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / key
            dump(path)
            size = path.stat().st_size
            store.upload(path, key)
        log.info("uploaded %s (%.1f MiB)", key, size / 2**20)

        # Only after a successful upload, so a run of failures never prunes the
        # good dumps away.
        pruned = select_prunable(store.list_keys(PREFIX), RETAIN)
        store.delete(pruned)
        if pruned:
            log.info("deleted %d old dump(s), keeping %d", len(pruned), RETAIN)
    except Exception as exc:
        return _failed("backup", exc)
    return 0


def backup_covers(store: ObjectStore) -> int:
    try:
        if not COVERS_DIR.is_dir():
            raise FileNotFoundError(f"{COVERS_DIR} is not mounted")
        stored = store.etags(COVERS_PREFIX)
        covers = uploaded = 0
        for path in sorted(COVERS_DIR.rglob("*")):
            name = path.relative_to(COVERS_DIR).as_posix()
            if not is_cover(name):
                continue
            covers += 1
            md5 = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
            if stored.get(COVERS_PREFIX + name) != md5:
                store.upload_small(path, COVERS_PREFIX + name)
                uploaded += 1
        log.info("covers: %d, of which %d new or changed and uploaded", covers, uploaded)
    except Exception as exc:
        return _failed("backup of the covers", exc)
    return 0


def fetch_covers() -> int:
    """For a new or emptied data/covers. A cover that is there is left alone: it
    may be newer than the one in the bucket."""
    store = ObjectStore.from_env()
    if store is None:
        log.error("object storage is not configured")
        return 1
    fetched = present = 0
    try:
        for key in store.list_keys(COVERS_PREFIX):
            name = key.removeprefix(COVERS_PREFIX)
            if not is_cover(name):
                continue
            out = COVERS_DIR / name
            if out.exists():
                present += 1
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            part = out.with_name(out.name + ".part")
            store.download(key, part)
            part.replace(out)
            fetched += 1
    except Exception as exc:
        return _failed("fetching the covers", exc)
    log.info("covers: %d downloaded to data/covers, %d were there already", fetched, present)
    return 0


def list_dumps() -> int:
    store = ObjectStore.from_env()
    if store is None:
        log.error("object storage is not configured")
        return 1
    for key in sorted(k for k in store.list_keys(PREFIX) if is_ours(k)):
        print(key)
    return 0


def fetch(key: str) -> int:
    store = ObjectStore.from_env()
    if store is None:
        log.error("object storage is not configured")
        return 1
    FETCH_DIR.mkdir(parents=True, exist_ok=True)
    out = FETCH_DIR / Path(key).name
    if out.exists():
        log.error("%s already exists; move it aside first", out)
        return 1
    store.download(key, out)
    log.info("wrote data/backups/%s. Restore it with: util/dump.sh restore data/backups/%s",
             out.name, out.name)
    return 0


def s3_test() -> int:
    """The round trip covers every permission a backup needs. A credential that
    can write but not delete passes a connection check, then fails at retention."""
    env = dict(os.environ)
    for label, value in config_summary(env):
        log.info("%-11s %s", label, value)
    missing = missing_settings(env)
    if missing:
        log.error("missing: %s", ", ".join(missing))
        return 1

    key = f"s3-test-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.txt"
    payload = f"vibelib backup storage test {key}\n".encode()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            store = ObjectStore.from_env()
            local = Path(tmp) / "out"
            local.write_bytes(payload)
            store.upload(local, key)
            log.info("wrote %s", key)
            count = sum(1 for k in store.list_keys() if is_ours(k))
            log.info("listed the bucket: %d dump(s)", count)
            back = Path(tmp) / "back"
            store.download(key, back)
            if back.read_bytes() != payload:
                log.error("the object read back does not match")
                return 1
            log.info("read it back")
            store.delete([key])
            log.info("deleted it")
        except Exception as exc:
            log.error("%s: %s", type(exc).__name__, exc)
            log.error("%s", diagnose(exc))
            return 1
    log.info("object storage works")
    return 0


def watch() -> int:
    if schedule_disabled(RUN_AT):
        # Idle rather than exit, so the restart policy does not loop it.
        log.info('RUN_AT=never: the nightly backup is off. Run one with '
                 '`docker compose run --rm backup python3 -m backup now`.')
        while True:
            time.sleep(3600)
    try:
        parse_hhmm(RUN_AT)
    except ValueError as exc:
        log.error("%s", exc)
        return 2
    log.info("backing up nightly at %s (%s), keeping %d", RUN_AT, os.environ.get("TZ", "UTC"), RETAIN)
    while True:
        time.sleep(seconds_until(RUN_AT, datetime.now()))
        backup_once()
        time.sleep(60)  # out of the target minute, so it does not fire twice


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    parser = argparse.ArgumentParser(prog="backup")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("watch", help="the nightly loop (default)")
    sub.add_parser("now", help="back up once")
    sub.add_parser("list", help="list the dumps in the bucket")
    fetch_cmd = sub.add_parser("fetch", help="download one dump to data/backups")
    fetch_cmd.add_argument("key")
    sub.add_parser("fetch-covers", help="download the covers that are not in data/covers")
    sub.add_parser("s3-test", help="check the object storage settings")
    args = parser.parse_args(argv)

    if args.command == "now":
        return backup_once()
    if args.command == "list":
        return list_dumps()
    if args.command == "fetch":
        return fetch(args.key)
    if args.command == "fetch-covers":
        return fetch_covers()
    if args.command == "s3-test":
        return s3_test()
    return watch()


if __name__ == "__main__":
    raise SystemExit(main())
