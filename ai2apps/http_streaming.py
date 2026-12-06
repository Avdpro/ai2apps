"""Release owned streams when a Gaussian preview ends."""
import inspect


async def close_stream(value):
    close = getattr(value, 'aclose', None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            await result
