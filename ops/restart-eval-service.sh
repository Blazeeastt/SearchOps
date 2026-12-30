#!/bin/sh
# Restarts one service of the evaluation stack, also when it is frozen.
docker unpause "searchops-eval-$1-1" > /dev/null 2>&1
exec docker restart -t 3 "searchops-eval-$1-1" > /dev/null
