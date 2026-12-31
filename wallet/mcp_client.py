"""לקוח MCP. מחזיק חיבור stdio אחד לכל זוג (זהות, ערוץ) בלולאת אירועים ברקע."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading

from mcp import Client, StdioServerParameters

from .db import ROOT, create_session


class Hub:
    def __init__(self, db_path, call_timeout: float = 45):
        self.db, self.timeout = str(db_path), call_timeout
        self.loop = asyncio.new_event_loop()
        self.sessions, self.lock = {}, threading.Lock()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def _wait(self, coro, timeout=None):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout or self.timeout + 5)

    async def _serve(self, params, ready, stop):
        # הכניסה והיציאה מהחיבור נעשות באותה משימה, כנדרש
        try:
            async with Client(params, read_timeout_seconds=self.timeout) as c:
                ready.set_result(c)
                await stop.wait()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)

    async def _open(self, identity, channel):
        env = {k: v for k, v in os.environ.items()} | {"WALLET_DB": self.db, "WALLET_SESSION": create_session(self.db, identity, channel),
               "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}
        params = StdioServerParameters(command=sys.executable, args=["-m", "wallet.mcp_server"], env=env, cwd=str(ROOT))
        ready, stop = self.loop.create_future(), asyncio.Event()
        task = self.loop.create_task(self._serve(params, ready, stop))
        return await ready, stop, task

    def session(self, identity, channel):
        with self.lock:
            key = (identity, channel)
            if key not in self.sessions:
                self.sessions[key] = self._wait(self._open(identity, channel), 60)
            return self.sessions[key][0]

    def drop(self, identity, channel):
        with self.lock:
            s = self.sessions.pop((identity, channel), None)
        if s:
            self.loop.call_soon_threadsafe(s[1].set)

    def list_tools(self, identity, channel="AGENT") -> list[dict]:
        """tools/list: שם, תיאור וסכימה, כפי שהשרת מפרסם."""
        r = self._wait(self.session(identity, channel).list_tools())
        return [{"name": t.name, "description": t.description, "schema": t.input_schema} for t in r.tools]

    def call(self, identity, channel, name, args=None) -> dict:
        """tools/call. תשובה שאינה מובנית או זמן שחלף הופכים לשגיאה מפורשת, לעולם לא להצלחה."""
        try:
            r = self._wait(self.session(identity, channel).call_tool(name, args or {}))
        except Exception as exc:
            self.drop(identity, channel)
            return {"ok": False, "error": {"code": "TOOL_UNAVAILABLE", "message": f"אין תשובה מהכלי ({type(exc).__name__}). יש לבדוק מצב לפני ניסיון נוסף"}}
        text = "".join(getattr(c, "text", "") for c in r.content)
        if r.is_error:
            return {"ok": False, "error": {"code": "INVALID_CALL", "message": text[:400]}}
        try:
            data = r.structured_content if isinstance(r.structured_content, dict) and "ok" in r.structured_content else json.loads(text)
            assert isinstance(data["ok"], bool)
            return data
        except (ValueError, KeyError, TypeError, AssertionError):
            return {"ok": False, "error": {"code": "INVALID_TOOL_OUTPUT", "message": "הכלי החזיר פלט לא תקין"}}

    def read_resource(self, identity, uri) -> str:
        r = self._wait(self.session(identity, "AGENT").read_resource(uri))
        return r.contents[0].text

    def close(self):
        for key in list(self.sessions):
            self.drop(*key)
