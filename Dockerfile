FROM python:3.12-slim
WORKDIR /srv/twiggy
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 twiggy
COPY app app
COPY data data
RUN mkdir -p var && chown -R twiggy:twiggy var
USER twiggy
ENV TWIGGY_DB=/srv/twiggy/var/twiggy.sqlite3
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
