#!/bin/sh
# Starts a throwaway Postgres for the test-suite on localhost:55871. Safe to re-run.
docker rm -f talent-test-db >/dev/null 2>&1
docker run -d --name talent-test-db -e POSTGRES_USER=talent -e POSTGRES_PASSWORD=talent \
  -e POSTGRES_DB=talent_test -p 55871:5432 postgres:16 >/dev/null
until docker exec talent-test-db pg_isready -U talent -d talent_test >/dev/null 2>&1; do sleep 1; done
echo "test db ready: postgresql+psycopg://talent:talent@localhost:55871/talent_test"
