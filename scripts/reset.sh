#!/usr/bin/env bash
# Reset the database to the clean Part 2 seed so any scene can be re-run.
docker compose run --rm migrate python migrate.py reset
