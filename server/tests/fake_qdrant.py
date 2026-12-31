"""An in-memory Qdrant behind the REST calls that memory/store.py makes. The integration tests
run the same calls against a real one."""

import json
import re
from datetime import datetime
from typing import Any

import httpx

Point = dict[str, Any]


class FakeQdrant:
    def __init__(self) -> None:
        self.sizes: dict[str, int] = {}
        self.points: dict[str, dict[str, Point]] = {}
        self.fail = 0  # an HTTP status for every call
        self.keys: list[str | None] = []

    def put(self, name: str, size: int, texts: list[str]) -> None:
        self.sizes[name] = size
        date = "2026-01-01T00:00:00+00:00"
        self.points[name] = {
            t: {"id": t, "vector": [0.0] * size, "payload": {"text": t, "created_at": date}}
            for t in texts
        }

    def texts(self, name: str) -> list[str]:
        return sorted(p["payload"]["text"] for p in self.points[name].values())

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.keys.append(req.headers.get("api-key"))
        if self.fail:
            return httpx.Response(self.fail)
        body = json.loads(req.content) if req.content else {}
        if req.url.path == "/collections":
            return self._ok({"collections": [{"name": n} for n in self.sizes]})
        match = re.fullmatch(r"/collections/([^/]+)(/.*)?", req.url.path)
        assert match, req.url.path
        name, action = match.group(1), match.group(2)
        if (req.method, action) == ("PUT", None):
            if name in self.sizes:
                return httpx.Response(409)
            self.sizes[name], self.points[name] = body["vectors"]["size"], {}
            return self._ok(True)
        if name not in self.sizes:
            return httpx.Response(404)
        return self._ok(self._run(req.method, name, action, body))

    @staticmethod
    def _ok(result: Any) -> httpx.Response:
        return httpx.Response(200, json={"result": result})

    def _run(self, method: str, name: str, action: str | None, body: dict[str, Any]) -> Any:
        points = self.points[name]
        match method, action:
            case "GET", None:
                return {"config": {"params": {"vectors": {"size": self.sizes[name]}}}}
            case "DELETE", None:
                del self.sizes[name], self.points[name]
            case "PUT", "/points":
                assert all(len(p["vector"]) == self.sizes[name] for p in body["points"])
                points.update({p["id"]: p for p in body["points"]})
            case "POST", "/points/query":
                query = body["query"]

                def score(point: Point) -> float:
                    return -float(sum(a * b for a, b in zip(point["vector"], query, strict=True)))

                return {"points": sorted(points.values(), key=score)[: body["limit"]]}
            case "POST", "/points/scroll":
                ids = sorted(points)
                start = ids.index(body["offset"]) if body["offset"] else 0
                end = start + body["limit"]
                following = ids[end] if end < len(ids) else None
                page = [points[i] for i in ids[start:end]]
                return {"points": page, "next_page_offset": following}
            case "POST", "/points/delete":
                limit = datetime.fromisoformat(body["filter"]["must"][0]["range"]["lt"])
                for ident, point in list(points.items()):
                    if datetime.fromisoformat(point["payload"]["created_at"]) < limit:
                        del points[ident]
            case "PUT", "/index":
                pass
            case _:
                raise AssertionError((method, action))
        return True
