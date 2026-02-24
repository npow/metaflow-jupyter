"""Jupyter-aware wrapper around Metaflow's NBRunner with improved error handling."""

from __future__ import annotations

import os

from metaflow import NBRunner as _MetaflowNBRunner


class NBRunner:
    """Jupyter-aware wrapper around Metaflow's NBRunner.

    Ensures the working directory is restored after nbrun(), even if an
    exception is raised. Addresses the cwd sub-issue from #7
    (upstream: Netflix/metaflow#2888).

    Parameters
    ----------
    flow : type
        The Metaflow FlowSpec class to run.
    **kwargs : dict
        Additional keyword arguments forwarded to metaflow.NBRunner.
    """

    def __init__(self, flow, **kwargs):
        self._flow = flow
        self._kwargs = kwargs

    def nbrun(self, **kwargs):
        """Run the flow, restoring cwd on both success and failure.

        Parameters
        ----------
        **kwargs : dict
            Keyword arguments forwarded to metaflow.NBRunner.nbrun().

        Returns
        -------
        metaflow.Run
            The completed run object returned by metaflow's NBRunner.
        """
        cwd = os.getcwd()
        try:
            return _MetaflowNBRunner(self._flow, **self._kwargs).nbrun(**kwargs)
        finally:
            os.chdir(cwd)
