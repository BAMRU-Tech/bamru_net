#!/bin/sh
# Regenerates requirements/prod.txt and requirements/test-only.txt from prod.in and test-only.in.
# pip-compile keeps every version already pinned, and changes only what the edited root files require.
# Needs pip-tools (pip install pip-tools==7.7.0) on Python 3.13.
set -eu
cd "$(dirname "$0")/../requirements"
for name in prod test-only; do
    pip-compile --quiet --strip-extras --allow-unsafe --no-emit-index-url --output-file=$name.txt $name.in
done
