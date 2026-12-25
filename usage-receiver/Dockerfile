# The usage summary receiver. Built from the repository's root, so it carries the gateway's own field list:
#   docker build -f usage-receiver/Dockerfile .
FROM python:3.12-slim
WORKDIR /app
COPY usage-receiver/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY usage-receiver/receiver.py gateway/usage_schema.py gateway/usage_names.json ./
USER 65534:65534
ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
# no access log: a request's address is never written
CMD ["uvicorn", "receiver:app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--log-level", "critical", "--no-proxy-headers"]
