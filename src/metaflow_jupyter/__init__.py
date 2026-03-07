__version__ = "0.1.0"

from .dag_widget import DagWidget

__all__ = ["DagWidget"]


def load_ipython_extension(ipython):
    from .magics import register_magics

    register_magics(ipython)
