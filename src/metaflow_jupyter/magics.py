"""IPython magic commands for Metaflow."""


def register_magics(ipython):
    """Register all metaflow-jupyter magics with the IPython instance."""
    from .show import MfShowMagics

    ipython.register_magics(MfShowMagics)
