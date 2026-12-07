import inspect
from typing import Awaitable, Optional, Union

from fastapi import Depends, FastAPI, HTTPException, Request
from pyrate_limiter import Duration, Limiter, Rate, RateItem
from pyrate_limiter.buckets.redis_bucket import LuaScript, RedisBucket
from pyrate_limiter.utils import id_generator
from redis.exceptions import NoScriptError

from app.core.config import settings
from app.core.logger import logger


class ResilientRedisBucket(RedisBucket):
    """RedisBucket subclass that reloads LuaScript.PUT_ITEM once on NoScriptError."""

    def _map_returned_index(self, returned_idx: int) -> Optional[Rate]:
        assert isinstance(returned_idx, int), "Not int"
        if returned_idx < 0:
            return None
        return self.rates[returned_idx]

    def _reload_script_sync(self) -> None:
        logger.warning(
            "Redis Lua script missing (NoScriptError) for bucket=%s sha=%s; reloading via SCRIPT LOAD.",
            self.bucket_key,
            self.script_hash,
        )
        reloaded = self.redis.script_load(LuaScript.PUT_ITEM)
        if inspect.isawaitable(reloaded):
            raise TypeError("Unexpected awaitable from sync script_load")
        self.script_hash = reloaded

    async def _reload_script_async(self) -> None:
        logger.warning(
            "Redis Lua script missing (NoScriptError) for bucket=%s sha=%s; reloading via SCRIPT LOAD.",
            self.bucket_key,
            self.script_hash,
        )
        reloaded = self.redis.script_load(LuaScript.PUT_ITEM)
        if inspect.isawaitable(reloaded):
            reloaded = await reloaded
        self.script_hash = reloaded

    def _check_and_insert(
        self, item: RateItem
    ) -> Union[Rate, None, Awaitable[Optional[Rate]]]:
        keys = [self.bucket_key]
        # Generate item identifier once so a NoScriptError retry reuses identical arguments.
        args = [
            item.timestamp,
            item.weight,
            f"{item.name}:{id_generator()}:",  # noqa: E231
            len(self.rates),
            *[value for rate in self.rates for value in (rate.interval, rate.limit)],
        ]

        async def _handle_async(awaitable_idx: Awaitable[int]) -> Optional[Rate]:
            try:
                returned_idx = await awaitable_idx
                return self._map_returned_index(returned_idx)
            except NoScriptError:
                await self._reload_script_async()
                retry_res = self.redis.evalsha(self.script_hash, len(keys), *keys, *args)
                if inspect.isawaitable(retry_res):
                    retry_res = await retry_res
                return self._map_returned_index(retry_res)

        try:
            idx = self.redis.evalsha(self.script_hash, len(keys), *keys, *args)
        except NoScriptError:
            self._reload_script_sync()
            retry_idx = self.redis.evalsha(self.script_hash, len(keys), *keys, *args)
            if inspect.isawaitable(retry_idx):
                async def _finish_retry(awaitable_retry: Awaitable[int]) -> Optional[Rate]:
                    return self._map_returned_index(await awaitable_retry)
                return _finish_retry(retry_idx)
            return self._map_returned_index(retry_idx)

        if inspect.isawaitable(idx):
            return _handle_async(idx)

        return self._map_returned_index(idx)


async def init_rate_limiter(app: FastAPI, redis) -> None:
    """
    Initialize a Redis-backed `pyrate_limiter.Limiter` and store it on `app.state`.
    """
    rates = [
        Rate(
            settings.RATE_LIMIT_TIMES,
            Duration.SECOND * settings.RATE_LIMIT_SECONDS,
        )
    ]
    bucket_key = "ratelimit:fastapi"

    bucket = ResilientRedisBucket.init(rates=rates, redis=redis, bucket_key=bucket_key)
    if inspect.isawaitable(bucket):
        bucket = await bucket

    app.state.rate_limiter = Limiter(bucket)


def default_rate_limiter_dependency():
    """
    FastAPI dependency that applies a default request limit per client IP.
    """
    async def _rate_limit(request: Request):
        limiter = getattr(request.app.state, "rate_limiter", None)

        if limiter is None:
            # Fallback: in-memory limiter (dev mode)
            fallback_rates = [
                Rate(
                    settings.RATE_LIMIT_TIMES,
                    Duration.SECOND * settings.RATE_LIMIT_SECONDS,
                )
            ]
            limiter = Limiter(fallback_rates)

        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            ip = forwarded.split(",")[0].strip()
        elif request.client:
            ip = request.client.host
        else:
            ip = "127.0.0.1"


        key = ip

        allowed = await limiter.try_acquire_async(key)

        if not allowed:
            raise HTTPException(status_code=429, detail="Too Many Requests")

    return Depends(_rate_limit)