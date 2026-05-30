"""
India RideGenie — FastAPI edition
=================================
Low-latency natural-language geospatial analytics on synthetic Indian ride-hailing data.

  GET  /              -> static single-page UI (static/index.html)
  GET  /api/hotspots  -> cached PIN-code pickup aggregates (for the map)
  POST /api/ask       -> {question, pincodes[]} -> Genie answer + generated SQL + result rows
  GET  /api/health    -> liveness probe

Auth: WorkspaceClient() uses the app service principal automatically inside a Databricks App.
IDs come from env (injected by the app's attached resources).
"""
import os
import time
from typing import List, Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from databricks.sdk import WorkspaceClient

WAREHOUSE_ID = os.environ.get("WAREHOUSE_ID", "76cd9c956dc08d07")
GENIE_SPACE_ID = os.environ.get("GENIE_SPACE_ID", "01f15b5b064416b98ebab0922b974276")
HOTSPOTS_VIEW = os.environ.get("HOTSPOTS_VIEW", "workspace.india_rides_workshop.pickup_hotspots")

app = FastAPI(title="India RideGenie")
_w: Optional[WorkspaceClient] = None
_hotspots_cache: Optional[list] = None


def w() -> WorkspaceClient:
    global _w
    if _w is None:
        _w = WorkspaceClient()
    return _w


@app.get("/api/health")
def health():
    return {"status": "ok"}


def _run_query(sql):
    """Execute SQL and poll to completion (handles cold-warehouse start). Returns (cols, rows)."""
    se = w().statement_execution
    resp = se.execute_statement(warehouse_id=WAREHOUSE_ID, statement=sql, wait_timeout="50s")
    # poll until terminal state — wait_timeout alone can return before the warehouse is warm
    for _ in range(60):
        state = resp.status.state.value if resp.status and resp.status.state else None
        if state in ("PENDING", "RUNNING"):
            time.sleep(2)
            resp = se.get_statement(resp.statement_id)
            continue
        break
    state = resp.status.state.value if resp.status and resp.status.state else None
    if state != "SUCCEEDED":
        msg = ""
        if resp.status and resp.status.error:
            msg = resp.status.error.message
        raise RuntimeError(f"query state={state} {msg}")
    cols = [c.name for c in resp.manifest.schema.columns]
    rows = (resp.result.data_array if resp.result else None) or []
    return cols, rows


@app.get("/api/hotspots")
def hotspots():
    global _hotspots_cache
    if _hotspots_cache is None:
        sql = (
            f"SELECT pincode, lat, lon, locality, city, rides, avg_fare, avg_distance, gmv "
            f"FROM {HOTSPOTS_VIEW} WHERE lat IS NOT NULL ORDER BY rides DESC"
        )
        try:
            cols, rows = _run_query(sql)
        except Exception as e:  # noqa — surface to the UI, do NOT cache the failure
            return {"error": str(e), "data": []}
        out = []
        for r in rows:
            d = dict(zip(cols, r))
            for k in ("lat", "lon", "avg_fare", "avg_distance", "gmv"):
                d[k] = float(d[k]) if d.get(k) not in (None, "") else None
            d["rides"] = int(d["rides"]) if d.get("rides") not in (None, "") else 0
            out.append(d)
        _hotspots_cache = out
    return _hotspots_cache


class AskReq(BaseModel):
    question: str
    pincodes: List[str] = []


@app.post("/api/ask")
def ask(req: AskReq):
    q = (req.question or "").strip()
    if not q:
        return {"status": "FAILED", "text": "Please enter a question.", "sql": None, "columns": [], "rows": []}
    if req.pincodes:
        q += (
            "\n\nLimit the analysis to rides whose pickup_pincode is one of these PIN codes: "
            + ", ".join(req.pincodes) + "."
        )

    api = w().api_client
    start = api.do("POST", f"/api/2.0/genie/spaces/{GENIE_SPACE_ID}/start-conversation", body={"content": q})
    conv_id = start["conversation_id"]
    msg_id = start["message_id"]

    status = None
    msg = {}
    for _ in range(90):
        msg = api.do("GET", f"/api/2.0/genie/spaces/{GENIE_SPACE_ID}/conversations/{conv_id}/messages/{msg_id}")
        status = msg.get("status")
        if status in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
            break
        time.sleep(1.5)

    out = {"status": status, "text": None, "sql": None, "columns": [], "rows": []}
    for att in msg.get("attachments", []) or []:
        if "text" in att and att["text"].get("content"):
            out["text"] = att["text"]["content"]
        if "query" in att:
            out["sql"] = att["query"].get("query")
            aid = att["attachment_id"]
            res = api.do(
                "GET",
                f"/api/2.0/genie/spaces/{GENIE_SPACE_ID}/conversations/{conv_id}"
                f"/messages/{msg_id}/attachments/{aid}/query-result",
            )
            sd = res.get("statement_response", {})
            out["columns"] = [c["name"] for c in sd.get("manifest", {}).get("schema", {}).get("columns", [])]
            out["rows"] = sd.get("result", {}).get("data_array", []) or []
    return out


app.mount("/", StaticFiles(directory="static", html=True), name="static")
