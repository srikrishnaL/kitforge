"""Turn resources/* and prompts/* results into tool results a model can read."""

from __future__ import annotations

import base64
import binascii
from typing import Any, Dict, List, Optional

# Content types every tool-only client shows. Audio and other binaries become a note.
_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")


def text_result(text: str, *, error: bool = False) -> dict:
    result: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if error:
        result["isError"] = True
    return result


def _one_line(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _label(item: dict) -> str:
    """``"Title" (mime/type, 1.2 KB): description`` for a resource or template."""
    parts = []
    title = item.get("title") or item.get("name")
    if title:
        parts.append(f'"{_one_line(title, 120)}"')
    extra = []
    if item.get("mimeType"):
        extra.append(str(item["mimeType"]))
    if isinstance(item.get("size"), int):
        extra.append(_size(item["size"]))
    if extra:
        parts.append(f"({', '.join(extra)})")
    text = " ".join(parts)
    if item.get("description"):
        text += f": {_one_line(item['description'])}"
    return text


def _size(n: int) -> str:
    if n < 1024:
        return f"{n} bytes"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def render_resource_list(result: dict, templates: Optional[dict]) -> dict:
    resources = [r for r in result.get("resources") or [] if isinstance(r, dict)]
    lines: List[str] = []
    if resources:
        lines.append(f"{len(resources)} resource{'s' if len(resources) != 1 else ''}:")
        for r in resources:
            label = _label(r)
            lines.append(f"- {r.get('uri', '?')}" + (f"  {label}" if label else ""))
    elif templates is None or not (templates.get("resourceTemplates") or []):
        lines.append("The server lists no resources.")
    else:
        lines.append("The server lists no fixed resources.")
    tmpl = [t for t in (templates or {}).get("resourceTemplates") or [] if isinstance(t, dict)]
    if tmpl:
        lines.append("")
        lines.append("URI templates (fill in the {placeholders} and read the URI):")
        for t in tmpl:
            label = _label(t)
            lines.append(f"- {t.get('uriTemplate', '?')}" + (f"  {label}" if label else ""))
    cursor = result.get("nextCursor")
    if isinstance(cursor, str) and cursor:
        lines.append("")
        lines.append(f'More resources: call again with cursor "{cursor}".')
    return text_result("\n".join(lines))


def render_read(uri: str, result: dict) -> dict:
    contents = [c for c in result.get("contents") or [] if isinstance(c, dict)]
    if not contents:
        return text_result(f"{uri} is empty.")
    blocks: List[dict] = []
    many = len(contents) > 1
    for c in contents:
        c_uri = c.get("uri") or uri
        mime = c.get("mimeType")
        head = f"--- {c_uri}" + (f" ({mime})" if mime else "") + " ---\n" if many else ""
        if isinstance(c.get("text"), str):
            _add_text(blocks, head + c["text"])
        elif isinstance(c.get("blob"), str):
            if mime in _IMAGE_TYPES:
                if head:
                    _add_text(blocks, head.rstrip("\n"))
                blocks.append({"type": "image", "data": c["blob"], "mimeType": mime})
            else:
                _add_text(blocks, head + _binary_note(c_uri, mime, c["blob"]))
        else:
            _add_text(blocks, head + f"[{c_uri}: no text or data in the reply]")
    return {"content": blocks}


def page_text(result: dict, uri: str, offset: int, max_chars: Optional[int],
              tool: str = "read_resource") -> dict:
    """Cut the text of a ``render_read`` result to ``max_chars`` from ``offset``.

    The text blocks are taken as one text (they are joined already, except around images).
    Images come only with the first page. The last line says where the next page starts.
    """
    texts = [b["text"] for b in result.get("content", []) if b.get("type") == "text"]
    full = "\n\n".join(texts)
    if offset == 0 and (max_chars is None or len(full) <= max_chars):
        return result
    if offset >= len(full):
        return text_result(f"{tool}: offset {offset} is past the end of {uri} "
                           f"({len(full):,} characters)", error=True)
    end = len(full) if max_chars is None else min(len(full), offset + max_chars)
    part = full[offset:end]
    if end < len(full):
        note = (f"[characters {offset:,}-{end:,} of {len(full):,}. For the rest call {tool} "
                f'with uri "{uri}" and offset {end}.]')
    else:
        note = f"[characters {offset:,}-{end:,} of {len(full):,}: the end.]"
    blocks: List[dict] = [{"type": "text", "text": part + "\n\n" + note}]
    if offset == 0:
        blocks += [b for b in result.get("content", []) if b.get("type") != "text"]
    return {"content": blocks}


def _binary_note(uri: str, mime: Optional[str], blob: str) -> str:
    try:
        n = len(base64.b64decode(blob, validate=False))
    except (binascii.Error, ValueError):
        n = len(blob) * 3 // 4
    return (f"[{uri} is binary ({mime or 'unknown type'}, {_size(n)}); it can't be shown as "
            "text]")


def _add_text(blocks: List[dict], text: str) -> None:
    """Joins consecutive text into one block, so clients that read one block see it all."""
    if blocks and blocks[-1].get("type") == "text":
        blocks[-1]["text"] += "\n\n" + text
    else:
        blocks.append({"type": "text", "text": text})


def render_prompt_list(result: dict, prefix: str = "") -> dict:
    prompts = [p for p in result.get("prompts") or [] if isinstance(p, dict)]
    if not prompts:
        lines = ["The server lists no prompts."]
    else:
        lines = [f"{len(prompts)} prompt{'s' if len(prompts) != 1 else ''} "
                 f"(get one with {prefix}get_prompt):"]
        for p in prompts:
            line = f"- {p.get('name', '?')}"
            title = p.get("title")
            if title and title != p.get("name"):
                line += f' "{_one_line(title, 120)}"'
            if p.get("description"):
                line += f": {_one_line(p['description'])}"
            args = [a for a in p.get("arguments") or [] if isinstance(a, dict)]
            if args:
                described = []
                for a in args:
                    part = str(a.get("name", "?"))
                    if a.get("required"):
                        part += " (required)"
                    if a.get("description"):
                        part += f": {_one_line(a['description'], 160)}"
                    described.append(part)
                line += "\n  Arguments: " + "; ".join(described)
            else:
                line += "\n  No arguments."
            lines.append(line)
    cursor = result.get("nextCursor")
    if isinstance(cursor, str) and cursor:
        lines.append("")
        lines.append(f'More prompts: call again with cursor "{cursor}".')
    return text_result("\n".join(lines))


def render_prompt(name: str, result: dict) -> dict:
    head = f'Prompt "{name}"'
    if result.get("description"):
        head += f": {_one_line(result['description'])}"
    blocks: List[dict] = [{"type": "text", "text": head}]
    messages = [m for m in result.get("messages") or [] if isinstance(m, dict)]
    if not messages:
        blocks[0]["text"] += "\n\nThe prompt has no messages."
        return {"content": blocks}
    for m in messages:
        role = m.get("role") or "user"
        content = m.get("content")
        parts: List[dict] = []
        for part in content if isinstance(content, list) else [content]:
            _content(parts, part)
        if parts and parts[0].get("type") == "text":
            parts[0] = dict(parts[0], text=f"[{role}]\n{parts[0]['text']}")
        else:
            parts.insert(0, {"type": "text", "text": f"[{role}]"})
        for part in parts:
            if part["type"] == "text":
                _add_text(blocks, part["text"])
            else:
                blocks.append(part)
    return {"content": blocks}


def _content(blocks: List[dict], part: Any) -> None:
    if not isinstance(part, dict):
        return
    kind = part.get("type")
    if kind == "text" and isinstance(part.get("text"), str):
        _add_text(blocks, part["text"])
    elif kind == "image" and isinstance(part.get("data"), str):
        if part.get("mimeType") in _IMAGE_TYPES:
            blocks.append({"type": "image", "data": part["data"], "mimeType": part["mimeType"]})
        else:
            _add_text(blocks, f"[image ({part.get('mimeType') or 'unknown type'}) not shown]")
    elif kind == "audio":
        _add_text(blocks, f"[audio ({part.get('mimeType') or 'unknown type'}) not shown]")
    elif kind == "resource" and isinstance(part.get("resource"), dict):
        res = part["resource"]
        r_uri = res.get("uri", "?")
        if isinstance(res.get("text"), str):
            _add_text(blocks, f"--- {r_uri} ---\n{res['text']}")
        elif isinstance(res.get("blob"), str) and res.get("mimeType") in _IMAGE_TYPES:
            blocks.append({"type": "image", "data": res["blob"], "mimeType": res["mimeType"]})
        elif isinstance(res.get("blob"), str):
            _add_text(blocks, _binary_note(r_uri, res.get("mimeType"), res["blob"]))
    elif kind == "resource_link":
        label = _label(part)
        _add_text(blocks, f"[resource {part.get('uri', '?')}" + (f" {label}" if label else "")
                  + "]")
