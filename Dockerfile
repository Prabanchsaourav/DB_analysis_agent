FROM python:3.13-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set working directory
WORKDIR /app

# Install system dependencies
# libpq5 is the Postgres client library psycopg2 links against; postgresql-client
# gives us psql, which the read-only verification steps in the README use.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY src/ ./src/
COPY sample/ ./sample/

# Create directory for generated reports
RUN mkdir -p output

# Expose the application port
EXPOSE 8002

# Run the FastAPI server
CMD ["python", "src/server.py"]
