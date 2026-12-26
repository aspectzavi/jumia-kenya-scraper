# syntax=docker/dockerfile:1
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY jumia_scraper/ ./jumia_scraper/

# Default environment variables (overridable at runtime)
ENV DATABASE_URL=sqlite:////data/jumia.db \
    REQUESTS_PER_SECOND=1.0 \
    MAX_CONCURRENT_CATEGORIES=4 \
    MAX_CONCURRENT_DETAILS=8 \
    SCRAPE_CATEGORIES="smartphones,mobile-phones,tablets,laptops,televisions,refrigerators,washing-machines,air-conditioners,groceries,fashion,shoes,watches,beauty,baby-products,toys-games,home-office,furniture,kitchen-dining,sports-fitness,automotive,health,books" \
    SCRAPE_PAGES=1 \
    SCRAPE_ALL_PAGES=false \
    SCRAPE_DETAIL=false \
    SCRAPE_FORCE=false \
    SCRAPE_MAX_AGE=24 \
    SCRAPE_CONCURRENCY=4

# Create data directory for SQLite (if using SQLite)
RUN mkdir -p /data && chmod 777 /data

EXPOSE 5000

# Default command: run dashboard
CMD ["python", "-m", "jumia_scraper.dashboard"]

# Alternative commands (uncomment or override):
# CMD ["python", "-m", "jumia_scraper.cli", "--all", "--pages", "1"]
# CMD ["python", "-m", "jumia_scraper.cli", "--telegram-bot"]
# CMD ["python", "-m", "jumia_scraper.cli", "--schedule", "daily"]
