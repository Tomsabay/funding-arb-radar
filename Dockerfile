FROM python:3.12-slim
WORKDIR /app
COPY scanner.py mcp_server.py ./
CMD ["python3", "mcp_server.py"]
