"""
ridegenie.installer
====================
One-call installer for the **India RideGenie** demo — modelled on dbdemos.

`ridegenie.install('india-ridegenie')` provisions, into the current Databricks
workspace, the complete demo:

  1. Unity Catalog data layer  (schema + volume + tables + views, ~200K rides)
  2. Genie Space               (NL -> SQL, INR/city/surge instructions)
  3. AI/BI dashboard           (KPIs + pickup-hotspot map, published)
  4. RideGenie app             (FastAPI + Leaflet, draw-a-region -> Genie)

Run it from a Databricks notebook (auth is automatic) or locally with a CLI
profile:  ridegenie.install('india-ridegenie', profile='FreeEdition').
"""
from __future__ import annotations

import gzip
import io
import json
import re
import time
import uuid
from importlib import resources

# ───────────────────────────── small helpers ──────────────────────────────


def _pkg_path(rel: str):
    """Path to a file packaged inside the `ridegenie` wheel."""
    return resources.files("ridegenie").joinpath(rel)


def _pkg_text(rel: str) -> str:
    return _pkg_path(rel).read_text(encoding="utf-8")


def _pkg_bytes(rel: str) -> bytes:
    return _pkg_path(rel).read_bytes()


def _load_conf(demo: str) -> dict:
    return json.loads(_pkg_text(f"conf/{demo}.json"))


def _render(text: str, ctx: dict) -> str:
    """Replace {{KEY}} placeholders from ctx (uppercased keys)."""
    out = text
    for k, v in ctx.items():
        out = out.replace("{{" + k.upper() + "}}", str(v))
    return out


def _log(step: str, msg: str = ""):
    print(f"  [ridegenie] {step:<14} {msg}")


# ───────────────────────────── the installer ──────────────────────────────


class Installer:
    def __init__(self, demo: str, *, profile: str | None = None,
                 catalog: str | None = None, schema: str | None = None,
                 warehouse_id: str | None = None, overwrite: bool = False,
                 install_app: bool = True, workspace_path: str | None = None,
                 app_name: str | None = None, genie_title: str | None = None,
                 dashboard_title: str | None = None):
        from databricks.sdk import WorkspaceClient

        self.demo = demo
        self.conf = _load_conf(demo)
        d = self.conf["defaults"]
        self.overwrite = overwrite
        self.install_app = install_app

        self.w = WorkspaceClient(profile=profile) if profile else WorkspaceClient()
        self.api = self.w.api_client

        self.me = self.w.current_user.me()
        self.user = self.me.user_name
        self.host = self.w.config.host.rstrip("/")

        self.catalog = catalog or d["catalog"]
        self.schema = schema or d["schema"]
        self.volume = d["volume"]
        self.app_name = app_name or d["app_name"]
        self.genie_title = genie_title or d["genie_title"]
        self.dashboard_title = dashboard_title or d["dashboard_title"]
        self.warehouse_id = warehouse_id  # resolved in run()
        self.workspace_path = workspace_path or f"/Workspace/Users/{self.user}/ridegenie_{self.schema}"

        # results, surfaced in the install summary
        self.genie_space_id = None
        self.dashboard_id = None
        self.app_url = None

    # -- context for templating -------------------------------------------
    def ctx(self) -> dict:
        return {
            "catalog": self.catalog, "schema": self.schema, "volume": self.volume,
            "current_user": self.user, "today": time.strftime("%Y-%m-%d"),
            "demo_name": self.demo,
        }

    # -- SQL execution (polls; tolerates cold serverless warehouse) -------
    def sql(self, statement: str):
        se = self.w.statement_execution
        resp = se.execute_statement(warehouse_id=self.warehouse_id,
                                    statement=statement, wait_timeout="50s")
        for _ in range(120):
            state = resp.status.state.value if resp.status and resp.status.state else None
            if state in ("PENDING", "RUNNING"):
                time.sleep(2)
                resp = se.get_statement(resp.statement_id)
                continue
            break
        state = resp.status.state.value if resp.status and resp.status.state else None
        if state != "SUCCEEDED":
            err = resp.status.error.message if (resp.status and resp.status.error) else ""
            raise RuntimeError(f"SQL failed (state={state}): {err}\n--- statement ---\n{statement[:400]}")
        cols = [c.name for c in resp.manifest.schema.columns] if resp.manifest and resp.manifest.schema else []
        rows = (resp.result.data_array if resp.result else None) or []
        return cols, rows

    # =====================================================================
    #  orchestration
    # =====================================================================
    def run(self):
        print(f"\n🛺  Installing demo '{self.demo}' → {self.catalog}.{self.schema}")
        print(f"    workspace : {self.host}")
        print(f"    user      : {self.user}\n")

        self.validate_catalog()      # fail fast (before spinning up a warehouse)
        self.resolve_warehouse()
        self.load_data()
        self.create_genie()
        self.create_dashboard()
        if self.install_app:
            try:
                self.deploy_app()
            except Exception as e:  # app is the most fragile step — never abort the whole install
                _log("app", f"⚠️  skipped/failed: {e}")
                _log("app", "data + Genie + dashboard are installed; see README to deploy the app manually.")
        self.summary()

    # -- 0a. catalog -------------------------------------------------------
    def validate_catalog(self):
        """Fail fast with guidance if the target catalog doesn't exist.

        The default catalog 'workspace' only exists on Databricks Free Edition;
        on other workspaces the user must pass catalog=<their catalog>.
        """
        try:
            names = [c.name for c in self.w.catalogs.list()]
        except Exception:
            return  # can't list catalogs (perms) — let the first SQL surface any error
        if self.catalog in names:
            _log("catalog", f"{self.catalog} ✓")
            return
        hidden = {"system", "samples", "__databricks_internal"}
        usable = [n for n in names if n not in hidden]
        listing = ", ".join(usable[:15]) if usable else "(none visible to you)"
        raise RuntimeError(
            f"Catalog '{self.catalog}' was not found in this workspace.\n"
            f"   The default 'workspace' catalog only exists on Databricks Free Edition.\n"
            f"   Re-run install() with a catalog you can use, e.g.:\n"
            f"       ridegenie.install('{self.demo}', catalog='{(usable or ['my_catalog'])[0]}')\n"
            f"   Catalogs available to you: {listing}"
        )

    # -- 0b. warehouse -----------------------------------------------------
    def resolve_warehouse(self):
        if self.warehouse_id:
            _log("warehouse", f"using {self.warehouse_id}")
            return
        whs = list(self.w.warehouses.list())
        if not whs:
            raise RuntimeError("No SQL warehouse found. Create a Serverless Starter Warehouse and retry "
                               "(or pass warehouse_id=...).")
        running = [x for x in whs if getattr(x.state, "value", str(x.state)) == "RUNNING"]
        chosen = (running or whs)[0]
        self.warehouse_id = chosen.id
        if not running:
            _log("warehouse", f"starting {chosen.name} ({chosen.id})")
            try:
                self.w.warehouses.start(chosen.id).result(timeout=600)
            except Exception:
                pass  # sql() polls and will wait it out anyway
        _log("warehouse", f"using {chosen.name} ({chosen.id})")

    # -- 1. data layer -----------------------------------------------------
    def load_data(self):
        dconf = self.conf["data"]
        # schema + volume
        self.sql(f"CREATE SCHEMA IF NOT EXISTS {self.catalog}.{self.schema}")
        self.sql(f"CREATE VOLUME IF NOT EXISTS {self.catalog}.{self.schema}.{self.volume}")
        _log("schema", f"{self.catalog}.{self.schema} (+ volume {self.volume})")

        # upload CSVs to the volume (gunzip on the fly)
        vol_dir = f"/Volumes/{self.catalog}/{self.schema}/{self.volume}"
        for f in dconf["volume_files"]:
            raw = _pkg_bytes(f["local"])
            data = gzip.decompress(raw) if f.get("gzipped") else raw
            dest = f"{vol_dir}/{f['target']}"
            self.w.files.upload(dest, io.BytesIO(data), overwrite=True)
            _log("upload", f"{f['target']} ({len(data)//1024} KB) → {dest}")

        # run the templated setup.sql, statement by statement
        sql_text = _render(_pkg_text(dconf["setup_sql"]), self.ctx())
        statements = [s.strip() for s in self._split_sql(sql_text) if s.strip()]
        for i, st in enumerate(statements, 1):
            self.sql(st)
            _log("sql", f"[{i}/{len(statements)}] {st.splitlines()[0][:60]}…")

        cols, rows = self.sql(
            f"SELECT COUNT(*) FROM {self.catalog}.{self.schema}.rides_enriched")
        _log("verify", f"rides_enriched = {rows[0][0]} rows")

    @staticmethod
    def _split_sql(text: str):
        # strip line comments, then split on ';' (no ';' appears inside these statements)
        clean = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))
        return clean.split(";")

    # -- 2. genie ----------------------------------------------------------
    def create_genie(self):
        gconf = self.conf["genie"]
        ctx = self.ctx()

        # column metadata: enable format assistance everywhere, entity matching on dims
        def col_cfg(identifier, entity):
            ident = _render(identifier, ctx)
            table = ident.split(".")[-1]
            cols, rows = self.sql(f"DESCRIBE {ident}")
            names = [r[0] for r in rows if r[0] and not r[0].startswith("#") and r[0].strip()]
            cfgs = []
            for c in sorted(set(names)):
                d = {"column_name": c, "enable_format_assistance": True}
                if c in entity:
                    d["enable_entity_matching"] = True
                cfgs.append(d)
            return {"identifier": ident, "column_configs": cfgs}

        tables = [col_cfg(t["identifier"], set(t.get("entity_columns", []))) for t in gconf["tables"]]
        tables.sort(key=lambda t: t["identifier"])
        space = {"version": 2, "data_sources": {"tables": tables}}

        # Use raw REST (not the SDK genie.* helpers) so this works on whatever
        # databricks-sdk version the Databricks Runtime ships — older runtimes
        # lack GenieAPI.create_space/update_space. The endpoints exist regardless.
        created = self.api.do("POST", "/api/2.0/genie/spaces", body={
            "warehouse_id": self.warehouse_id, "serialized_space": json.dumps(space),
            "title": self.genie_title, "description": self.conf["description"][:900]})
        self.genie_space_id = created["space_id"]
        _log("genie", f"created '{self.genie_title}' ({self.genie_space_id})")

        # add instructions: fetch serialized space, inject instructions, PATCH update
        instr = _render(_pkg_text(gconf["instructions"]), ctx)
        got = self.api.do("GET", f"/api/2.0/genie/spaces/{self.genie_space_id}",
                          query={"include_serialized_space": "true"})
        base = json.loads(got["serialized_space"])
        base["instructions"] = {"text_instructions": [{"id": uuid.uuid4().hex, "content": [instr]}]}
        self.api.do("PATCH", f"/api/2.0/genie/spaces/{self.genie_space_id}",
                    body={"serialized_space": json.dumps(base)})
        _log("genie", "instructions applied")

    # -- 3. dashboard ------------------------------------------------------
    def create_dashboard(self):
        dconf = self.conf["dashboards"][0]
        serialized = _render(_pkg_text(dconf["definition"]), self.ctx())
        self._ensure_workspace_folder(self.workspace_path)
        body = {"display_name": self.dashboard_title,
                "warehouse_id": self.warehouse_id,
                "serialized_dashboard": serialized,
                "parent_path": self.workspace_path}
        created = self.api.do("POST", "/api/2.0/lakeview/dashboards", body=body)
        self.dashboard_id = created["dashboard_id"]
        _log("dashboard", f"created '{self.dashboard_title}' ({self.dashboard_id})")
        if dconf.get("publish"):
            self.api.do("POST", f"/api/2.0/lakeview/dashboards/{self.dashboard_id}/published",
                        body={"warehouse_id": self.warehouse_id})
            _log("dashboard", "published")

    def _ensure_workspace_folder(self, path: str):
        try:
            self.w.workspace.mkdirs(path)
        except Exception:
            pass

    # -- 4. app ------------------------------------------------------------
    def deploy_app(self):
        from databricks.sdk.service.workspace import ImportFormat

        aconf = self.conf["app"]
        ctx = self.ctx()
        app_src_ws = f"{self.workspace_path}/app"

        # 4a. create the app (idempotent) and wait for compute
        existing = self._get_app()
        if existing is None:
            self.api.do("POST", "/api/2.0/apps",
                        body={"name": self.app_name, "description": "India RideGenie demo app"})
            _log("app", f"creating '{self.app_name}' (provisioning compute, ~2-3 min)")
        else:
            _log("app", f"reusing existing '{self.app_name}'")
        app = self._wait_app_compute()
        sp = app.get("service_principal_client_id")
        _log("app", f"service principal {sp}")

        # 4b. upload source (templatize app.yaml's HOTSPOTS_VIEW), as workspace files
        self._ensure_workspace_folder(app_src_ws)
        self._ensure_workspace_folder(f"{app_src_ws}/static")
        files = {
            "app.py": _pkg_text("app/app.py"),
            "requirements.txt": _pkg_text("app/requirements.txt"),
            "app.yaml": _render_appyaml(_pkg_text("app/app.yaml"), ctx),
            "static/index.html": _pkg_text("app/static/index.html"),
        }
        for rel, content in files.items():
            self.w.workspace.upload(f"{app_src_ws}/{rel}", content.encode("utf-8"),
                                    format=ImportFormat.AUTO, overwrite=True)
        _log("app", f"uploaded source → {app_src_ws}")

        # 4c. attach resources (warehouse + genie) — requires compute ACTIVE/STOPPED
        resources_body = []
        for r in aconf["resources"]:
            if r["type"] == "sql_warehouse":
                resources_body.append({"name": r["name"],
                    "sql_warehouse": {"id": self.warehouse_id, "permission": r["permission"]}})
            elif r["type"] == "genie_space":
                resources_body.append({"name": r["name"],
                    "genie_space": {"space_id": self.genie_space_id, "permission": r["permission"]}})
        self.api.do("PATCH", f"/api/2.0/apps/{self.app_name}",
                    body={"name": self.app_name, "resources": resources_body})
        _log("app", "attached resources (sql-warehouse, genie)")

        # 4d. grant the app SP access to the data
        for g in aconf["grants"]:
            self.sql(_render(g, {**ctx, "app_sp": sp}))
        _log("app", "granted SP catalog/schema/select")

        # 4e. deploy
        dep = self.api.do("POST", f"/api/2.0/apps/{self.app_name}/deployments",
                          body={"source_code_path": app_src_ws})
        self._wait_app_deploy(dep.get("deployment_id"))
        app = self._get_app()
        self.app_url = app.get("url")
        _log("app", f"deployed → {self.app_url}")

    def _get_app(self):
        try:
            return self.api.do("GET", f"/api/2.0/apps/{self.app_name}")
        except Exception:
            return None

    def _wait_app_compute(self, timeout=600):
        deadline = time.time() + timeout
        while time.time() < deadline:
            app = self._get_app() or {}
            cs = (app.get("compute_status") or {}).get("state")
            if cs in ("ACTIVE", "STOPPED"):
                return app
            if cs == "ERROR":
                raise RuntimeError(f"app compute ERROR: {app.get('compute_status')}")
            time.sleep(8)
        raise RuntimeError("timed out waiting for app compute to become ACTIVE")

    def _wait_app_deploy(self, deployment_id, timeout=600):
        if not deployment_id:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            dep = self.api.do("GET", f"/api/2.0/apps/{self.app_name}/deployments/{deployment_id}")
            state = (dep.get("status") or {}).get("state")
            if state == "SUCCEEDED":
                return
            if state in ("FAILED", "STOPPED", "CANCELLED"):
                raise RuntimeError(f"app deployment {state}: {dep.get('status')}")
            time.sleep(8)
        _log("app", "deploy still in progress (timeout) — check the app page")

    # -- summary -----------------------------------------------------------
    def summary(self):
        print("\n✅  India RideGenie installed.\n")
        line = lambda label, val: print(f"   • {label:<11} {val}")
        line("Data", f"{self.catalog}.{self.schema} "
                     f"(rides_enriched, ride_zones, pickup_hotspots)")
        if self.genie_space_id:
            line("Genie", f"{self.host}/genie/rooms/{self.genie_space_id}")
        if self.dashboard_id:
            line("Dashboard", f"{self.host}/dashboardsv3/{self.dashboard_id}")
        if self.app_url:
            line("App", self.app_url)
        print("\n   Try in Genie:  “Which cities have the highest GMV and average fare?”\n")


def _render_appyaml(yaml_text: str, ctx: dict) -> str:
    """Only the HOTSPOTS_VIEW value needs templating; valueFrom envs stay as-is."""
    return _render(yaml_text, ctx)


# ───────────────────────────── public API ─────────────────────────────────


def install(demo: str = "india-ridegenie", *, profile: str | None = None,
            catalog: str | None = None, schema: str | None = None,
            warehouse_id: str | None = None, overwrite: bool = False,
            install_app: bool = True, workspace_path: str | None = None,
            app_name: str | None = None, genie_title: str | None = None,
            dashboard_title: str | None = None):
    """Install a RideGenie demo into the current workspace. See module docstring."""
    Installer(demo, profile=profile, catalog=catalog, schema=schema,
              warehouse_id=warehouse_id, overwrite=overwrite,
              install_app=install_app, workspace_path=workspace_path,
              app_name=app_name, genie_title=genie_title,
              dashboard_title=dashboard_title).run()
