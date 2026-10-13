"""Keep native-login custody while its HTTP observer is being cancelled."""

import asyncio


async def await_owned(task):
    """Settle the retained owner task before propagating observer cancellation.

    Shielding once leaves cleanup running after the observer exits. Repeated
    cancellation must instead leave the same cleanup task owned and awaited.
    """
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
    result = task.result()
    if cancellation is not None:
        raise cancellation
    return result
