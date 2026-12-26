"""Load ONNX only for inference, with platform telemetry disabled in this process."""


def private_runtime():
    # Also run in each spawned worker and before RapidOCR creates its own sessions.
    # Do not cache success: an embedding application can change the runtime's state.
    import onnxruntime as ort
    try:
        result = ort.disable_telemetry_events()
        if result is False:
            raise RuntimeError("disable_telemetry_events returned False")
    except Exception as exc:
        raise RuntimeError("无法关闭 ONNX Runtime 遥测，已停止初始化识别模型。") from exc
    return ort
