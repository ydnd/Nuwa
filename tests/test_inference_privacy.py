"""The telemetry guard must run even for independently loaded models."""
import ast
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from paperword.inference import private_runtime


class InferencePrivacy(unittest.TestCase):
    def test_reassert_on_every_entry(self):
        ort = SimpleNamespace(disable_telemetry_events=Mock(return_value=None))
        with patch.dict(sys.modules, {"onnxruntime": ort}):
            self.assertIs(private_runtime(), ort)
            self.assertIs(private_runtime(), ort)
        self.assertEqual(ort.disable_telemetry_events.call_count, 2)

    def test_unavailable_guard_stops_all_constructors(self):
        from paperword import hybrid, ocr, scanmath16, vertical, vision
        sessions = Mock()
        for disable in (None, Mock(side_effect=OSError("unavailable")), Mock(return_value=False)):
            ort = SimpleNamespace(InferenceSession=sessions)
            if disable is not None:
                ort.disable_telemetry_events = disable
            fake = SimpleNamespace(RapidOCR=sessions)
            with patch.dict(sys.modules, {"onnxruntime": ort, "rapidocr_onnxruntime": fake}):
                for factory in (ocr.LocalOCR().ensure_model,
                                lambda: hybrid.load_fast(Path("unused")),
                                lambda: vision.load("layout", "unused"),
                                lambda: scanmath16.Model(Path("unused")),
                                lambda: vertical.reread(None, None, [])):
                    with self.assertRaisesRegex(RuntimeError, "遥测"):
                        factory()
        sessions.assert_not_called()

    def test_session_factories_follow_guard(self):
        from paperword import ocr
        events = []
        ort = SimpleNamespace(disable_telemetry_events=lambda: events.append("disabled"),
                              get_available_providers=lambda: ["CPUExecutionProvider"])
        rapid = SimpleNamespace(RapidOCR=lambda **kwargs: events.append("session") or SimpleNamespace())
        with patch.dict(sys.modules, {"onnxruntime": ort, "rapidocr_onnxruntime": rapid}):
            client = ocr.LocalOCR()
            client.gpu = True
            client.ensure_model()
            self.assertTrue(client.gpu_fallback)
        self.assertEqual(events, ["disabled", "session"])

    def test_inference_imports_are_guarded(self):
        root = Path(__file__).resolve().parents[1]
        for folder in ("paperword", "desktop"):
            for file in (root / folder).glob("*.py"):
                source = ast.parse(file.read_text("utf-8-sig"))
                for node in ast.walk(source):
                    if isinstance(node, ast.Attribute) and node.attr == "enable_telemetry_events":
                        self.fail(file.name)
                    if isinstance(node, ast.Import):
                        names = [a.name for a in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        names = [node.module or ""]
                    else:
                        continue
                    for name in names:
                        if name.split(".")[0] == "onnxruntime":
                            self.assertEqual(file, root / "paperword" / "inference.py")
                        if name.split(".")[0] == "rapidocr_onnxruntime":
                            self.assertTrue(self._guarded_block(source, node), file.name)
                    if any(n.endswith("enable_telemetry_events") for n in names):
                        self.fail(file.name)

    @staticmethod
    def _guarded_block(source, node):
        for parent in ast.walk(source):
            body = getattr(parent, "body", None)
            if isinstance(body, list) and node in body:
                return any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                           and c.func.id == "private_runtime"
                           for sibling in body[:body.index(node)] for c in ast.walk(sibling))
        return False

    def test_fresh_process_disables_before_rapidocr_sessions(self):
        script = """
import sys
from paperword.ocr import LocalOCR
assert 'onnxruntime' not in sys.modules
import onnxruntime as ort
orig = ort.disable_telemetry_events
infer = ort.InferenceSession
events = []
def disable():
    result = orig()
    events.append('disabled')
    return result
def session(*args, **kwargs):
    assert events and events[0] == 'disabled'
    events.append('session')
    return infer(*args, **kwargs)
ort.disable_telemetry_events = disable
ort.InferenceSession = session
LocalOCR().ensure_model()
assert events.count('session') >= 3, events
"""
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", script],
                       check=True, timeout=100, cwd=Path(__file__).resolve().parents[1])
