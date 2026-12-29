"""Launch client-configuration Uvicorn workers scaled to container CPU and DB pool budget."""

import math
import os
from pathlib import Path

import uvicorn


def _detect_cgroup_cpus() -> int | None:
    cpu_max = Path("/sys/fs/cgroup/cpu.max")
    if cpu_max.is_file():
        parts = cpu_max.read_text(encoding="ascii").strip().split()
        if len(parts) == 2 and parts[0] != "max":
            quota, period = int(parts[0]), int(parts[1])
            if quota > 0 and period > 0:
                return max(1, math.ceil(quota / period))
    quota_file = Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
    period_file = Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    if quota_file.is_file() and period_file.is_file():
        quota = int(quota_file.read_text(encoding="ascii").strip())
        period = int(period_file.read_text(encoding="ascii").strip())
        if quota > 0 and period > 0:
            return max(1, math.ceil(quota / period))
    return None


def _available_cpus() -> int:
    get_affinity = getattr(os, "sched_getaffinity", None)
    if get_affinity is not None:
        try:
            affinity = len(get_affinity(0))
        except OSError:
            affinity = os.cpu_count() or 1
    else:
        affinity = os.cpu_count() or 1
    cgroup = _detect_cgroup_cpus()
    if cgroup is not None:
        return max(1, min(affinity, cgroup))
    return max(1, affinity)


def _worker_count(total_pool_max: int) -> int:
    override = os.environ.get("UVICORN_WORKERS", "").strip()
    if override:
        workers = int(override)
        if workers < 1:
            raise RuntimeError("UVICORN_WORKERS must be positive")
        return min(workers, total_pool_max)
    max_for_pool = max(1, total_pool_max // 2)
    return max(1, min(_available_cpus(), max_for_pool))


def main() -> None:
    total_pool_max = int(os.environ.get("DB_POOL_TOTAL_MAX", "10"))
    if total_pool_max < 1:
        raise RuntimeError("DB_POOL_TOTAL_MAX must be positive")
    workers = _worker_count(total_pool_max)
    os.environ["DB_POOL_TOTAL_MAX"] = str(total_pool_max)
    os.environ["UVICORN_WORKERS"] = str(workers)
    uvicorn.run(
        "app:app",
        host="0.0.0.0",
        port=18011,
        workers=workers,
        loop="uvloop",
        http="httptools",
        timeout_keep_alive=75,
        proxy_headers=False,
        server_header=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
