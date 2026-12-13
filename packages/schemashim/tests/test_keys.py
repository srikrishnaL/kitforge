"""Property names Anthropic rejects: fix_keys, restore, the proxy's --fix-keys, and check/fix."""

import json
import subprocess
import sys
from pathlib import Path

from schemashim import check_keys, fix_keys
from schemashim.cli import main
from schemashim.keys import KEY_PATTERN, key_name, rename_map
from schemashim.proxy import SchemaProxy

SERVER = str(Path(__file__).parent / "servers" / "echo_server.py")

# Shapes from real reports: firefly-iii-mcp#6 (accounts[]), twilio-labs/mcp#53 (<from>),
# OData ($filter, @odata.type), and a key longer than 64 characters.
LONG = "x" * 70
SCHEMA = {
    "type": "object",
    "properties": {
        "accounts[]": {"type": "array", "items": {"type": "integer"}},
        "<from>": {"type": "string"},
        "$filter": {"type": "string"},
        "filter": {"type": "string"},  # already valid, so "$filter" can't take its name
        "body": {"type": "object", "properties": {"@odata.type": {"type": "string"},
                                                  "name": {"type": "string"}},
                 "required": ["@odata.type"]},
        "rows": {"type": "array", "items": {"$ref": "#/$defs/Row"}},
        LONG: {"type": "boolean"},
        "ok_key.v1-x": {"type": "string"},
    },
    "required": ["<from>", "accounts[]", "filter"],
    "$defs": {"Row": {"type": "object", "properties": {"cell value": {"type": "number"}}}},
}


def all_keys(s, out=None):
    out = [] if out is None else out
    if isinstance(s, dict):
        if isinstance(s.get("properties"), dict):
            out += list(s["properties"])
        for v in s.values():
            all_keys(v, out)
    elif isinstance(s, list):
        for v in s:
            all_keys(v, out)
    return out


def test_key_name():
    assert key_name("accounts[]") == "accounts"
    assert key_name("<from>") == "from"
    assert key_name("$filter") == "filter"
    assert key_name("@odata.type") == "odata.type"
    assert key_name("cell value") == "cell_value"
    assert key_name("ok_key.v1-x") == "ok_key.v1-x"
    assert key_name("ñame") == "ame"
    # twilio-labs/mcp#53: StartTime< and StartTime> must not both become "StartTime"
    assert key_name("StartTime<") == "StartTime_lt"
    assert key_name("StartTime>") == "StartTime_gt"
    assert key_name("DateCreated<=") == "DateCreated_lte"
    assert key_name("DateCreated>=") == "DateCreated_gte"
    assert key_name("[]").startswith("key_") and KEY_PATTERN.match(key_name("[]"))
    long = key_name(LONG)
    assert len(long) == 64 and long.startswith("xxxx") and long != key_name("y" * 70)


def test_collisions_and_stability():
    back = rename_map({"$filter": {}, "filter": {}, "filter[]": {}})
    assert "filter" not in back  # the real key keeps its name
    assert sorted(back.values()) == ["$filter", "filter[]"]
    assert len(set(back)) == 2 and all(KEY_PATTERN.match(k) for k in back)
    assert back == rename_map({"$filter": {}, "filter": {}, "filter[]": {}})


def test_fix_keys_renames_everywhere_and_keeps_original():
    before = json.dumps(SCHEMA, sort_keys=True)
    shim = fix_keys(SCHEMA)
    assert json.dumps(SCHEMA, sort_keys=True) == before
    assert not shim.ok
    assert all(KEY_PATTERN.match(k) for k in all_keys(shim.schema)), all_keys(shim.schema)
    props = shim.schema["properties"]
    assert "accounts" in props and "from" in props and "filter" in props
    assert props["filter"] == {"type": "string"}  # the real "filter", untouched
    assert set(shim.schema["required"]) == {"from", "accounts", "filter"}
    assert shim.schema["properties"]["body"]["required"] == ["odata.type"]
    assert "cell_value" in shim.schema["$defs"]["Row"]["properties"]
    paths = [p for p, _ in shim.renamed]
    assert "accounts[]" in paths and "body.@odata.type" in paths
    assert "$defs.Row.cell value" in paths
    assert check_keys(SCHEMA) == paths
    assert check_keys({"type": "object", "properties": {"a": {}}}) == []
    assert fix_keys({"type": "object", "properties": {"a": {}}}).ok


def test_restore_round_trip():
    shim = fix_keys(SCHEMA)
    props = shim.schema["properties"]
    dollar = next(k for k in props if k.startswith("filter_"))
    long = next(k for k in props if k.startswith("xxx"))
    args = {"accounts": [1, 2], "from": "+1555", dollar: "a eq 1", "filter": "plain",
            "body": {"odata.type": "#x", "name": "n"},
            "rows": [{"cell_value": 1.5}, {"cell_value": 2}], long: True,
            "ok_key.v1-x": "y"}
    assert shim.restore(args) == {
        "accounts[]": [1, 2], "<from>": "+1555", "$filter": "a eq 1", "filter": "plain",
        "body": {"@odata.type": "#x", "name": "n"},
        "rows": [{"cell value": 1.5}, {"cell value": 2}], LONG: True, "ok_key.v1-x": "y"}
    # unknown keys and wrong types pass through untouched
    assert shim.restore({"other": 1, "rows": "nope"}) == {"other": 1, "rows": "nope"}


def test_restore_recursive_ref_and_anyof():
    tree = {"type": "object", "$defs": {"Node": {"type": "object", "properties": {
        "node name": {"type": "string"},
        "children[]": {"type": "array", "items": {"$ref": "#/$defs/Node"}}}}},
        "properties": {"root": {"$ref": "#/$defs/Node"},
                       "pick": {"anyOf": [{"type": "object",
                                           "properties": {"$a": {"type": "string"}}},
                                          {"type": "object",
                                           "properties": {"$b": {"type": "string"}}}]}}}
    shim = fix_keys(tree)
    node = {"node_name": "a", "children": [{"node_name": "b", "children": [
        {"node_name": "c"}]}]}
    out = shim.restore({"root": node, "pick": {"b": "x"}})
    assert out == {"root": {"node name": "a", "children[]": [{"node name": "b", "children[]": [
        {"node name": "c"}]}]}, "pick": {"$b": "x"}}
    # a reference cycle that consumes no value does not loop
    loop = {"$defs": {"A": {"$ref": "#/$defs/B"}, "B": {"$ref": "#/$defs/A"}},
            "type": "object", "properties": {"$x": {"$ref": "#/$defs/A"}}}
    assert fix_keys(loop).restore({"x": {"y": 1}}) == {"$x": {"y": 1}}


def tool(schema, name="find"):
    return {"name": name, "description": "d", "inputSchema": schema}


def req(id_, method, params=None):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def test_proxy_hooks_keys_only():
    proxy = SchemaProxy(fix_keys=True, quiet=True)
    proxy.to_server(req(1, "tools/list"))
    out, _ = proxy.to_client({"jsonrpc": "2.0", "id": 1, "result": {"tools": [
        tool(SCHEMA), tool({"type": "object", "properties": {"q": {}}}, "plain")]}})
    tools = out["result"]["tools"]
    assert all(KEY_PATTERN.match(k) for k in all_keys(tools[0]["inputSchema"]))
    assert tools[0]["inputSchema"]["$defs"]  # no target: nothing else changes
    assert tools[1] == tool({"type": "object", "properties": {"q": {}}}, "plain")
    sent, _ = proxy.to_server(req(2, "tools/call", {"name": "find", "arguments": {
        "from": "a", "accounts": [3]}}))
    assert sent["params"]["arguments"] == {"<from>": "a", "accounts[]": [3]}
    same = req(3, "tools/call", {"name": "plain", "arguments": {"q": 1}})
    assert proxy.to_server(same)[0] is same


def test_proxy_hooks_keys_with_target():
    proxy = SchemaProxy("openai-strict", fix_keys=True, quiet=True)
    proxy.to_server(req(1, "tools/list"))
    out, _ = proxy.to_client({"jsonrpc": "2.0", "id": 1, "result": {"tools": [tool(SCHEMA)]}})
    schema = out["result"]["tools"][0]["inputSchema"]
    assert schema["additionalProperties"] is False and "$defs" not in schema
    assert all(KEY_PATTERN.match(k) for k in all_keys(schema))
    # strict mode makes optional fields required and nullable; both layers are undone
    args = {k: None for k in schema["properties"]}
    args.update({"from": "a", "accounts": [1], "filter": "f"})
    sent, _ = proxy.to_server(req(2, "tools/call", {"name": "find", "arguments": args}))
    assert sent["params"]["arguments"] == {"<from>": "a", "accounts[]": [1], "filter": "f"}


def test_proxy_end_to_end():
    proc = subprocess.Popen(
        [sys.executable, "-m", "schemashim", "proxy", "--fix-keys", "--",
         sys.executable, SERVER, "--bad-keys"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    replies = {}
    try:
        for m in (req(1, "tools/list"), req(2, "tools/call", {
                "name": "list_transactions",
                "arguments": {"accounts": [7], "from": "2026-01-01"}})):
            proc.stdin.write((json.dumps(m) + "\n").encode())  # a client waits for each reply
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            replies[reply["id"]] = reply
        _, err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err.decode()
    tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
    assert set(tools["list_transactions"]["inputSchema"]["properties"]) == {"accounts", "from"}
    assert tools["list_transactions"]["inputSchema"]["required"] == ["from"]
    sent = json.loads(replies[2]["result"]["content"][0]["text"])
    assert sent["arguments"] == {"accounts[]": [7], "<from>": "2026-01-01"}
    log = err.decode()
    assert "list_transactions: property accounts[] renamed to accounts" in log
    assert "Anthropic property names" in log


def write(tmp_path, data):
    p = tmp_path / "in.json"
    p.write_text(json.dumps(data))
    return str(p)


def test_cli_check_and_fix(tmp_path, capsys):
    path = write(tmp_path, {"tools": [tool(SCHEMA)]})
    assert main(["check", path, "--target", "anthropic"]) == 1
    out = capsys.readouterr().out
    assert "[anthropic] find: accounts[]: property name rejected" in out
    assert "--fix-keys sends it as accounts" in out
    assert main(["fix", path, "--target", "anthropic"]) == 0
    fixed = json.loads(capsys.readouterr().out)
    assert all(KEY_PATTERN.match(k) for k in all_keys(fixed[0]["inputSchema"]))
    clean = write(tmp_path, {"type": "object", "properties": {"q": {"type": "string"}}})
    assert main(["check", clean, "--target", "anthropic"]) == 0
    assert "OK: accepted as is by anthropic" in capsys.readouterr().out


def test_cli_proxy_needs_an_option(capsys):
    try:
        main(["proxy", "--", "x"])
    except SystemExit as exc:
        assert exc.code == 2
    assert "--fix-keys" in capsys.readouterr().err
