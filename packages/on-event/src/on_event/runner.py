"""The watch loop: poll or stream one subscription and hand each new event to a handler."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

from .rpc import (FORBIDDEN, HEADER_MISMATCH, INVALID_PARAMS, METHOD_NOT_FOUND, NOT_FOUND,
                  SUBSCRIPTION_ID, UNSUPPORTED, Client, McpError,
                  StreamIdle, TransportError)
from .state import State

#: Errors that end a subscription: retrying the same request cannot succeed.
TERMINAL_CODES = (INVALID_PARAMS, METHOD_NOT_FOUND, NOT_FOUND, FORBIDDEN, UNSUPPORTED)

DEFAULT_POLL_SECONDS = 30.0

#: Several subscriptions (``mcp-on-event run``) print to one stdout: one line at a time.
_STDOUT = threading.Lock()


class Terminated(Exception):
    """The server rejected or ended the subscription."""


class HandlerFailed(Exception):
    """The command failed for an event and --on-error stop was given."""


def occurrence(params: Dict[str, Any]) -> Dict[str, Any]:
    """An event occurrence without the stream's subscription id in ``_meta``."""
    occ = dict(params)
    meta = occ.get("_meta")
    if isinstance(meta, dict) and SUBSCRIPTION_ID in meta:
        meta = {k: v for k, v in meta.items() if k != SUBSCRIPTION_ID}
        if meta:
            occ["_meta"] = meta
        else:
            occ.pop("_meta")
    return occ


def event_env(occ: Dict[str, Any], server: str) -> Dict[str, str]:
    data = occ.get("data")
    return {
        "MCP_EVENT_ID": str(occ.get("eventId", "")),
        "MCP_EVENT_NAME": str(occ.get("name", "")),
        "MCP_EVENT_TIMESTAMP": str(occ.get("timestamp", "")),
        "MCP_EVENT_DATA": json.dumps(data if data is not None else {}, ensure_ascii=False),
        "MCP_EVENT_SERVER": server,
    }


class Handler:
    """Runs a shell command per event; the payload goes in env vars and stdin, never argv."""

    def __init__(self, command: Optional[str], server: str, timeout: Optional[float] = None,
                 log: Callable[[str], None] = lambda s: None):
        self.command = command
        self.server = server
        self.timeout = timeout
        self.log = log

    def __call__(self, occ: Dict[str, Any]) -> bool:
        line = json.dumps(occ, ensure_ascii=False)
        if not self.command:
            with _STDOUT:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            return True
        env = dict(os.environ)
        env.update(event_env(occ, self.server))
        try:
            proc = subprocess.run(self.command, shell=True, input=(line + "\n").encode("utf-8"),
                                  env=env, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.log(f"the command for event {occ.get('eventId')} ran over {self.timeout:g}s "
                     "and was stopped")
            return False
        except OSError as exc:
            self.log(f"cannot run the command: {exc}")
            return False
        if proc.returncode != 0:
            self.log(f"the command for event {occ.get('eventId')} exited with {proc.returncode}")
            return False
        return True

    def gap(self, command: Optional[str], name: str, cursor: Optional[str]) -> None:
        if not command:
            return
        env = dict(os.environ)
        env.update({"MCP_EVENT_NAME": name, "MCP_EVENT_GAP": "1",
                    "MCP_EVENT_CURSOR": cursor or "", "MCP_EVENT_SERVER": self.server})
        try:
            proc = subprocess.run(command, shell=True, env=env, stdin=subprocess.DEVNULL,
                                  timeout=self.timeout)
            if proc.returncode != 0:
                self.log(f"the --on-gap command exited with {proc.returncode}")
        except (subprocess.TimeoutExpired, OSError) as exc:
            self.log(f"the --on-gap command failed: {exc}")


class Watcher:
    """Keeps one subscription running and hands each new event to ``handler``."""

    def __init__(self, connect: Callable[[], Client], name: str, arguments: Dict[str, Any],
                 state: State, handler: Handler, *, mode: str = "poll",
                 on_error: str = "continue", on_gap: Optional[str] = None,
                 max_age_ms: Optional[int] = None, max_events: Optional[int] = None,
                 min_interval: float = 1.0, heartbeat_ms: Optional[int] = None,
                 log: Callable[[str], None] = lambda s: None,
                 sleep: Callable[[float], None] = time.sleep):
        self.connect = connect
        self.name = name
        self.arguments = arguments
        self.state = state
        self.handler = handler
        self.mode = mode
        self.on_error = on_error
        self.on_gap = on_gap
        self.max_age_ms = max_age_ms
        self.max_events = max_events
        self.min_interval = min_interval
        self.heartbeat_ms = heartbeat_ms
        self.log = log
        self.sleep = sleep
        self.client: Optional[Client] = None
        self.handled = 0
        self.stream = None

    # --- shared ----------------------------------------------------------------------
    def _client(self) -> Client:
        if self.client is None:
            self.client = self.connect()
        return self.client

    def _drop_client(self) -> None:
        if self.client is not None:
            try:
                self.client.close()
            except Exception:  # noqa: BLE001 - closing a broken connection
                pass
            self.client = None

    def _deliver(self, occ: Dict[str, Any]) -> None:
        event_id = occ.get("eventId")
        if self.state.is_seen(event_id):
            self.log(f"skipped event {event_id}: already handled")
            return
        if self.handler(occ):
            self.state.mark_seen(event_id)
            self.handled += 1
            return
        if self.on_error == "stop":
            self.state.save()  # keeps the old cursor, so the event comes again next run
            raise HandlerFailed(f"the command failed for event {event_id}")
        self.state.mark_seen(event_id)

    def _gap(self, cursor: Optional[str]) -> None:
        self.log(f"the server skipped events for {self.name} (truncated: true); "
                 "events from the gap are lost")
        self.handler.gap(self.on_gap, self.name, cursor)

    def _mcp_error(self, exc: McpError, retried_headers: bool) -> bool:
        """Decide what an error means. True: retry now (headers refreshed)."""
        if exc.code == HEADER_MISMATCH and not retried_headers:
            self._client().list_events()
            return True
        if exc.code in TERMINAL_CODES or exc.code == HEADER_MISMATCH:
            raise Terminated(f"the server refused the subscription: {exc}")
        return False

    def _backoff(self, attempt: int) -> float:
        return min(60.0, 2.0 ** min(attempt, 6)) * (0.5 + random.random() / 2)

    # --- poll ------------------------------------------------------------------------
    def poll_once(self) -> Dict[str, Any]:
        """One poll and its events. Returns the result."""
        had_cursor = self.state.cursor is not None
        retried = False
        while True:
            try:
                result = self._client().poll(self.name, self.arguments, self.state.cursor,
                                             self.max_age_ms, self.max_events)
                break
            except McpError as exc:
                if self._mcp_error(exc, retried):
                    retried = True
                    continue
                raise
        events = result.get("events") or []
        cursor = result.get("cursor")
        if result.get("truncated") and had_cursor:
            self._gap(cursor if isinstance(cursor, str) else None)
        for occ in events:
            if isinstance(occ, dict):
                self._deliver(occurrence(occ))
        self.state.cursor = cursor if isinstance(cursor, str) else None
        self.state.save()
        return result

    def run_poll(self, once: bool = False) -> int:
        attempt = 0
        first = self.state.cursor is None and not self.state.exists
        while True:
            try:
                result = self.poll_once()
            except (TransportError, McpError) as exc:
                if once:
                    raise
                self.log(f"poll failed: {exc}")
                self._drop_client()
                wait = self._backoff(attempt)
                attempt += 1
                self.log(f"retrying in {wait:.0f}s")
                self.sleep(wait)
                continue
            attempt = 0
            if first:
                first = False
                self.log(f"subscribed to {self.name}; events from now on will run the command")
            events = result.get("events") or []
            if result.get("hasMore") and events:
                continue  # drain the backlog now
            if once:
                return 0
            next_ms = result.get("nextPollMs")
            wait = next_ms / 1000.0 if isinstance(next_ms, (int, float)) and next_ms >= 0 else DEFAULT_POLL_SECONDS
            self.sleep(max(self.min_interval, wait))

    # --- push ------------------------------------------------------------------------
    def _set_cursor(self, params: Dict[str, Any]) -> None:
        cursor = params.get("cursor")
        self.state.cursor = cursor if isinstance(cursor, str) else None
        self.state.save()

    def stream_once(self) -> bool:
        """One events/stream request until it ends. True when it was confirmed active."""
        client = self._client()
        had_cursor = self.state.cursor is not None
        suggested = self.heartbeat_ms or 30000
        stream = client.open_stream(self.name, self.arguments, self.state.cursor,
                                    self.max_age_ms, self.heartbeat_ms,
                                    idle=3 * suggested / 1000.0 + 5)
        self.stream = stream
        active = False
        try:
            for msg in stream:
                if "method" not in msg:
                    if "error" in msg:
                        raise McpError.from_error(msg["error"])
                    raise TransportError("the server ended the push stream")
                method = msg["method"]
                params = msg.get("params") or {}
                if method == "notifications/events/active":
                    if not active:
                        self.log(f"subscribed to {self.name} (push)")
                    active = True
                    if params.get("truncated") and (had_cursor or self.state.cursor):
                        self._gap(params.get("cursor"))
                    self._set_cursor(params)  # an absent cursor means null (no replay)
                    granted = params.get("heartbeatMs")
                    if isinstance(granted, (int, float)) and granted > 0:
                        stream.set_idle(3 * granted / 1000.0)
                elif method == "notifications/events/event":
                    self._deliver(occurrence(params))
                    self._set_cursor(params)
                elif method == "notifications/events/heartbeat":
                    self._set_cursor(params)
                elif method == "notifications/events/error":
                    err = params.get("error") or {}
                    self.log(f"server reported an error on the stream: {err.get('message')} "
                             f"{json.dumps(err.get('data')) if err.get('data') else ''}".rstrip())
                elif method == "notifications/events/terminated":
                    exc = McpError.from_error(params.get("error"))
                    raise Terminated(f"the server ended the subscription: {exc}")
        finally:
            stream.close()
            self.stream = None
        return active

    def run_push(self) -> int:
        attempt = 0
        retried = False
        while True:
            try:
                if self.stream_once():
                    attempt = 0
            except McpError as exc:
                if self._mcp_error(exc, retried):
                    retried = True
                    continue
                self.log(f"push stream failed: {exc}")
                self._drop_client()
            except StreamIdle as exc:
                self.log(f"{exc}; reconnecting")
                self._drop_client()
            except TransportError as exc:
                self.log(f"push stream ended: {exc}")
                self._drop_client()
            retried = False
            wait = self._backoff(attempt) if attempt else random.uniform(0.2, 1.0)
            attempt += 1
            self.log(f"reconnecting in {wait:.1f}s from the saved cursor")
            self.sleep(wait)

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
        self._drop_client()
