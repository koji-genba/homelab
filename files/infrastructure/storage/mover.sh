#!/bin/bash
SETTLE_MINUTES=${SETTLE_MINUTES:-30}
SRC=${SRC:-/mnt/cache-sata}
DST=${DST:-/mnt/tank-gen2/data/shared}
LOCKFILE=${MOVER_LOCKFILE:-/var/run/mover.lock}
LOGFILE=${MOVER_LOGFILE:-/var/log/mover.log}

exec >> "$LOGFILE" 2>&1

if ! mountpoint -q "$SRC" || ! mountpoint -q "$DST"; then
    echo "$(date '+%F %T') ERROR: $SRC or $DST not mounted, abort"
    exit 1
fi

exec 9>"$LOCKFILE"
if ! flock -n 9; then
    echo "$(date '+%F %T') already running, skip"
    exit 0
fi

echo "$(date '+%F %T') start (SETTLE_MINUTES=${SETTLE_MINUTES})"

errors=0
while IFS= read -r -d '' src_file; do
    rel="${src_file#$SRC/}"
    dst_file="$DST/$rel"

    source_before=$(stat -c '%Y:%u:%g' "$src_file" 2>/dev/null) || continue

    # /./ marks the start of the destination-relative path. With --relative,
    # rsync also creates the parent directories with their source metadata.
    if rsync -a --numeric-ids --relative "$SRC/./$rel" "$DST/"; then
        source_after=$(stat -c '%Y:%u:%g' "$src_file" 2>/dev/null)
        if [ "$source_before" != "$source_after" ]; then
            rm -f "$dst_file"
            echo "SKIP (modified during transfer): $rel"
        elif [ "$(stat -c '%u:%g' "$dst_file" 2>/dev/null)" != "${source_after#*:}" ]; then
            rm -f "$dst_file"
            echo "FAILED (owner mismatch): $rel"
            ((errors++))
        else
            rm -f "$src_file"
            echo "moved: $rel"
        fi
    else
        rm -f "$dst_file"
        echo "FAILED: $rel"
        ((errors++))
    fi
done < <(find "$SRC" -type f -cmin +${SETTLE_MINUTES} -print0)

find "$SRC" -mindepth 1 -type d -empty -delete

echo "$(date '+%F %T') done (errors=${errors})"

if [ "$errors" -gt 0 ]; then
    exit 1
fi
