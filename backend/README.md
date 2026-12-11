# Interview Agent backend

FastAPI API, Celery workers and the LiveKit voice agent, one Python 3.13 package managed with
`uv`. All three run from the same image (`Dockerfile`); the process is chosen by the command.

- Set-up, running and troubleshooting: [../RUN.md](../RUN.md) (Windows + Docker) and
  [../README.md](../README.md) (overview, provider matrix, Make targets).
- Design: [../docs/DESIGN.md](../docs/DESIGN.md); API and policies: [../docs/AUTHZ.md](../docs/AUTHZ.md).
- Tests: `uv run pytest` (needs Postgres and Redis from the compose stack); lint and types:
  `uv run ruff check .`, `uv run mypy interview_agent`.
- Grading evaluation: [interview_agent/evals/README.md](interview_agent/evals/README.md).
