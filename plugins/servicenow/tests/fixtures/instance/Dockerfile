FROM python:3.12-slim

RUN useradd --system --uid 10001 --no-create-home fixture
WORKDIR /app
COPY server.py seed.json ./
USER 10001
ENV PORT=8080
EXPOSE 8080
CMD ["python3", "server.py"]
