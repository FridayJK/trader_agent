"""轻量后台任务：添加 / 删除股票后自动执行的完整评估。

不引入外部任务队列；单进程、串行执行（同一时间只允许一个评估任务），
前端用 /api/jobs/{job_id} 轮询进度与结果。服务重启会丢失任务进度，但已写入的
SQLite 数据与已经完成的预测不受影响。
"""
from __future__ import annotations

import copy
import threading
import uuid

from .data.providers import now_iso

_LOCK = threading.RLock()
_RUN_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_ORDER: list[str] = []


def _append_progress(job: dict, message: str) -> None:
    job["progress"].append({"time": now_iso(), "message": str(message)})
    if len(job["progress"]) > 120:
        del job["progress"][:-120]


def start_job(kind: str, fn, payload: dict | None = None) -> str:
    """启动后台任务；若已有任务在运行则抛 RuntimeError（由路由转成 409）。"""
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("已有评估任务正在运行，请稍候再试")
    job_id = "job_" + uuid.uuid4().hex[:12]
    job = {
        "id": job_id, "kind": kind, "payload": payload or {},
        "status": "running", "progress": [], "error": None, "trace": None,
        "result": None, "started_at": now_iso(), "finished_at": None,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _ORDER.append(job_id)
        while len(_ORDER) > 25:
            old = _ORDER.pop(0)
            _JOBS.pop(old, None)

    def progress(msg):
        with _LOCK:
            _append_progress(job, msg)

    def runner():
        try:
            result = fn(progress)
            with _LOCK:
                job["result"] = result
                job["status"] = "done"
                _append_progress(job, "评估流程完成")
        except Exception as exc:  # noqa: BLE001
            import traceback
            with _LOCK:
                job["status"] = "failed"
                job["error"] = f"{type(exc).__name__}: {exc}"
                job["trace"] = traceback.format_exc()[-3000:]
                _append_progress(job, f"失败：{job['error']}")
        finally:
            with _LOCK:
                job["finished_at"] = now_iso()
            _RUN_LOCK.release()

    try:
        t = threading.Thread(target=runner, name=f"mdw-{kind}-{job_id}", daemon=True)
        t.start()
    except Exception:
        _RUN_LOCK.release()
        raise
    return job_id


def get_job(job_id: str) -> dict | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return copy.deepcopy(job) if job else None


def active_job() -> dict | None:
    with _LOCK:
        for job_id in reversed(_ORDER):
            job = _JOBS.get(job_id)
            if job and job["status"] == "running":
                return {
                    "id": job["id"], "kind": job["kind"], "status": job["status"],
                    "payload": copy.deepcopy(job.get("payload", {})),
                    "progress": copy.deepcopy(job["progress"][-10:]),
                    "started_at": job["started_at"],
                }
    return None
