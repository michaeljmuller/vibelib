#!/bin/bash
# Write the thumbnails that are missing for covers already on disk. New covers
# get one at ingest, and the app makes a missing one the first time it is asked
# for, so this is optional: run it to make them all at once, for example after
# restoring the covers, and with --force after changing covers.THUMB_EDGE.
#
#   util/thumbs.sh          fill in what is missing (safe to re-run)
#   util/thumbs.sh --force  rebuild every thumbnail
#
# Originals are only read. Thumbnails land in data/covers/{epub,m4b}/thumb/.
set -e
cd "$(dirname "$0")/../src/docker"

# --no-deps: this walks the covers mount and touches neither the database nor
# the bucket, so there is no healthy db to wait on.
exec docker compose run --rm --no-deps --build \
  --entrypoint python web -m web.thumbs "$@"
