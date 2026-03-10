"""Jupyter-native tools for Metaflow."""

__version__ = "0.1.0"


def load_ipython_extension(ipython):
    """Called by %load_ext metaflow_jupyter."""
    from .magics import register_magics
    from .nbrunner import install_nbrunner_patch

    install_nbrunner_patch()
    register_magics(ipython)
