"""Gunicorn settings for prod (docker-compose.prod.yml)."""


def post_fork(server, worker):
    """Threads don't survive the fork, so each worker starts reading the
    imports a restart left waiting (ADR 0004)."""
    import app

    app.start_reading()
