last=; while :; do if timeout 2 sh -c "$1" >/dev/null 2>&1; then now=up; else now=down; fi
[ "$now" = "$last" ] || { last=$now; echo "$(date -u +%T.%3N) $now"; $2 state=$now >/dev/null; }; sleep 1; done
