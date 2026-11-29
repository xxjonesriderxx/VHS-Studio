"""Native WinRT wait tests need no Windows OCR package, event loop or network."""
import types
import unittest
from unittest.mock import Mock, patch

from vhs_studio.ocr.windows_ocr import wait_result


class NativeOCR(unittest.TestCase):
    def setUp(self):
        status=types.SimpleNamespace(STARTED=0,COMPLETED=1,CANCELED=2,ERROR=3)
        self.modules=patch.dict('sys.modules',{'winrt.windows.foundation':types.SimpleNamespace(AsyncStatus=status)})
        self.modules.start();self.addCleanup(self.modules.stop)

    def operation(self):
        return Mock(status=1,wait=Mock(return_value=1),get_results=Mock(return_value='raw result'))

    def test_returns_completed_result_and_closes_operation(self):
        operation=self.operation()
        self.assertEqual(wait_result(operation),'raw result')
        operation.close.assert_called_once();operation.cancel.assert_not_called()

    def test_cancel_signal_interrupts_native_wait_without_an_event_loop(self):
        operation=self.operation();operation.wait.return_value=0
        with self.assertRaises(InterruptedError):
            wait_result(operation,check_cancel=Mock(side_effect=InterruptedError('cancelled')))
        operation.cancel.assert_called_once();operation.close.assert_called_once()

    def test_timeout_cancels_and_closes(self):
        operation=self.operation();operation.wait.return_value=0
        with patch('vhs_studio.ocr.windows_ocr.time.monotonic',side_effect=[0,0,31]):
            with self.assertRaises(TimeoutError):wait_result(operation,timeout=30)
        operation.cancel.assert_called_once();operation.close.assert_called_once()


if __name__=='__main__':unittest.main()
