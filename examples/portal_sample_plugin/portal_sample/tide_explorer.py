"""Tide Explorer: the plugin app (uses the app context)."""

import time

import numpy as np
import pandas as pd
import panel as pn
import panel_material_ui as pmui
from bokeh.plotting import figure

M2_PERIOD_HOURS = 12.4206  # principal lunar semidiurnal
S2_PERIOD_HOURS = 12.0  # principal solar semidiurnal

_STATE = {"warm": False}


def warm_up(ctx):
    """``on_startup`` hook: runs once in a background thread when the server starts."""
    time.sleep(2)  # stands in for reading an inventory or priming a cache
    _STATE["warm"] = True
    ctx.logger.info("Tide Explorer warmed up; state dir is %s", ctx.state_dir)


def is_ready(ctx):
    """``ready`` hook: the portal's ``/ready`` stays 503 until this returns ``True``."""
    return _STATE["warm"], "tide explorer warming up"


def tide_series(days, m2_amplitude, s2_amplitude, noise, seed=1) -> pd.Series:
    """Hourly synthetic tide (feet) with M2 and S2 constituents plus noise."""
    index = pd.date_range("2024-01-01", periods=int(days) * 24, freq="h")
    t = np.arange(len(index))
    tide = m2_amplitude * np.cos(2 * np.pi * t / M2_PERIOD_HOURS) + s2_amplitude * np.cos(
        2 * np.pi * t / S2_PERIOD_HOURS
    )
    tide = tide + np.random.default_rng(seed).normal(0.0, noise, len(t))
    return pd.Series(tide, index=index, name="stage_ft")


def make_app(ctx):
    days = pmui.IntSlider(name="Days", start=2, end=30, value=15)
    m2 = pmui.FloatSlider(name="M2 amplitude (ft)", start=0.0, end=4.0, step=0.1, value=2.0)
    s2 = pmui.FloatSlider(name="S2 amplitude (ft)", start=0.0, end=2.0, step=0.1, value=0.7)
    noise = pmui.FloatSlider(name="Noise (ft)", start=0.0, end=0.5, step=0.01, value=0.05)

    def plot(days, m2, s2, noise):
        series = tide_series(days, m2, s2, noise)
        fig = figure(
            height=380, sizing_mode="stretch_width", x_axis_type="datetime",
            title="Synthetic tide", y_axis_label="stage (ft)", tools="pan,wheel_zoom,box_zoom,reset,save",
        )
        fig.line(series.index, series.values, line_width=1.5)
        return fig

    # Settings from the portal YAML file arrive as ctx.config, so one app can be
    # deployed against different data without code changes.
    repo = ctx.config.get("repo_dir")
    note = (
        f"Configured datastore repository: `{repo}`"
        if repo
        else "No `repo_dir` configured; a real app would read the datastore here."
    )
    return ctx.page(
        main=[
            pn.pane.Markdown(
                "## Tide Explorer\nMove the sliders: when M2 and S2 drift in and out of phase "
                "the range swells and shrinks every ~14.8 days (spring-neap cycle).\n\n" + note
            ),
            pn.bind(plot, days, m2, s2, noise),
        ],
        sidebar=[days, m2, s2, noise],
    )
