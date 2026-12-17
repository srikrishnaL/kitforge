"""sdk_server.py's tools over Streamable HTTP. ``python sdk_http.py PORT [--json]``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sdk_server import srv  # noqa: E402

if __name__ == "__main__":
    import uvicorn

    json_response = "--json" in sys.argv
    try:
        app = srv.streamable_http_app(json_response=json_response)
    except TypeError:  # SDK 1.x takes it in the settings
        srv.settings.json_response = json_response
        app = srv.streamable_http_app()
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
