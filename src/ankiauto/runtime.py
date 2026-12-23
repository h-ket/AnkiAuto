"""Cooperative controls shared by the build service, web jobs and politics stages."""

from __future__ import annotations

import threading


class RunCancelled(RuntimeError):
    """Raised only when the server is shutting down and releases paused workers."""


class RunControl:
    """Pause gate: running LLM calls finish, then no new stage/chunk starts."""

    def __init__(self) -> None:
        self._resume = threading.Event()
        self._resume.set()
        self._cancelled = threading.Event()

    @property
    def paused(self) -> bool:
        return not self._resume.is_set()

    def pause(self) -> None:
        self._resume.clear()

    def resume(self) -> None:
        self._resume.set()

    def cancel(self) -> None:
        self._cancelled.set()
        self._resume.set()

    def wait_if_paused(self) -> None:
        # Event.wait releases the OS thread while paused; resumed builds continue.
        while not self._resume.wait(0.25):
            if self._cancelled.is_set():
                raise RunCancelled("任务已随服务关闭而终止")
        if self._cancelled.is_set():
            raise RunCancelled("任务已随服务关闭而终止")
