"""Bounded native WinRT completion, without an asyncio event loop or sockets."""
import math
import time


def wait_result(operation, timeout=30, check_cancel=None):
    from winrt.windows.foundation import AsyncStatus
    if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or timeout<=0:
        raise ValueError('OCR timeout must be a finite positive number of seconds.')
    deadline=time.monotonic()+timeout
    try:
        while operation.wait(min(.1,max(0,deadline-time.monotonic()))) == AsyncStatus.STARTED:
            if check_cancel:
                check_cancel()
            if time.monotonic() >= deadline:
                raise TimeoutError('Windows OCR did not finish within the time limit.')
        if check_cancel:
            check_cancel()
        if operation.status == AsyncStatus.CANCELED:
            raise InterruptedError('Windows OCR was cancelled.')
        return operation.get_results()
    except BaseException:
        try:operation.cancel()
        except Exception:pass
        raise
    finally:
        try:operation.close()
        except Exception:pass
