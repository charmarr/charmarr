M=arrna-proof; A=$1; L=
end=$(( $(date +%s) + $2 ))
while [ $(date +%s) -lt $end ]; do
 s=$(kubectl -n $M get sts $A -o jsonpath='{.metadata.generation} {.status.observedGeneration} {.status.updateRevision} {.status.currentRevision}' 2>/dev/null)
 p=$(kubectl -n $M get pod $A-0 -o jsonpath='{.metadata.labels.controller-revision-hash} {.metadata.uid} {.metadata.deletionTimestamp}' 2>/dev/null)
 set -- $s; g=$1 o=$2 u=$3; set -- $p; v=no; [ "${o:-0}" -ge "${g:-1}" ] && [ "$1" = "$u" ] && v=CURRENT
 n="$v gen=$g obs=$o update=${u##*-} pod=${1##*-} uid=${2%%-*} del=${3:+yes}"; [ "$n" != "$L" ] && echo "$(date +%T.%3N) $n"; L=$n; sleep 0.15
done
