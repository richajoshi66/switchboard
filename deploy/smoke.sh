#!/bin/sh
# Start the built image against a throwaway database, and check that it opens.
# No call is made: that needs a LiveKit project and a model key.
set -eu
docker network create smoke
docker run --detach --name smoke-pg --network smoke \
  --env POSTGRES_USER=switchboard --env POSTGRES_HOST_AUTH_METHOD=trust postgres:18
docker run --detach --name smoke-app --network smoke --publish 8080:8080 \
  --env SWITCHBOARD_DATABASE_URL=postgresql+asyncpg://switchboard@smoke-pg:5432/switchboard \
  --env SWITCHBOARD_STAFF_TOKEN=only-for-this-smoke-test --env GEMINI_API_KEY=none \
  --env LIVEKIT_URL=wss://example.invalid --env LIVEKIT_API_KEY=none --env LIVEKIT_API_SECRET=none \
  --restart on-failure:5 switchboard
trap 'docker logs smoke-app | tail -40' EXIT
timeout 240 sh -c 'until curl -sf localhost:8080/health; do sleep 2; done'
curl -sf localhost:8080/ | grep -q 'id="root"'
curl -sf localhost:8080/api/v1/public/businesses | grep -q "Willow Street"
test "$(curl -s -o /dev/null -w '%{http_code}' localhost:8080/api/v1/calls)" = 404
