"""Rate limiting with a token bucket stored in Redis.

How a token bucket works: every client has a bucket that holds up to ``capacity`` tokens and
refills at a steady rate. Each request takes one token. A client with tokens left is served; a
client with an empty bucket is told to wait. This allows a short burst (a full bucket) while
holding the long-run average to the refill rate.

Why Redis: several gateway instances can run at once, and they must share one count per client.

Why a Lua script: reading the bucket, refilling it and taking a token must happen as one step.
If they were separate Redis commands, two requests arriving together could both read "1 token
left" and both be served. Redis runs a Lua script from start to finish without interleaving any
other command, which makes the check atomic.
"""

import math
from dataclasses import dataclass
from typing import Final

from infestigator_common import Boundary, BoundaryError
from redis.asyncio import Redis
from redis.exceptions import RedisError

# KEYS[1] = the client's bucket.
# ARGV[1] = capacity, ARGV[2] = tokens refilled per millisecond, ARGV[3] = bucket lifetime in ms.
# The clock is Redis's own (TIME), so gateway instances with slightly different clocks agree.
_TOKEN_BUCKET_LUA: Final = """
local capacity = tonumber(ARGV[1])
local refill_per_ms = tonumber(ARGV[2])
local ttl_ms = tonumber(ARGV[3])

local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)

local bucket = redis.call('HMGET', KEYS[1], 'tokens', 'updated_ms')
local tokens = tonumber(bucket[1])
local updated_ms = tonumber(bucket[2])
if tokens == nil or updated_ms == nil then
  tokens = capacity
  updated_ms = now_ms
end

local elapsed_ms = math.max(0, now_ms - updated_ms)
tokens = math.min(capacity, tokens + elapsed_ms * refill_per_ms)

local allowed = 0
local retry_after_ms = 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
else
  retry_after_ms = math.ceil((1 - tokens) / refill_per_ms)
end

redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'updated_ms', tostring(now_ms))
redis.call('PEXPIRE', KEYS[1], ttl_ms)
return {allowed, math.floor(tokens), retry_after_ms}
"""


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """The answer for one request.

    Attributes:
        allowed: Whether the request may proceed.
        remaining: Whole tokens left in the client's bucket after this request.
        retry_after_seconds: How long a refused client should wait. Zero when allowed.
    """

    allowed: bool
    remaining: int
    retry_after_seconds: float


class TokenBucketLimiter:
    """Checks and updates one token bucket per client in Redis."""

    def __init__(self, redis: Redis, *, capacity: int, refill_per_minute: int) -> None:
        """Create a limiter.

        Args:
            redis: The Redis client to store buckets in.
            capacity: The most tokens a bucket holds, which is the allowed burst size.
            refill_per_minute: Tokens added per minute, which is the allowed average rate.
        """
        self._capacity = capacity
        self._refill_per_ms = refill_per_minute / 60_000
        # An untouched bucket is full again after capacity / refill time, so it can be deleted
        # then. Twice that time leaves a safe margin; Redis removes idle buckets on its own.
        self._ttl_ms = math.ceil(capacity / self._refill_per_ms * 2)
        self._script = redis.register_script(_TOKEN_BUCKET_LUA)

    async def check(self, client_key: str) -> RateLimitDecision:
        """Take one token from a client's bucket and say whether the request may proceed.

        Args:
            client_key: What identifies the client, for example its IP address.

        Raises:
            BoundaryError: If Redis cannot be reached or does not answer in time.
        """
        try:
            allowed, remaining, retry_after_ms = await self._script(
                keys=[f"ratelimit:{client_key}"],
                args=[self._capacity, self._refill_per_ms, self._ttl_ms],
            )
        except (RedisError, OSError, TimeoutError) as exc:
            raise BoundaryError(Boundary.CACHE, "TokenBucketLimiter.check", exc) from exc
        return RateLimitDecision(
            allowed=bool(allowed),
            remaining=int(remaining),
            retry_after_seconds=int(retry_after_ms) / 1000,
        )
