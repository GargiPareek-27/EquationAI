FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Run as a non-root user
RUN useradd --create-home --uid 1001 appuser
COPY --chown=appuser:appuser . .
USER appuser

EXPOSE 8000

# --proxy-headers + --forwarded-allow-ips so the rate limiter sees the real
# client IP behind Render/Vercel instead of the proxy's IP.
# NOTE: "*" is only safe when the app sits behind a trusted proxy; if exposed
# directly, clients could spoof X-Forwarded-For and dodge the limit.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
