from __future__ import annotations

import structlog
import asyncio
from typing import Callable
from collections.abc import AsyncIterator
from uuid import uuid4

from app.application.services.job import ReviewJob
from app.application.services.parser import ResponseParser
from app.domain import (
    CodeReview,
    LLMProvider,
    LLMProviderError,
    ReviewNotFoundError,
    ReviewRepository,
    ReviewRequest,
    SYSTEM_PROMPT,
    CacheProvider,
    build_user_message,
)

logger = structlog.get_logger(__name__)


class ReviewService:
    """Orchestrates code review using an LLM provider and a repository

    Depends on interfaces (LLMProvider, ReviewRepository), not concrete
    implementations. This is Dependency Inversion: the services defines
    WHAT it needs, infrastructure provides HOW
    """

    def __init__(
        self,
        provider_factory: Callable[[str | None, str | None], LLMProvider],
        repository: ReviewRepository,
        parser: ResponseParser | None = None,
        cache: CacheProvider | None = None,
    ) -> None:
        self._provider_factory = provider_factory
        self._repo = repository
        self._parser = parser or ResponseParser()
        self._cache = cache
        # Generations in progress, by request key.
        self._running: dict[str, tuple[ReviewJob, asyncio.Task[None]]] = {}

    def _request_key(
        self, provider: LLMProvider, request: ReviewRequest, user_id: str
    ) -> str:
        """Identifies identical requests. It includes the user."""
        if self._cache is None:
            return uuid4().hex  # no key function: nothing is shared
        return self._cache.make_key(
            user_id,
            request.code,
            request.language,
            request.response_language,
            provider_name=provider.provider_name,
            model_name=provider.model_name,
        )

    async def review_stream(
        self, request: ReviewRequest, user_id: str
    ) -> AsyncIterator[str | CodeReview]:
        """Yield the review chunk by chunk, then the stored CodeReview.

        Identical requests that overlap share one LLM call. Closing this
        iterator does not stop the generation: the tokens are already being
        paid, so the review is still saved and cached.
        """
        provider = self._provider_factory(request.provider, request.model)
        key = self._request_key(provider, request, user_id)

        # No await between get and set: two requests cannot both start a job.
        running = self._running.get(key)
        if running is None:
            job = ReviewJob()
            task = asyncio.create_task(
                self._run(job, key, provider, request, user_id)
            )
            self._running[key] = job, task
        else:
            job = running[0]
            logger.info("llm_request_shared", cache_key=key[:12])

        async for item in job.follow():
            yield item

    async def close(self) -> None:
        """Cancel the generations still running (server shutdown)."""
        tasks = [task for _, task in self._running.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._running.clear()

    async def _run(
        self,
        job: ReviewJob,
        key: str,
        provider: LLMProvider,
        request: ReviewRequest,
        user_id: str,
    ) -> None:
        """Task body: produce the review and hand the result to the job."""
        try:
            job.finish(await self._produce(job, key, provider, request, user_id))
        except LLMProviderError as exc:
            job.fail(exc)  # already logged
        except Exception as exc:
            # Logged here: there may be no client left to report it to.
            logger.exception("review_job_failed")
            job.fail(exc)
        except asyncio.CancelledError:
            job.fail(LLMProviderError("The server is shutting down"))
            raise
        finally:
            self._running.pop(key, None)

    async def _produce(
        self,
        job: ReviewJob,
        key: str,
        provider: LLMProvider,
        request: ReviewRequest,
        user_id: str,
    ) -> CodeReview:
        """Publish the chunks and return the review. Only complete answers are
        saved and cached.
        """
        # === CACHE CHECK ===
        if self._cache is not None:
            cached = await self._cache.get(key)
            # A deleted review must not come back from the cache.
            if cached is not None and await self._repo.get_by_id(str(cached.id), user_id):
                logger.info("cache_hit", cache_key=key[:12])
                full = cached.explanation
                for i in range(0, len(full), 80):
                    job.publish(full[i : i + 80])
                    await asyncio.sleep(0.01)
                return cached

        # === LLM CALL ===
        accumulated = ""
        try:
            message = build_user_message(
                request.code, request.language, request.response_language
            )
            logger.info(
                "llm_request_started",
                language=request.language,
                response_language=request.response_language,
            )
            async for chunk in provider.stream(SYSTEM_PROMPT, message):
                accumulated += chunk
                job.publish(chunk)
            logger.info("llm_request_completed")
        except LLMProviderError as exc:
            logger.warning(
                "llm_response_rejected", error=str(exc), provider=provider.provider_name
            )
            raise
        except Exception as exc:
            logger.error(
                "llm_provider_error", error=str(exc), provider=provider.provider_name
            )
            # The provider's message can reveal account details: log it only.
            raise LLMProviderError("The LLM provider request failed") from exc

        # === PARSE + SAVE + CACHE ===
        annotated, explanation = self._parser.parse(
            accumulated, request.code, request.language
        )
        if not explanation:
            raise LLMProviderError("The model returned an empty review; nothing was saved")
        review = await self._save(
            user_id=user_id,
            provider=provider,
            request=request,
            annotated_code=annotated,
            explanation=explanation,
            language=request.language or self._parser.detect_language(accumulated),
        )

        if self._cache is not None:
            await self._cache.set(key, review)

        return review

    async def get_history(self, user_id: str, limit: int, offset: int) -> list[CodeReview]:
        return await self._repo.get_page(user_id, limit, offset)

    async def get_review(self, review_id: str, user_id: str) -> CodeReview:
        review = await self._repo.get_by_id(review_id, user_id)
        if review is None:
            raise ReviewNotFoundError(f"Review with id '{review_id}' not found")
        return review

    async def delete_review(self, review_id: str, user_id: str) -> bool:
        return await self._repo.delete(review_id, user_id)

    async def _save(
        self,
        user_id: str,
        provider: LLMProvider,
        request: ReviewRequest,
        annotated_code: str,
        explanation: str,
        language: str | None,
    ) -> CodeReview:
        review = CodeReview(
            user_id=user_id,
            original_code=request.code,
            language=language,
            annotated_code=annotated_code,
            explanation=explanation,
            provider=provider.provider_name,
            model=provider.model_name,
        )
        logger.debug("review_saved", review_id=str(review.id))
        return await self._repo.save(review)
