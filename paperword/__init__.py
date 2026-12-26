"""Nuwa local PDF conversion. The public import name remains paperword."""
__all__ = ["Options", "convert"]


def __getattr__(name):
    # Let --help and --doctor run even before native dependencies are installed.
    if name in __all__:
        from .engine import Options, convert
        globals().update(Options=Options,convert=convert)
        return globals()[name]
    raise AttributeError(name)
