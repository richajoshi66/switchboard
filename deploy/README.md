# Putting the demo online

**Not deployed yet.** CI builds this container and checks that it opens. A real call through it has not been made.

It needs a host for one container (about 2 GB of memory; more processors mean faster answers), and three accounts with free plans: a PostgreSQL 18 database such as Neon, a LiveKit Cloud project, and a Gemini API key. Check each plan's current limits first.

```sh
docker build -f deploy/Dockerfile -t switchboard .
docker run -p 8080:8080 --env-file path/to/.env switchboard
```

| Variable                                                                                      | What it is                                                                                     |
| --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `SWITCHBOARD_DATABASE_URL`                                                                    | `postgresql+asyncpg://…`. **The demo empties this database** when it starts and every 24 hours |
| `SWITCHBOARD_STAFF_TOKEN`                                                                     | opens `/staff`; at least 24 characters                                                         |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`                                        | from the LiveKit project                                                                       |
| `GEMINI_API_KEY`                                                                              | from Google AI Studio                                                                          |
| `DEMO_MAX_CALL_SECONDS`, `DEMO_CALLS_AT_ONCE`, `DEMO_CALLS_PER_VISITOR`, `DEMO_DAILY_MINUTES` | limits; 180, 1, 3 and 60 when not set                                                          |
| `PORT`                                                                                        | 8080 when not set                                                                              |

- Put it behind exactly one HTTPS proxy. Browsers give a page the microphone only over HTTPS, and the limit per visitor trusts the last `X-Forwarded-For` address.
- Run one copy. The limits live in its memory.
- To take the demo down, delete the database too. A stopped container empties nothing.
