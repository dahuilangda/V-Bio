from __future__ import annotations

from dataclasses import dataclass, field
from typing import List


@dataclass(frozen=True)
class EngineCache:
    host_dir: str
    container_dir: str
    read_only: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if not self.host_dir.startswith("/"):
            raise ValueError("EngineCache.host_dir must be an absolute host path.")
        if not self.container_dir.startswith("/"):
            raise ValueError("EngineCache.container_dir must be an absolute container path.")

    def volume(self) -> List[str]:
        mode = ":ro" if self.read_only else ""
        return ["--volume", f"{self.host_dir}:{self.container_dir}{mode}"]


@dataclass(frozen=True)
class HubCache(EngineCache):
    endpoint: str = field(default="", kw_only=True)

    def environment(self) -> List[str]:
        values = {"HF_HOME": self.container_dir}
        if self.endpoint:
            values["HF_ENDPOINT"] = self.endpoint
        else:
            values["HF_HUB_OFFLINE"] = "1"
            values["TRANSFORMERS_OFFLINE"] = "1"
        return [part for key, value in values.items() for part in ("--env", f"{key}={value}")]
