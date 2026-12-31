"""שרת MCP. כל תהליך שרת קשור לסשן אחד: האסימון מגיע מהסביבה, לא מהמודל.

    python -m wallet.mcp_server      (מופעל על ידי הלקוח, stdio)
"""
from __future__ import annotations

import functools
import inspect
import json
import os

from mcp.server import MCPServer

from .service import TOOLS, Service


def build_server(db_path: str, token: str) -> MCPServer:
    service = Service(db_path, token)
    server = MCPServer("smart-wallet", instructions="Simulated wallet. Amounts are integer agorot. Human approvals happen on screen only.", log_level="ERROR")
    # הכלים שמפורסמים תלויים בתפקיד ובערוץ. קריאה ישירה לכלי שלא פורסם נדחית גם היא.
    for name in service.allowed_tools():
        fn = TOOLS[name]["fn"]
        sig = inspect.signature(fn, eval_str=True)

        def make(name=name, fn=fn, sig=sig):
            @functools.wraps(fn)
            def call(**kw):
                return getattr(service, name)(**kw)
            call.__signature__ = sig.replace(parameters=[p for n, p in sig.parameters.items() if n != "self"])
            call.__annotations__ = {n: p.annotation for n, p in sig.parameters.items() if n != "self"} | {"return": dict}
            return call
        server.tool(name=name, description=TOOLS[name]["doc"])(make())

    @server.resource("catalog://deposit-products", mime_type="application/json")
    def catalog() -> str:
        """Active simulated deposit products."""
        from .db import connect
        con = connect(db_path)
        try:
            return json.dumps([dict(r) for r in con.execute("SELECT * FROM products WHERE active=1")], ensure_ascii=False)
        finally:
            con.close()
    return server


if __name__ == "__main__":
    build_server(os.environ["WALLET_DB"], os.environ.pop("WALLET_SESSION")).run("stdio")
