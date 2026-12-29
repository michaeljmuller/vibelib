#!/bin/bash
# Upload large files (m4bs, mostly) to the vibelib bucket, in parallel parts.
#
#   util/upload-to-bucket.sh FILE...
#   util/upload-to-bucket.sh --force FILE...    replace files that are already in the bucket
#
# PARTS (default 16) is how many parts are sent at once, and PART_SIZE (default
# 16MB) is how big each one is. More parts help until the connection is full:
#   PARTS=32 util/upload-to-bucket.sh ~/Downloads/*.m4b
#
# Credentials, endpoint and bucket come from src/docker/.env, as in the web app.
# Each file is stored under its own name at the bucket root, which is what the
# app does too. This only stores the file: to add it to the library, open /ingest
# and scan the bucket.
set -e

root="$(cd "$(dirname "$0")/.." && pwd)"
env_file="$root/src/docker/.env"

usage() { echo "usage: $0 [--force] FILE..." >&2; exit 2; }

force=
if [ "${1:-}" = "--force" ]; then force=1; shift; fi
[ $# -ge 1 ] || usage
case "$1" in -*) usage ;; esac

# Check every file first, so a typo does not surface an hour into the run.
for f in "$@"; do
  [ -f "$f" ] && [ -r "$f" ] || { echo "cannot read: $f" >&2; exit 1; }
done

# .env is docker-compose format, so read single keys instead of sourcing it.
env_val() {
  local v
  v=$(sed -n "s/^$1=//p" "$env_file" | head -1 | tr -d '\r' \
    | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/")
  [ -n "$v" ] || { echo "$1 is not set in $env_file" >&2; return 1; }
  printf '%s' "$v"
}

AWS_ACCESS_KEY_ID=$(env_val OBJECT_STORE_ACCESS_KEY_ID)
AWS_SECRET_ACCESS_KEY=$(env_val OBJECT_STORE_SECRET_ACCESS_KEY)
AWS_DEFAULT_REGION=$(env_val OBJECT_STORE_BUCKET_REGION)
bucket=$(env_val OBJECT_STORE_BUCKET_NAME)
endpoint=$(env_val OBJECT_STORE_BUCKET_ENDPOINT)
case "$endpoint" in http://*|https://*) ;; *) endpoint="https://$endpoint" ;; esac
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION

# The CLI takes its transfer settings only from a config file. A temporary one
# leaves ~/.aws alone, and keeps any profile there from changing this upload.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_SESSION_TOKEN AWS_REGION
export AWS_CONFIG_FILE="$tmp/config" AWS_SHARED_CREDENTIALS_FILE=/dev/null
export AWS_PAGER="" AWS_MAX_ATTEMPTS=10
# The CLI's newer checksum headers are not accepted by every S3-compatible store.
# Signing the payload has the store verify each part's SHA-256 instead.
cat > "$AWS_CONFIG_FILE" <<CONF
[default]
request_checksum_calculation = when_required
response_checksum_validation = when_required
s3 =
  preferred_transfer_client = classic
  max_concurrent_requests = ${PARTS:-16}
  multipart_threshold = ${PART_SIZE:-16MB}
  multipart_chunksize = ${PART_SIZE:-16MB}
  payload_signing_enabled = true
CONF

# Prints the object's size, or nothing if the key is free. Any other error stops
# the run: "could not tell" must not be taken for "not there".
remote_size() {
  if aws --endpoint-url "$endpoint" s3api head-object --bucket "$bucket" \
      --key "$1" --query ContentLength --output text 2>"$tmp/err"; then
    return 0
  fi
  grep -q '(404)' "$tmp/err" && return 0
  cat "$tmp/err" >&2
  return 1
}

for f in "$@"; do
  key=$(basename "$f")
  size=$(($(wc -c < "$f")))

  if [ -z "$force" ]; then
    there=$(remote_size "$key")
    if [ -n "$there" ]; then
      note="same size"
      [ "$there" = "$size" ] || note="DIFFERENT size: $there there, $size here"
      echo "skipped, already in the bucket ($note): $key"
      continue
    fi
  fi

  start=$SECONDS
  aws --endpoint-url "$endpoint" s3 cp "$f" "s3://$bucket/$key"

  there=$(remote_size "$key")
  [ "$there" = "$size" ] || { echo "size mismatch: $key is ${there:-missing}, expected $size" >&2; exit 1; }
  secs=$((SECONDS - start)); [ $secs -gt 0 ] || secs=1
  echo "stored $key: $((size / 1000000)) MB in ${secs}s ($((size * 8 / 1000000 / secs)) Mbit/s)"
done
