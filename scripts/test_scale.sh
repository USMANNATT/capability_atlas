#!/bin/sh
set -eu
exec sh "$(dirname "$0")/test_postgres.sh" python tests/scale_demo.py
