# Channel meme search: one image for the bot, the nightly job and setup commands.
# Code lives in /app, the instance (.env, archive/, index/, state/, work/) in /data.
FROM python:3.12-slim

# ffmpeg takes frames from videos for the describer; tzdata makes TZ work.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*

# Match the owner of ./data on the host (see AGENTS.md if yours is not 1000).
ARG APP_UID=1000
ARG APP_GID=1000
RUN groupadd --gid "$APP_GID" cms \
    && useradd --uid "$APP_UID" --gid "$APP_GID" --no-create-home --shell /usr/sbin/nologin cms \
    && mkdir -p /data && chown cms:cms /data

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY cms /app/cms

ENV CMS_HOME=/data \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER cms
# Commands run in the instance directory, as the code expects.
WORKDIR /data
CMD ["python", "-m", "cms.bot"]
