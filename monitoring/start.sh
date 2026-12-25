#!/bin/sh
set -eu
case "$SCRAPE_SECONDS" in
  5|6|7|8|9|10|11|12|13|14|15) ;;
  *) echo "SCRAPE_SECONDS must be 5 to 15"; exit 1 ;;
esac
sed "s/scrape_interval: 5s/scrape_interval: ${SCRAPE_SECONDS}s/" /config/prometheus.yml >/tmp/prometheus.yml
cp /config/rules/recording.yml /tmp/recording.yml
promtool check rules /tmp/recording.yml
promtool check config /tmp/prometheus.yml
exec /bin/prometheus --config.file=/tmp/prometheus.yml --storage.tsdb.path=/prometheus --storage.tsdb.retention.time=7d --storage.tsdb.retention.size=1GB
