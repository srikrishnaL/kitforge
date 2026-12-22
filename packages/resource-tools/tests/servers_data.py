"""Data the raw test server serves (shared with the README test)."""

PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJ"
       "RU5ErkJggg==")

RESOURCES = [
    {"uri": "docs://guide/intro", "name": "intro", "title": "Introduction",
     "description": "Getting started.", "mimeType": "text/markdown", "size": 42},
    {"uri": "docs://logo.png", "name": "logo", "mimeType": "image/png"},
    {"uri": "docs://data.bin", "name": "data", "mimeType": "application/octet-stream"},
]
TEMPLATES = [{"uriTemplate": "docs://guide/{topic}", "name": "guide",
              "description": "A guide page by topic."}]
