# SFMC MCP (Ollama + Claude)

This project exposes:
- **MCP server** (stdio) for Claude Desktop
- **Local Studio API** (HTTP) for `/tools`, `/run`, `/explain`, `/chat`

## 1) Setup

```bash
cd ~/Documents/sfmc_mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create `~/Documents/sfmc_mcp/.env`:

```env
SFMC_CLIENT_ID=...
SFMC_CLIENT_SECRET=...
SFMC_AUTH_BASE_URI=https://YOUR_SUBDOMAIN.auth.marketingcloudapis.com
SFMC_REST_BASE_URI=https://YOUR_SUBDOMAIN.rest.marketingcloudapis.com
SFMC_SOAP_BASE_URI=https://YOUR_SUBDOMAIN.soap.marketingcloudapis.com
# optional (recommended if multiple BUs)
SFMC_ACCOUNT_ID=123456789

# Ollama (optional)
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.1:8b
```

## 2) Run the MCP server (for Claude Desktop)

```bash
cd ~/Documents
source sfmc_mcp/.venv/bin/activate
python -m sfmc_mcp.server
```

## 3) Run the Studio API (optional)

```bash
cd ~/Documents
source sfmc_mcp/.venv/bin/activate
uvicorn sfmc_mcp.app:app --reload --port 8000
```

Open: http://127.0.0.1:8000/tools

## 4) Claude Desktop config.json

Use the venv python and run as a module to avoid import issues.

```json
{
  "mcpServers": {
    "sfmc": {
      "command": "/Users/lorenabao/Documents/sfmc_mcp/.venv/bin/python",
      "args": ["-m", "sfmc_mcp.server"]
    }
  }
}
```

## Notes

- The tools are **metadata-only** (no row-level reads).
- To use `/explain` and `/chat`, make sure Ollama is running:
  `ollama serve`
# sfmc_mcp
