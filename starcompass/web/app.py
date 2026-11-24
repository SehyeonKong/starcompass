"""웹 화면(FastAPI + Jinja2 + HTMX). 127.0.0.1에서만 연다."""
from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..adapters.clock import SystemClock
from ..adapters.extractors import BasicExtractor
from ..adapters.fetcher import UrllibFetcher
from ..adapters.rule_enricher import RuleEnricher
from ..domain import DEFAULT_TREE, FAILED, PENDING, type_code
from ..services import Graph, Ingest, Search, decide_enter
from ..store import Store

log = logging.getLogger("starcompass")
HERE = os.path.dirname(os.path.abspath(__file__))
TYPE_LABEL = {"web": "웹 자료", "doc": "문서", "memo": "메모", "photo": "사진", "song": "곡 카드"}
GRAPH_DEFAULTS = {"shape": "solar", "look": "rich", "quality": "normal"}


def create_app(data_dir: str, fetcher=None, enricher=None, clock=None, background: bool = True) -> FastAPI:
    os.makedirs(data_dir, exist_ok=True)
    store = Store(os.path.join(data_dir, "starcompass.db"))
    clock = clock or SystemClock()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="정리") if background else None
    ingest = Ingest(store, fetcher or UrllibFetcher(), BasicExtractor(), enricher or RuleEnricher(), clock, os.path.join(data_dir, "files"))

    def safe_process(iid: int) -> None:
        try:
            ingest.process(iid)
        except Exception as e:  # 한 자료가 실패해도 다른 자료는 계속
            log.exception("정리 실패 %s", iid)
            it = store.get(iid) or {}
            states = {k: FAILED for k in ("extract_state", "ai_state", "index_state") if it.get(k) == PENDING}
            store.set_state(iid, clock.now(), error=f"정리하다 멈춤: {type(e).__name__}", **states)

    ingest.run = (lambda fn, iid: pool.submit(safe_process, iid)) if pool else (lambda fn, iid: safe_process(iid))
    search = Search(store)
    graph = Graph(store, clock)

    @asynccontextmanager
    async def lifespan(_app):
        n = ingest.resume()   # 켤 때 덜 끝난 자료 이어서 정리
        if n:
            log.info("덜 끝난 자료 %d개 이어서 정리", n)
        yield
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="스타컴퍼스 프로토타입", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store, app.state.ingest = store, ingest
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
    tpl = Jinja2Templates(directory=os.path.join(HERE, "templates"))
    tpl.env.globals.update(TYPE_LABEL=TYPE_LABEL, type_code=type_code)
    tpl.env.filters["date"] = lambda ts: time.strftime("%Y.%m.%d", time.localtime(ts)) if ts else ""
    tpl.env.filters["datetime"] = lambda ts: time.strftime("%Y.%m.%d %H:%M", time.localtime(ts)) if ts else ""
    tpl.env.filters["size"] = lambda n: "" if not n else f"{n / 1024:.0f}KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f}MB"

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # 다른 사이트가 내 브라우저로 이 주소에 몰래 POST 하지 못하게
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse({"error": "다른 곳에서 온 요청은 받지 않아요"}, status_code=403)
        return await call_next(request)

    def ctx(request: Request, **kw):
        return dict(request=request, tree=store.tree(), counts=store.counts(), **kw)

    def sub_title(view: str) -> tuple[str, dict]:
        if view == "review":
            return "확인 필요", dict(review=True)
        if view.startswith("sub:"):
            sid = int(view[4:])
            c, s = store.sub_path(sid)
            return f"{c} › {s}", dict(sub_id=sid)
        if view.startswith("cat:"):
            cid = int(view[4:])
            name = next((c["name"] for c in store.tree() if c["id"] == cid), "")
            return name, dict(cat_id=cid)
        return "최근 저장", {}

    # ---------- 화면 ----------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, view: str = "recent", q: str = ""):
        title, f = sub_title(view)
        res = search.run(q) if q.strip() else None
        return tpl.TemplateResponse(request, "home.html", ctx(request, view=view, list_title=title, items=[] if res else store.list(**f), q=q, res=res))

    @app.get("/f/list", response_class=HTMLResponse)
    def list_fragment(request: Request, view: str = "recent"):
        title, f = sub_title(view)
        return tpl.TemplateResponse(request, "_list.html", ctx(request, view=view, list_title=title, items=store.list(**f)))

    @app.get("/f/search", response_class=HTMLResponse)
    def search_fragment(request: Request, q: str = ""):
        res = search.run(q)
        return tpl.TemplateResponse(request, "_search.html", ctx(request, res=res, q=q))

    @app.get("/f/sidebar", response_class=HTMLResponse)
    def sidebar_fragment(request: Request, view: str = "recent"):
        return tpl.TemplateResponse(request, "_sidebar.html", ctx(request, view=view))

    @app.get("/f/card/{iid}", response_class=HTMLResponse)
    def card_fragment(request: Request, iid: int):
        it = store.get(iid)
        if not it:
            return HTMLResponse("")
        return tpl.TemplateResponse(request, "_card.html", ctx(request, it=it))

    @app.get("/items/{iid}", response_class=HTMLResponse)
    def item_page(request: Request, iid: int):
        it = store.get(iid)
        if not it:
            raise HTTPException(404, "없는 자료예요")
        related = [r for r in store.list(limit=8, sub_id=it["sub_id"]) if r["id"] != iid][:6]
        return tpl.TemplateResponse(request, "item.html", ctx(request, it=it, related=related))

    @app.get("/items/{iid}/original")
    def original(iid: int, download: int = 0):
        it = store.get(iid)
        if not it:
            raise HTTPException(404)
        if it["kind"] == "link":
            return RedirectResponse(it["source_url"])
        if not it["file_path"] or not os.path.exists(it["file_path"]):
            raise HTTPException(404, "원본 파일이 없어요")
        return FileResponse(it["file_path"], filename=it["file_name"], media_type=it["mime"],
                            content_disposition_type="attachment" if download else "inline")

    @app.get("/graph", response_class=HTMLResponse)
    def graph_page(request: Request):
        prefs = {k: store.get_setting("graph_" + k, v) for k, v in GRAPH_DEFAULTS.items()}
        return tpl.TemplateResponse(request, "graph.html", ctx(request, prefs=prefs))

    # ---------- 동작 ----------
    @app.post("/api/text")
    def add_text(text: str = Form(...), as_note: int = Form(0), private: int = Form(0)):
        try:
            iid = ingest.add_text(text, as_note=bool(as_note), private=bool(private))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"id": iid}

    @app.post("/api/files")
    async def add_files(files: list[UploadFile] = File(...), private: int = Form(0)):
        ids = []
        for f in files[:50]:
            data = await f.read()
            try:
                ids.append(ingest.add_file(f.filename or "file", data, private=bool(private)))
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"ids": ids}

    @app.get("/api/enter")
    def enter_mode(text: str = ""):
        return {"mode": decide_enter(text)}

    @app.post("/items/{iid}/move")
    def move(iid: int, sub_id: int = Form(...)):
        ingest.move(iid, sub_id)
        return RedirectResponse(f"/items/{iid}", status_code=303)

    @app.post("/items/{iid}/ok")
    def ok(iid: int):
        store.resolve_review(iid, clock.now())
        return RedirectResponse(f"/items/{iid}", status_code=303)

    @app.post("/items/{iid}/note")
    def note(iid: int, body: str = Form("")):
        ingest.set_note(iid, body)
        return RedirectResponse(f"/items/{iid}", status_code=303)

    @app.post("/items/{iid}/title")
    def title(iid: int, title: str = Form(...)):
        if title.strip():
            ingest.set_title(iid, title)
        return RedirectResponse(f"/items/{iid}", status_code=303)

    @app.post("/items/{iid}/delete")
    def delete(iid: int):
        ingest.delete(iid)
        return RedirectResponse("/", status_code=303)

    @app.post("/api/seed")
    def seed_examples():
        from ..seed import seed
        if store.counts()["total"]:
            raise HTTPException(400, "이미 자료가 있어요")
        return {"added": seed(ingest, clock.now())}

    @app.get("/api/graph")
    def graph_data():
        return graph.export()

    @app.post("/api/settings/graph")
    def graph_settings(shape: str = Form(None), look: str = Form(None), quality: str = Form(None)):
        allowed = {"shape": {"stars", "solar"}, "look": {"rich", "calm"}, "quality": {"high", "normal", "saver"}}
        for k, v in (("shape", shape), ("look", look), ("quality", quality)):
            if v is not None:
                if v not in allowed[k]:
                    raise HTTPException(400, f"{k} 값이 틀려요")
                store.set_setting("graph_" + k, v)
        return {k: store.get_setting("graph_" + k, d) for k, d in GRAPH_DEFAULTS.items()}

    return app
