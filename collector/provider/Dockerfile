# Monicomm provider poller. Python standard library only: no packages to install, nothing fetched at run time.
FROM python:3.12.8-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY monicomm_provider ./monicomm_provider
ENTRYPOINT ["python", "-m", "monicomm_provider.main"]
