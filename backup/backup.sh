#!/usr/bin/env bash
# Back up one instance: a pg_dump of its schema and a snapshot of each memory collection.
#   nightly  run each day at OTA_BACKUP_TIME. Catch up a missed run, retry a failed one hourly.
#   now      make one backup and exit.
# A file gets its final name only when it is complete. Guide: docs/guides/backup.md
set -uo pipefail
export LC_ALL=C
umask 077

DIR="${OTA_BACKUP_DIR:-/backup}"
KEEP_DAYS="${OTA_BACKUP_KEEP_DAYS:-7}"
AT="${OTA_BACKUP_TIME:-03:00}"
QDRANT="${OTA_QDRANT_URL:-}"
QDRANT="${QDRANT%/}"
INSTANCE="ota_${OTA_DEVICE_ID:-}"
RETRY_S=3600
STAMP_GLOB='[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z'

log() { printf '%s %s backup %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$2" >&2; }
die() { log ERROR "$1"; exit 1; }
stamp() { date -u -d "@$1" +%Y%m%dT%H%M%SZ; }

check_config() {
    [[ $INSTANCE =~ ^ota_[a-z0-9_]{1,40}$ ]] || die "OTA_DEVICE_ID is missing or not valid"
    [[ $KEEP_DAYS =~ ^[1-9][0-9]{0,3}$ ]] || die "OTA_BACKUP_KEEP_DAYS must be 1 to 9999"
    [[ $AT =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "OTA_BACKUP_TIME must be HH:MM"
    # The password goes to pg_dump in the environment: ps shows the arguments.
    local url="${OTA_DATABASE_URL:-}" encoded
    [[ $url =~ ^postgresql(\+[a-z0-9_]+)?://([^:/@]+)(:([^@]*))?@(.+)$ && $url != *password=* ]] ||
        die "OTA_DATABASE_URL is missing or not valid"
    DB_URL="postgresql://${BASH_REMATCH[2]}@${BASH_REMATCH[5]}"
    encoded="${BASH_REMATCH[4]//\\/\\\\}"
    printf -v PGPASSWORD '%b' "${encoded//%/\\x}"
    export PGPASSWORD
    unset OTA_DATABASE_URL
    chmod 700 "$DIR" && [[ -w $DIR ]] ||
        die "cannot use the backup directory: it must exist and belong to user $(id -u)"
}

# files NAME EXT: the complete backups of one item, oldest first.
files() { compgen -G "$DIR/$1_$STAMP_GLOB.$2" | sort; }
file_stamp() { local base="${1%.*}"; echo "${base##*_}"; }

# has_since NAME EXT STAMP: is there a backup from STAMP or later?
has_since() {
    local newest
    newest="$(files "$1" "$2" | tail -n 1)"
    [[ -n $newest && ! $(file_stamp "$newest") < $3 ]]
}

# prune NAME EXT: delete backups older than KEEP_DAYS, never the newest one.
prune() {
    local cutoff file
    cutoff="$(stamp $(($(date +%s) - KEEP_DAYS * 86400)))"
    files "$1" "$2" | sed '$d' | while IFS= read -r file; do
        [[ $(file_stamp "$file") < $cutoff ]] || continue
        rm -f -- "$file" && log INFO "deleted the old ${file##*/}"
    done
}

# save NAME EXT COMMAND...: COMMAND writes the file that it gets as its last argument.
save() {
    local file="$1_$(stamp "$(date +%s)").$2"
    local part="$DIR/.$file.partial"
    shift 2
    if "$@" "$part" && sync "$part" && mv -- "$part" "$DIR/$file"; then
        log INFO "saved $file, $(wc -c <"$DIR/$file" | tr -d ' ') bytes"
        return 0
    fi
    rm -f -- "$part"
    log ERROR "failed: $file"
    return 1
}

dump() {
    pg_dump -n "$INSTANCE" -Fc --no-owner --no-acl --no-password -d "$DB_URL" -f "$1" </dev/null &&
        pg_restore -l "$1" >/dev/null
}

# qdrant METHOD PATH [curl options]. The key goes through a file descriptor, not the arguments.
qdrant() {
    local method="$1" path="$2"
    shift 2
    curl -sS --fail --connect-timeout 10 --max-time 3600 -X "$method" "$@" \
        -H @<([[ -z ${OTA_QDRANT_KEY:-} ]] || printf 'api-key: %s\n' "$OTA_QDRANT_KEY") \
        "$QDRANT$path"
}

snapshot() {
    local path="/collections/$1/snapshots" part="$2" answer name size sum ok=1
    answer="$(qdrant POST "$path?wait=true")" || return 1
    IFS=$'\t' read -r name size sum < <(
        jq -r '.result | [.name, .size, .checksum // ""] | @tsv' <<<"$answer"
    )
    [[ ${name:-} =~ ^[A-Za-z0-9._-]+$ ]] || return 1
    if qdrant GET "$path/$name" -o "$part" && [[ $(wc -c <"$part") -eq $size ]] &&
        [[ -z $sum || $(sha256sum <"$part") == "$sum "* ]]; then
        ok=0
    fi
    qdrant DELETE "$path/$name?wait=true" >/dev/null ||
        log WARNING "the snapshot $name stays on the Qdrant server: delete it by hand"
    return "$ok"
}

# The memory collections of this device, for every embedding model.
collections() {
    local answer
    answer="$(qdrant GET /collections)" &&
        jq -r --arg ours "^${INSTANCE}_mem_[a-z0-9-]+\$" \
            '.result.collections[].name | select(test($ours))' <<<"$answer"
}

# backup_since STAMP: save each item that has no backup from STAMP or later. Then delete old files.
backup_since() (
    flock 9 || exit 1
    failed=0
    rm -f -- "$DIR"/."$INSTANCE"_*.partial
    if ! has_since "$INSTANCE" dump "$1"; then
        save "$INSTANCE" dump dump || failed=1
    fi
    prune "$INSTANCE" dump
    if [[ -n $QDRANT ]]; then
        if names="$(collections)"; then
            for name in $names; do
                if ! has_since "$name" snapshot "$1"; then
                    save "$name" snapshot snapshot "$name" || failed=1
                fi
                prune "$name" snapshot
            done
        else
            log ERROR "failed: cannot list the memory collections"
            failed=1
        fi
    fi
    exit "$failed"
) 9>"$DIR/.lock"

# Seconds since the last OTA_BACKUP_TIME, in the time zone TZ.
since_slot() {
    local h m s
    IFS=: read -r h m s < <(date +%H:%M:%S)
    echo $(((10#$h * 3600 + 10#$m * 60 + 10#$s - 10#${AT%:*} * 3600 - 10#${AT#*:} * 60 + 86400) % 86400))
}

nightly() {
    local pause
    log INFO "on: each day at $AT ${TZ:-UTC}, files stay $KEEP_DAYS days"
    while true; do
        if backup_since "$(stamp $(($(date +%s) - $(since_slot))))"; then
            pause=$((86400 - $(since_slot)))
        else
            pause=$((86400 - $(since_slot)))
            ((pause <= RETRY_S)) || pause=$RETRY_S
            log ERROR "the backup is not complete, next try in $pause s"
        fi
        sleep "$pause"
    done
}

case "${1:-}" in
    nightly) check_config; nightly ;;
    now) check_config; backup_since "$(stamp "$(date +%s)")" ;;
    *) echo "usage: ota-backup nightly|now" >&2; exit 2 ;;
esac
