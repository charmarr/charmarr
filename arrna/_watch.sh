# Wakes the charm when the answer to a probe changes. Tests once a second.
# $1 port in hex, empty for a command; $2 number of words in the wake command;
# then the wake command and the probe: a URL, or a command.
port=$1
words=$2
shift 2

probe() {
    shift "$words"
    if [ -z "$port" ]; then
        "$@"
    elif command -v curl; then
        curl -fsS -m 2 -o /dev/null "$1"
    else
        wget -q -T 2 -O /dev/null "$1"
    fi
}

# Sets $socket to the ID of the listening socket. An app that restarted has a new one.
find_socket() {
    socket=
    [ -n "$port" ] || return 0
    for table in /proc/net/tcp /proc/net/tcp6; do
        [ -r "$table" ] || continue
        while read -r _ local _ state _ _ _ _ _ id _; do
            case "$state:$local" in
                0A:*:"$port") socket="$socket $id" ;;
                0A:* | st:*) ;;
                *) break ;; # Listening sockets come first.
            esac
        done <"$table"
    done
}

wake() {
    count=$words
    # Move the wake command behind the probe, then drop the probe.
    total=$#
    while [ "$count" -gt 0 ]; do
        set -- "$@" "$1"
        shift
        count=$((count - 1))
    done
    shift $((total - words))
    "$@"
}

last=none
while :; do
    now=down
    if probe "$@" >/dev/null 2>&1; then
        find_socket
        now="up$socket"
    fi
    # If waking failed, try again.
    if [ "$now" != "$last" ] && wake "$@" >/dev/null 2>&1; then
        last=$now
    fi
    sleep 1
done
