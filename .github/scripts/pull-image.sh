#!/bin/bash
# CI: docker pull, tried four times, because Docker Hub now and then answers 502 and
# that says nothing about this repository. Only the download is tried again: what then
# runs in the image runs once, so a test that fails still fails.
set -euo pipefail
image=$1
for wait in 5 15 30; do
    docker pull -q "$image" && exit 0
    echo "::warning::docker pull $image failed; trying again in ${wait}s"
    sleep "$wait"
done
docker pull -q "$image"
