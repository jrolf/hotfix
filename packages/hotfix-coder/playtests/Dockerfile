# Playtest image. The container is the closed world: the Textual pilot, the
# session engine, the tools, and any scenario stubs all run in here. The host
# mounts only the record directory and the debrief vault.
#
# Build from the monorepo root:
#   python -m hotfix_coder.playtest image
# which runs:
#   docker build -f packages/hotfix-coder/playtests/Dockerfile -t hotfix-playtest .

FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ripgrep ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/hotfix
COPY packages/hotfix-harness /opt/hotfix/packages/hotfix-harness
COPY packages/hotfix-lite /opt/hotfix/packages/hotfix-lite
COPY packages/hotfix-studio /opt/hotfix/packages/hotfix-studio
COPY packages/hotfix-coder /opt/hotfix/packages/hotfix-coder
COPY pyproject.toml /opt/hotfix/pyproject.toml

RUN pip install --no-cache-dir \
    /opt/hotfix/packages/hotfix-harness \
    /opt/hotfix/packages/hotfix-lite \
    /opt/hotfix/packages/hotfix-studio \
    /opt/hotfix/packages/hotfix-coder

COPY packages/hotfix-coder/playtests /opt/hotfix-playtests

ENV HOTFIX_PLAYTEST_INSIDE=1
ENV HOTFIX_HOME=/playtest/home
ENV HOTFIX_PLAYTEST_DATA=/opt/hotfix-playtests
ENV PYTHONUNBUFFERED=1

WORKDIR /playtest
ENTRYPOINT ["python", "-m", "hotfix_coder.playtest"]
