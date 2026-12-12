"""Live end-to-end check of the running server (python -m app.main) with the real LLM:
upload in chunks -> analysis with live WebSocket progress -> dashboard -> chat -> PDF report."""

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import websockets

BASE = "http://127.0.0.1:8000/api"


def main(path: str, name: str, questions: list[str]) -> None:
    c = httpx.Client(base_url=BASE, timeout=180)
    for _ in range(50):
        try:
            c.get("/health")
            break
        except httpx.ConnectError:
            time.sleep(0.3)
    pid = c.post("/projects", json={"name": name}).json()["id"]
    data = Path(path).read_bytes()
    f = c.post(f"/projects/{pid}/uploads", json={"filename": Path(path).name, "size": len(data)}).json()
    step = 64 * 1024
    for off in range(0, len(data), step):
        c.put(f"/uploads/{f['id']}?offset={off}", content=data[off:off + step]).raise_for_status()
    print("uploaded", c.post(f"/uploads/{f['id']}/complete").json(), f"in {len(range(0, len(data), step))} chunks")

    t0 = time.time()
    job = c.post(f"/projects/{pid}/analyze", json={}).json()

    async def follow():
        async with websockets.connect(f"ws://127.0.0.1:8000/api/jobs/{job['id']}/ws") as ws:
            async for raw in ws:
                m = json.loads(raw)
                if m["type"] == "event":
                    print(f"  {m['progress']:5.1f}%  {m['step']}: {m['message']}")
                else:
                    return m
    end = asyncio.run(follow())
    print("analysis:", end["job"]["status"], end["job"].get("error"), f"{time.time() - t0:.0f}s")
    dash = c.get(f"/projects/{pid}/dashboard", params={"lang": "ar"}).json()
    print("dashboard:", len(dash["cards"]), "cards,", len(dash["charts"]), "charts,", len(dash["forecasts"]), "forecasts,",
          len(dash["recommendations"]), "recommendations")
    for card in dash["cards"][:4]:
        print("   ", card["name"], card["value"])
    cid = c.post(f"/projects/{pid}/conversations", json={}).json()["id"]
    for q in questions:
        t1 = time.time()
        a = c.post(f"/projects/{pid}/conversations/{cid}/messages", json={"question": q}).json()["answer"]
        print(f"Q: {q} ({time.time() - t1:.1f}s)\n   {a['type']}: {a['text'].replace(chr(0x2066), '').replace(chr(0x2069), '')}")
    rj = c.post(f"/projects/{pid}/reports", json={"lang": "ar", "kind": "full"}).json()
    while (j := c.get(f"/jobs/{rj['id']}").json())["status"] not in ("done", "failed"):
        time.sleep(0.5)
    rep = c.get(f"/projects/{pid}/reports").json()[0]
    pdf = c.get(f"/projects/{pid}/reports/{rep['id']}/file")
    print("report:", j["status"], rep["file"], len(pdf.content), "bytes", pdf.headers["content-type"])
    u = c.get("/usage", params={"project_id": pid}).json()["total"]
    print(f"usage for this project: {u['calls']} calls, ${u['cost_usd']:.4f}")
    print("project id:", pid)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
