"""Compatibility entrypoint — delegates to laika_server."""
from laika_server import app, create_app

if __name__ == "__main__":
    import os
    import uvicorn

    port = int(os.environ.get("LAIKA_PORT") or os.environ.get("PLUTO_BRIEF_PORT") or "8765")
    print(f"Laika running at http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
