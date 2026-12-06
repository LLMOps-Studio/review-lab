"""Langfuse tracing of the review agents, only when it is configured."""

import os
from typing import Any, ClassVar


class LangfuseCallbacks:
    """Langfuse is optional: without its keys the agents run untraced and
    the lab sends nothing to an outside service."""

    KEY_ENVS: ClassVar[tuple[str, ...]] = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")

    @classmethod
    def enabled(cls) -> bool:
        return all(os.getenv(name) for name in cls.KEY_ENVS)

    @classmethod
    def handlers(cls) -> list[Any]:
        if not cls.enabled():
            return []
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()]
